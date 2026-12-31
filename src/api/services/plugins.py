"""Local plugin packages: plugin.json + skills/ + mcp.json scanned from one root."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic.skills import LocalSkillCatalog, SkillError
from api.services.capabilities import CapabilityError
from api.services.config import ConfigStore
from api.services.connectors import (
    validate_allowed_tools,
    validate_headers,
    validate_timeout_ms,
    validate_url,
)

_PLUGIN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_PLUGINS_DISABLED_KEY = "plugins.disabled"


class _PluginError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class PluginSkill:
    name: str
    description: str
    version: str | None
    author: str | None


@dataclass(frozen=True, slots=True)
class PluginServer:
    plugin_id: str
    key: str
    name: str
    url: str
    headers: dict[str, str]
    allowed_tools: tuple[str, ...]
    timeout_ms: int

    @property
    def id(self) -> str:
        return f"plugin:{self.plugin_id}:{self.key}"


@dataclass(frozen=True, slots=True)
class PluginRecord:
    id: str
    name: str
    description: str
    version: str | None
    skills: tuple[PluginSkill, ...]
    servers: tuple[PluginServer, ...]
    error: str | None
    catalog: LocalSkillCatalog | None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise _PluginError(f"invalid {path.name}: {type(exc).__name__}") from None


class PluginCatalog:
    """Scan local plugin directories and track their enabled state in config."""

    def __init__(
        self,
        root: str | Path | None,
        *,
        config_store: ConfigStore | None = None,
        reserved_skills: tuple[str, ...] = (),
    ) -> None:
        self.root = Path(root).resolve() if root else None
        self._config = config_store
        self._reserved = tuple(reserved_skills)
        self._records: dict[str, PluginRecord] = {}
        self._loaded = False

    def reload(self) -> list[PluginRecord]:
        self._records = self._scan()
        self._loaded = True
        return self.list_plugins()

    def _ensure(self) -> None:
        if not self._loaded:
            self.reload()

    def _scan(self) -> dict[str, PluginRecord]:
        records: dict[str, PluginRecord] = {}
        root = self.root
        if root is None or not root.is_dir():
            return records
        taken = set(self._reserved)
        for entry in sorted(root.iterdir(), key=lambda path: path.name):
            if entry.name.startswith(".") or not entry.is_dir():
                continue
            plugin_id = entry.name
            if not _PLUGIN_ID.fullmatch(plugin_id):
                continue
            try:
                record = self._load_plugin(entry, plugin_id, taken)
            except _PluginError as exc:
                record = PluginRecord(plugin_id, plugin_id, "", None, (), (), str(exc), None)
            else:
                taken.update(skill.name for skill in record.skills)
            records[plugin_id] = record
        return records

    def _load_plugin(self, directory: Path, plugin_id: str, taken: set[str]) -> PluginRecord:
        meta_path = directory / "plugin.json"
        if not meta_path.is_file():
            raise _PluginError("missing plugin.json")
        data = _read_json(meta_path)
        if not isinstance(data, dict):
            raise _PluginError("plugin.json must be an object")
        raw_name = data.get("name", plugin_id)
        if not isinstance(raw_name, str) or not raw_name.strip() or len(raw_name) > 80:
            raise _PluginError("invalid plugin name")
        raw_description = data.get("description", "")
        if not isinstance(raw_description, str) or len(raw_description) > 2000:
            raise _PluginError("invalid plugin description")
        raw_version = data.get("version")
        if raw_version is not None and (
            not isinstance(raw_version, str) or not raw_version.strip() or len(raw_version) > 32
        ):
            raise _PluginError("invalid plugin version")

        catalog: LocalSkillCatalog | None = None
        skills: tuple[PluginSkill, ...] = ()
        skills_dir = directory / "skills"
        if skills_dir.exists():
            if not skills_dir.is_dir():
                raise _PluginError("skills must be a directory")
            names = sorted(
                entry.name
                for entry in skills_dir.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            )
            if names:
                try:
                    catalog = LocalSkillCatalog(skills_dir, names, permissions=())
                except SkillError as exc:
                    raise _PluginError(str(exc)) from None
                skills = tuple(
                    PluginSkill(meta.name, meta.description, meta.version, meta.author)
                    for meta in catalog.metadata
                )
                for skill in skills:
                    if skill.name in taken:
                        raise _PluginError(f"duplicate skill: {skill.name}")

        servers: tuple[PluginServer, ...] = ()
        mcp_path = directory / "mcp.json"
        if mcp_path.exists():
            servers = self._load_servers(plugin_id, mcp_path)

        return PluginRecord(
            plugin_id,
            raw_name.strip(),
            raw_description.strip(),
            raw_version.strip() if isinstance(raw_version, str) else None,
            skills,
            servers,
            None,
            catalog,
        )

    def _load_servers(self, plugin_id: str, path: Path) -> tuple[PluginServer, ...]:
        data = _read_json(path)
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
            raise _PluginError("mcp.json requires an mcpServers object")
        servers: list[PluginServer] = []
        for key, raw in sorted(data["mcpServers"].items()):
            if not isinstance(key, str) or not _SERVER_NAME.fullmatch(key):
                raise _PluginError("invalid mcp server name")
            if not isinstance(raw, dict):
                raise _PluginError(f"invalid mcp server config: {key}")
            try:
                url = validate_url(raw.get("url"))
                headers = validate_headers(raw.get("headers"))
                allowed = validate_allowed_tools(raw.get("allowed_tools"))
                timeout_ms = validate_timeout_ms(raw.get("timeout_ms"))
            except CapabilityError as exc:
                raise _PluginError(f"invalid mcp server {key}: {exc.code}") from None
            servers.append(PluginServer(plugin_id, key, key, url, headers, allowed, timeout_ms))
        return tuple(servers)

    def list_plugins(self) -> list[PluginRecord]:
        self._ensure()
        return [self._records[key] for key in sorted(self._records)]

    def get(self, plugin_id: str) -> PluginRecord | None:
        self._ensure()
        return self._records.get(plugin_id)

    def _disabled(self) -> set[str]:
        if self._config is None:
            return set()
        raw = self._config.get("capabilities").get(_PLUGINS_DISABLED_KEY)
        if not isinstance(raw, list):
            return set()
        return {item for item in raw if isinstance(item, str)}

    def plugin_enabled(self, plugin_id: str) -> bool:
        record = self.get(plugin_id)
        if record is None or record.error is not None:
            return False
        return plugin_id not in self._disabled()

    def set_enabled(self, plugin_id: str, enabled: bool) -> PluginRecord:
        record = self.get(plugin_id)
        if record is None:
            raise CapabilityError("plugin_not_found", 404)
        if record.error is not None and enabled:
            raise CapabilityError("plugin_invalid", 409)
        if self._config is None:
            raise CapabilityError("config_unavailable", 409)
        disabled = self._disabled()
        if enabled:
            disabled.discard(plugin_id)
        else:
            disabled.add(plugin_id)
        self._config.put("capabilities", {_PLUGINS_DISABLED_KEY: sorted(disabled)})
        return record

    def skills(self) -> list[tuple[PluginRecord, PluginSkill]]:
        return [
            (record, skill)
            for record in self.list_plugins()
            if record.error is None
            for skill in record.skills
        ]

    def servers(self) -> list[PluginServer]:
        return [
            server
            for record in self.list_plugins()
            if record.error is None
            for server in record.servers
        ]

    def catalogs(self) -> list[LocalSkillCatalog]:
        return [
            record.catalog
            for record in self.list_plugins()
            if record.error is None and record.catalog is not None
        ]

    async def read_skill(self, name: str) -> tuple[PluginRecord, PluginSkill, str]:
        for record, skill in self.skills():
            if skill.name == name:
                if record.catalog is None:
                    break
                return record, skill, await record.catalog.read(name)
        raise CapabilityError("skill_not_found", 404)


__all__ = ["PluginCatalog", "PluginRecord", "PluginServer", "PluginSkill"]
