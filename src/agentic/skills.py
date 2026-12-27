from __future__ import annotations

import asyncio
import json
import re
import stat
from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import BinaryIO

from .tools import FunctionTool

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_HEADER_LIMIT = 16 * 1024


class SkillError(ValueError):
    """A skill could not be registered or loaded."""


@dataclass(frozen=True, slots=True)
class SkillMetadata:
    name: str
    description: str
    version: str | None = None
    author: str | None = None


class LocalSkillCatalog:
    """Expose explicitly registered, application-owned skills through one tool."""

    def __init__(
        self,
        root: str | Path,
        names: Iterable[str],
        *,
        max_body_bytes: int = 64 * 1024,
        permissions: Iterable[str] = ("skills:read",),
        needs_approval: bool = False,
    ) -> None:
        if max_body_bytes <= 0:
            raise ValueError("max_body_bytes must be positive")
        try:
            self._yaml = import_module("yaml")
        except ImportError as exc:
            raise ImportError("Install agentic-framework[skills] to use LocalSkillCatalog") from exc
        try:
            self._root = Path(root).resolve(strict=True)
            if not self._root.is_dir():
                raise SkillError("Skill root must be a directory")
        except (OSError, RuntimeError) as exc:
            raise SkillError("Skill root is unavailable") from exc
        self._max_body_bytes = max_body_bytes
        self._permissions = frozenset(permissions)
        self._needs_approval = needs_approval
        self._skills: dict[str, SkillMetadata] = {}
        for name in names:
            if not isinstance(name, str) or len(name) > 64 or not _NAME.fullmatch(name):
                raise SkillError("Invalid skill name")
            if name in self._skills:
                raise SkillError(f"Duplicate skill: {name}")
            self._skills[name], _ = self._read(name, body=False)

    @property
    def metadata(self) -> tuple[SkillMetadata, ...]:
        return tuple(self._skills.values())

    def _read(self, name: str, *, body: bool) -> tuple[SkillMetadata, str]:
        directory = self._root / name
        path = directory / "SKILL.md"
        try:
            for entry, valid_type in ((directory, stat.S_ISDIR), (path, stat.S_ISREG)):
                info = entry.lstat()
                reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                if reparse or not valid_type(info.st_mode):
                    raise SkillError(f"Skill must use a regular directory and file: {name}")
            if path.resolve(strict=True) != path:
                raise SkillError(f"Skill path escapes its registered location: {name}")
            with path.open("rb") as stream:
                metadata = _read_metadata(stream, name, self._yaml)
                if not body:
                    return metadata, ""
                if metadata != self._skills[name]:
                    raise SkillError(f"Skill metadata changed since registration: {name}")
                content = stream.read(self._max_body_bytes + 1)
                if len(content) > self._max_body_bytes:
                    raise SkillError(f"Skill body exceeds byte limit: {name}")
                return metadata, content.decode("utf-8")
        except (OSError, RuntimeError, UnicodeError) as exc:
            raise SkillError(f"Cannot read skill: {name}") from exc

    async def _load_skill(self, name: str) -> str:
        if name not in self._skills:
            raise SkillError("Unknown skill name")
        _, content = await asyncio.to_thread(self._read, name, body=True)
        return content

    async def read(self, name: str) -> str:
        """Return the registered SKILL.md body for one skill."""
        return await self._load_skill(name)

    def subset(self, names: Iterable[str]) -> LocalSkillCatalog:
        """Build a catalog restricted to the given registered skill names."""
        chosen = [name for name in self._skills if name in set(names)]
        return LocalSkillCatalog(
            self._root,
            chosen,
            max_body_bytes=self._max_body_bytes,
            permissions=self._permissions,
            needs_approval=self._needs_approval,
        )

    def as_function_tools(self) -> tuple[FunctionTool, ...]:
        if not self._skills:
            return ()
        catalog = json.dumps([asdict(metadata) for metadata in self.metadata], ensure_ascii=False)
        return (
            FunctionTool(
                "load_skill",
                self._load_skill,
                "Read the instructions for one registered skill when relevant. Skills: " + catalog,
                parameters={
                    "type": "object",
                    "properties": {"name": {"type": "string", "enum": list(self._skills)}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
                permissions=self._permissions,
                needs_approval=self._needs_approval,
            ),
        )


def _read_metadata(stream: BinaryIO, name: str, yaml: ModuleType) -> SkillMetadata:
    if stream.readline(_HEADER_LIMIT + 1).rstrip(b"\r\n") != b"---":
        raise SkillError(f"Missing skill frontmatter: {name}")
    header = bytearray()
    while True:
        line = stream.readline(_HEADER_LIMIT - len(header) + 1)
        if not line or len(header) + len(line) > _HEADER_LIMIT:
            raise SkillError(f"Unclosed or oversized skill frontmatter: {name}")
        if line.rstrip(b"\r\n") == b"---":
            break
        header.extend(line)
    try:
        data = yaml.safe_load(header.decode("utf-8"))
    except (yaml.YAMLError, RecursionError) as exc:
        raise SkillError(f"Invalid skill frontmatter: {name}") from exc
    if not isinstance(data, dict) or data.get("name") != name:
        raise SkillError(f"Skill frontmatter name must match its directory: {name}")
    description = data.get("description")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise SkillError(f"Skill description must contain 1 to 1024 characters: {name}")
    optional: dict[str, str | None] = {}
    for field, limit in (("version", 64), ("author", 128)):
        value = data.get(field)
        if value is None:
            optional[field] = None
        elif isinstance(value, str) and value.strip() and len(value) <= limit:
            optional[field] = value.strip()
        else:
            raise SkillError(f"Skill {field} must contain 1 to {limit} characters: {name}")
    return SkillMetadata(name, description.strip(), optional["version"], optional["author"])


class CompositeSkillCatalog:
    """Merge several skill catalogs behind one load_skill tool; names must be unique."""

    def __init__(self, catalogs: Iterable[LocalSkillCatalog]) -> None:
        self._catalogs = list(catalogs)
        self._owners: dict[str, LocalSkillCatalog] = {}
        for catalog in self._catalogs:
            for metadata in catalog.metadata:
                if metadata.name in self._owners:
                    raise SkillError(f"Duplicate skill: {metadata.name}")
                self._owners[metadata.name] = catalog
        self._permissions = (
            frozenset().union(*(catalog._permissions for catalog in self._catalogs))
            if self._catalogs
            else frozenset()
        )
        self._needs_approval = any(catalog._needs_approval for catalog in self._catalogs)

    @property
    def metadata(self) -> tuple[SkillMetadata, ...]:
        return tuple(metadata for catalog in self._catalogs for metadata in catalog.metadata)

    async def read(self, name: str) -> str:
        owner = self._owners.get(name)
        if owner is None:
            raise SkillError("Unknown skill name")
        return await owner._load_skill(name)

    def excluding(self, names: Collection[str]) -> CompositeSkillCatalog:
        """Return a catalog without the named skills, rebuilt from the same sources."""
        blocked = set(names)
        return CompositeSkillCatalog(
            [
                catalog.subset([m.name for m in catalog.metadata if m.name not in blocked])
                for catalog in self._catalogs
            ]
        )

    def as_function_tools(self) -> tuple[FunctionTool, ...]:
        if not self._owners:
            return ()
        catalog = json.dumps([asdict(metadata) for metadata in self.metadata], ensure_ascii=False)
        return (
            FunctionTool(
                "load_skill",
                self._load_skill,
                "Read the instructions for one registered skill when relevant. Skills: " + catalog,
                parameters={
                    "type": "object",
                    "properties": {"name": {"type": "string", "enum": list(self._owners)}},
                    "required": ["name"],
                    "additionalProperties": False,
                },
                permissions=self._permissions,
                needs_approval=self._needs_approval,
            ),
        )

    async def _load_skill(self, name: str) -> str:
        return await self.read(name)
