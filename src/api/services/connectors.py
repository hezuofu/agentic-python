"""MCP connector servers: persisted custom endpoints, plugin endpoints and probes."""

from __future__ import annotations

import asyncio
import base64
import json
import re
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from uuid import uuid4

from agentic.mcp import MCPRegistry, MCPRemoteToolError
from agentic.mcp.http import streamable_http_mcp_client
from agentic.tenancy import TenantPrincipal
from api.services.capabilities import CapabilityError
from api.services.config import ConfigStore
from api.services.secrets import SecretError, decrypt_secret, encrypt_secret

if TYPE_CHECKING:
    from api.services.plugins import PluginCatalog, PluginServer

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")
_TOOL = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_HEADER = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,64}$")
MAX_HEADERS_BYTES = 8192
DEFAULT_TIMEOUT_MS = 15_000
MIN_TIMEOUT_MS = 500
MAX_TIMEOUT_MS = 120_000
_SERVERS_KEY = "servers"
_BUILTIN_ID = "builtin"

Probe = Callable[[str, Mapping[str, str] | None, float, frozenset[str] | None], Any]


def validate_url(url: Any) -> str:
    if not isinstance(url, str):
        raise CapabilityError("invalid_connector", 422)
    value = url.strip()
    if not value or len(value) > 2048:
        raise CapabilityError("invalid_connector", 422)
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise CapabilityError("invalid_connector", 422)
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise CapabilityError("invalid_connector", 422)
    return value


def validate_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name.strip()):
        raise CapabilityError("invalid_connector", 422)
    return name.strip()


def validate_timeout_ms(value: Any) -> int:
    if value is None:
        return DEFAULT_TIMEOUT_MS
    if type(value) is not int or not MIN_TIMEOUT_MS <= value <= MAX_TIMEOUT_MS:
        raise CapabilityError("invalid_connector", 422)
    return value


def validate_allowed_tools(tools: Any) -> tuple[str, ...]:
    if tools is None:
        return ()
    if not isinstance(tools, list) or len(tools) > 128:
        raise CapabilityError("invalid_connector", 422)
    cleaned: list[str] = []
    for item in tools:
        if not isinstance(item, str) or not _TOOL.fullmatch(item.strip()):
            raise CapabilityError("invalid_connector", 422)
        if item.strip() not in cleaned:
            cleaned.append(item.strip())
    return tuple(cleaned)


def validate_headers(headers: Any) -> dict[str, str]:
    if headers is None:
        return {}
    if not isinstance(headers, dict):
        raise CapabilityError("invalid_connector", 422)
    cleaned: dict[str, str] = {}
    for key, value in headers.items():
        if not isinstance(key, str) or not _HEADER.fullmatch(key):
            raise CapabilityError("invalid_connector", 422)
        if not isinstance(value, str) or "\r" in value or "\n" in value or len(value) > 2048:
            raise CapabilityError("invalid_connector", 422)
        cleaned[key] = value
    if len(json.dumps(cleaned).encode("utf-8")) > MAX_HEADERS_BYTES:
        raise CapabilityError("invalid_connector", 422)
    return cleaned


@asynccontextmanager
async def _default_probe(
    url: str, headers: Mapping[str, str] | None, timeout: float, allowed: frozenset[str] | None
) -> AsyncIterator[Any]:
    async with streamable_http_mcp_client(
        url,
        headers=headers,
        allowed_tools=allowed,
        request_timeout=timeout,
    ) as client:
        yield client


@dataclass(frozen=True, slots=True)
class ServerRecord:
    id: str
    name: str
    description: str
    url: str
    headers_enc: bytes | None
    allowed_tools: tuple[str, ...]
    timeout_ms: int
    enabled: bool


@dataclass(slots=True)
class _ProbeState:
    tools: list[dict[str, Any]]
    status: str
    error: str | None


@dataclass(frozen=True, slots=True)
class _Endpoint:
    id: str
    url: str
    headers: dict[str, str]
    allowed_tools: tuple[str, ...]
    timeout_ms: int
    enabled: bool
    read_only: bool
    builtin: bool
    source: str
    plugin_id: str | None = None


def _tool_views(
    tools: list[Any] | list[dict[str, Any]], *, callable_all: bool
) -> list[dict[str, Any]]:
    views: list[dict[str, Any]] = []
    for tool in tools:
        if isinstance(tool, dict):
            name = str(tool.get("name", ""))
            views.append(
                {
                    "name": name,
                    "description": str(tool.get("description", "")),
                    "input_schema": tool.get("input_schema"),
                    "annotations": tool.get("annotations"),
                    "callable": bool(tool.get("callable", callable_all)),
                }
            )
            continue
        views.append(
            {
                "name": getattr(tool, "name", ""),
                "description": getattr(tool, "description", "") or "",
                "input_schema": getattr(tool, "input_schema", None),
                "annotations": getattr(tool, "annotations", None),
                "callable": callable_all,
            }
        )
    return views


class _ServerRepository:
    def __init__(self, config_store: ConfigStore) -> None:
        self._config = config_store

    def records(self) -> list[ServerRecord]:
        return self._decode(self._config.get("mcp").get(_SERVERS_KEY))

    @staticmethod
    def _decode(raw: Any) -> list[ServerRecord]:
        if not isinstance(raw, list):
            return []
        records: list[ServerRecord] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            encoded = item.get("headers_enc")
            headers_enc = base64.b64decode(encoded) if isinstance(encoded, str) else None
            records.append(
                ServerRecord(
                    id=str(item.get("id", "")),
                    name=str(item.get("name", "")),
                    description=str(item.get("description", "")),
                    url=str(item.get("url", "")),
                    headers_enc=headers_enc,
                    allowed_tools=tuple(item.get("allowed_tools") or ()),
                    timeout_ms=int(item.get("timeout_ms", DEFAULT_TIMEOUT_MS)),
                    enabled=bool(item.get("enabled", True)),
                )
            )
        return [record for record in records if _NAME.fullmatch(record.name)]

    @staticmethod
    def _encode(records: list[ServerRecord]) -> list[dict[str, Any]]:
        return [
            {
                "id": record.id,
                "name": record.name,
                "description": record.description,
                "url": record.url,
                "headers_enc": (
                    base64.b64encode(record.headers_enc).decode("ascii")
                    if record.headers_enc is not None
                    else None
                ),
                "allowed_tools": list(record.allowed_tools),
                "timeout_ms": record.timeout_ms,
                "enabled": record.enabled,
            }
            for record in records
        ]

    @contextmanager
    def edit(self) -> Iterator[list[ServerRecord]]:
        with self._config.edit_list("mcp", _SERVERS_KEY) as raw:
            records = self._decode(raw)
            yield records
            raw[:] = self._encode(records)


class MCPServerService:
    """Coordinate custom and plugin MCP endpoints, discovery, and tool calls."""

    def __init__(
        self,
        config_store: ConfigStore,
        *,
        builtin_registry: MCPRegistry | None = None,
        agent: str = "chat",
        direct_tools: frozenset[str] = frozenset(),
        plugins: PluginCatalog | None = None,
        probe: Probe | None = None,
    ) -> None:
        self._repository = _ServerRepository(config_store)
        self._builtin = builtin_registry
        self._agent = agent
        self._direct = direct_tools
        self._plugins = plugins
        self._probe: Probe = probe or _default_probe
        self._states: dict[str, _ProbeState] = {}

    def _load(self) -> list[ServerRecord]:
        return self._repository.records()

    @staticmethod
    def _headers_of(record: ServerRecord) -> dict[str, str]:
        if record.headers_enc is None:
            return {}
        try:
            parsed = json.loads(decrypt_secret(record.headers_enc))
        except (SecretError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _custom_endpoint(self, record: ServerRecord) -> _Endpoint:
        return _Endpoint(
            id=record.id,
            url=record.url,
            headers=self._headers_of(record),
            allowed_tools=record.allowed_tools,
            timeout_ms=record.timeout_ms,
            enabled=record.enabled,
            read_only=False,
            builtin=False,
            source="custom",
        )

    def _plugin_endpoints(self) -> dict[str, tuple[_Endpoint, PluginServer]]:
        if self._plugins is None:
            return {}
        found: dict[str, tuple[_Endpoint, PluginServer]] = {}
        for server in self._plugins.servers():
            enabled = self._plugins.plugin_enabled(server.plugin_id)
            endpoint = _Endpoint(
                id=server.id,
                url=server.url,
                headers=dict(server.headers),
                allowed_tools=server.allowed_tools,
                timeout_ms=server.timeout_ms,
                enabled=enabled,
                read_only=True,
                builtin=False,
                source="plugin",
                plugin_id=server.plugin_id,
            )
            found[server.id] = (endpoint, server)
        return found

    def _endpoint(self, server_id: str) -> _Endpoint:
        for record in self._load():
            if record.id == server_id:
                return self._custom_endpoint(record)
        plugin = self._plugin_endpoints().get(server_id)
        if plugin is not None:
            return plugin[0]
        if server_id == _BUILTIN_ID and self._builtin is not None:
            return _Endpoint(
                id=_BUILTIN_ID,
                url="",
                headers={},
                allowed_tools=(),
                timeout_ms=DEFAULT_TIMEOUT_MS,
                enabled=True,
                read_only=True,
                builtin=True,
                source="builtin",
            )
        raise CapabilityError("connector_not_found", 404)

    def _builtin_view(self, principal: TenantPrincipal | None) -> dict[str, Any] | None:
        if self._builtin is None or principal is None:
            return None
        allowed = principal.agents.get(self._agent, ())
        tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
                "annotations": tool.annotations,
                "callable": tool.name in self._direct,
            }
            for tool in self._builtin.list_tools()
            if tool.name in allowed
        ]
        if not tools:
            return None
        return {
            "id": _BUILTIN_ID,
            "name": "内置连接器",
            "description": "进程内注册的 MCP 工具",
            "transport": "in-process",
            "url": None,
            "status": "connected",
            "error": None,
            "enabled": True,
            "read_only": True,
            "builtin": True,
            "source": "builtin",
            "plugin_id": None,
            "has_auth": False,
            "header_names": [],
            "allowed_tools": [],
            "timeout_ms": None,
            "tools": tools,
        }

    def _remote_view(
        self,
        endpoint: _Endpoint,
        *,
        name: str,
        description: str,
        plugin_id: str | None = None,
        server_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        headers = dict(server_headers if server_headers is not None else endpoint.headers)
        state = self._states.get(endpoint.id)
        tools: list[dict[str, Any]]
        if not endpoint.enabled:
            status, error, tools = "disabled", None, []
        elif state is None:
            status, error, tools = "idle", None, []
        else:
            status, error = state.status, state.error
            tools = _tool_views(state.tools, callable_all=endpoint.enabled)
        return {
            "id": endpoint.id,
            "name": name,
            "description": description,
            "transport": "streamableHttp",
            "url": endpoint.url,
            "status": status,
            "error": error,
            "enabled": endpoint.enabled,
            "read_only": endpoint.read_only,
            "builtin": False,
            "source": endpoint.source,
            "plugin_id": plugin_id,
            "has_auth": bool(headers),
            "header_names": sorted(headers),
            "allowed_tools": list(endpoint.allowed_tools),
            "timeout_ms": endpoint.timeout_ms,
            "tools": tools,
        }

    def _custom_view(self, record: ServerRecord) -> dict[str, Any]:
        endpoint = self._custom_endpoint(record)
        return self._remote_view(endpoint, name=record.name, description=record.description)

    def _plugin_view(self, endpoint: _Endpoint, server: PluginServer) -> dict[str, Any]:
        assert self._plugins is not None
        plugin = self._plugins.get(endpoint.plugin_id or "")
        plugin_name = plugin.name if plugin is not None else (endpoint.plugin_id or "plugin")
        return self._remote_view(
            endpoint,
            name=server.name,
            description=f"由插件 {plugin_name} 提供",
            plugin_id=endpoint.plugin_id,
            server_headers=server.headers,
        )

    def list_servers(self, principal: TenantPrincipal | None) -> list[dict[str, Any]]:
        views: list[dict[str, Any]] = []
        builtin = self._builtin_view(principal)
        if builtin is not None:
            views.append(builtin)
        views.extend(self._custom_view(record) for record in self._load())
        for endpoint, server in self._plugin_endpoints().values():
            views.append(self._plugin_view(endpoint, server))
        return views

    def _view_by_id(self, server_id: str, principal: TenantPrincipal | None) -> dict[str, Any]:
        if server_id == _BUILTIN_ID:
            builtin = self._builtin_view(principal)
            if builtin is not None:
                return builtin
            raise CapabilityError("connector_not_found", 404)
        for record in self._load():
            if record.id == server_id:
                return self._custom_view(record)
        plugin = self._plugin_endpoints().get(server_id)
        if plugin is not None:
            return self._plugin_view(*plugin)
        raise CapabilityError("connector_not_found", 404)

    @staticmethod
    def _check_name_available(records: list[ServerRecord], name: str, *, skip: str | None = None):
        lowered = name.casefold()
        if lowered == "内置连接器".casefold():
            raise CapabilityError("connector_name_taken", 409)
        for record in records:
            if record.id != skip and record.name.casefold() == lowered:
                raise CapabilityError("connector_name_taken", 409)

    def create(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        name = validate_name(payload.get("name"))
        headers = validate_headers(payload.get("headers"))
        record = ServerRecord(
            id=uuid4().hex,
            name=name,
            description=str(payload.get("description") or "")[:256],
            url=validate_url(payload.get("url")),
            headers_enc=encrypt_secret(json.dumps(headers)) if headers else None,
            allowed_tools=validate_allowed_tools(payload.get("allowed_tools")),
            timeout_ms=validate_timeout_ms(payload.get("timeout_ms")),
            enabled=bool(payload.get("enabled", True)),
        )
        with self._repository.edit() as records:
            self._check_name_available(records, name)
            records.append(record)
        return self._custom_view(record)

    def update(
        self,
        server_id: str,
        payload: Mapping[str, Any],
        *,
        fields: set[str],
    ) -> dict[str, Any]:
        with self._repository.edit() as records:
            index = self._editable_index(records, server_id)
            updated = self._updated_record(records, records[index], payload, fields)
            records[index] = updated
        self._states.pop(server_id, None)
        return self._custom_view(updated)

    def _editable_index(self, records: list[ServerRecord], server_id: str) -> int:
        for index, record in enumerate(records):
            if record.id == server_id:
                return index
        if server_id in self._plugin_endpoints() or (
            server_id == _BUILTIN_ID and self._builtin is not None
        ):
            raise CapabilityError("connector_read_only", 403)
        raise CapabilityError("connector_not_found", 404)

    def _updated_record(
        self,
        records: list[ServerRecord],
        current: ServerRecord,
        payload: Mapping[str, Any],
        fields: set[str],
    ) -> ServerRecord:
        name = validate_name(payload["name"]) if "name" in fields else current.name
        self._check_name_available(records, name, skip=current.id)
        url = validate_url(payload["url"]) if "url" in fields else current.url
        headers_enc = current.headers_enc
        if url != current.url and headers_enc is not None and "headers" not in fields:
            raise CapabilityError("connector_headers_required_for_new_endpoint", 422)
        if "headers" in fields:
            headers = validate_headers(payload["headers"])
            headers_enc = encrypt_secret(json.dumps(headers)) if headers else None
        return ServerRecord(
            id=current.id,
            name=name,
            description=(
                str(payload["description"] or "")[:256]
                if "description" in fields
                else current.description
            ),
            url=url,
            headers_enc=headers_enc,
            allowed_tools=(
                validate_allowed_tools(payload["allowed_tools"])
                if "allowed_tools" in fields
                else current.allowed_tools
            ),
            timeout_ms=(
                validate_timeout_ms(payload["timeout_ms"])
                if "timeout_ms" in fields
                else current.timeout_ms
            ),
            enabled=bool(payload["enabled"]) if "enabled" in fields else current.enabled,
        )

    def delete(self, server_id: str) -> None:
        with self._repository.edit() as records:
            del records[self._editable_index(records, server_id)]
        self._states.pop(server_id, None)

    async def _connect_tools(self, endpoint: _Endpoint) -> list[dict[str, Any]]:
        timeout = endpoint.timeout_ms / 1000
        allowed = frozenset(endpoint.allowed_tools) if endpoint.allowed_tools else None
        async with self._probe(endpoint.url, endpoint.headers or None, timeout, allowed) as client:
            raw = await asyncio.wait_for(client.list_tools(), timeout=timeout)
        return [
            {
                "name": getattr(tool, "name", ""),
                "description": getattr(tool, "description", "") or "",
                "input_schema": getattr(tool, "input_schema", None),
                "annotations": getattr(tool, "annotations", None),
            }
            for tool in raw
        ]

    async def test(self, server_id: str, principal: TenantPrincipal | None) -> dict[str, Any]:
        endpoint = self._endpoint(server_id)
        if endpoint.builtin:
            raise CapabilityError("connector_read_only", 403)
        if not endpoint.enabled:
            raise CapabilityError("connector_disabled", 409)
        try:
            tools = await self._connect_tools(endpoint)
        except TimeoutError:
            self._states[server_id] = _ProbeState([], "error", "connection_timeout")
        except Exception as exc:
            message = str(exc).strip() or type(exc).__name__
            self._states[server_id] = _ProbeState([], "error", message[:200])
        else:
            self._states[server_id] = _ProbeState(tools, "connected", None)
        return self._view_by_id(server_id, principal)

    async def call(
        self,
        server_id: str,
        tool_name: str,
        arguments: Mapping[str, Any],
        principal: TenantPrincipal | None = None,
    ) -> Any:
        endpoint = self._endpoint(server_id)
        if not endpoint.enabled:
            raise CapabilityError("connector_disabled", 409)
        if not isinstance(arguments, Mapping):
            raise CapabilityError("invalid_arguments", 422)
        if endpoint.builtin:
            if (
                self._builtin is None
                or principal is None
                or tool_name not in self._direct
                or tool_name not in principal.agents.get(self._agent, ())
            ):
                raise CapabilityError("connector_forbidden", 403)
            try:
                return await self._builtin.call_tool(tool_name, dict(arguments))
            except KeyError:
                raise CapabilityError("connector_not_found", 404) from None
            except CapabilityError:
                raise
            except Exception:
                raise CapabilityError("connector_call_failed", 400) from None
        if endpoint.allowed_tools and tool_name not in endpoint.allowed_tools:
            raise CapabilityError("connector_forbidden", 403)
        timeout = endpoint.timeout_ms / 1000
        allowed = frozenset(endpoint.allowed_tools) if endpoint.allowed_tools else None
        try:
            async with self._probe(
                endpoint.url, endpoint.headers or None, timeout, allowed
            ) as client:
                return await asyncio.wait_for(
                    client.call_tool(tool_name, dict(arguments)), timeout=timeout
                )
        except TimeoutError:
            raise CapabilityError("connector_timeout", 504) from None
        except PermissionError:
            raise CapabilityError("connector_forbidden", 403) from None
        except MCPRemoteToolError:
            raise CapabilityError("connector_call_failed", 400) from None
        except CapabilityError:
            raise
        except Exception:
            raise CapabilityError("connector_call_failed", 400) from None


__all__ = [
    "DEFAULT_TIMEOUT_MS",
    "MCPServerService",
    "ServerRecord",
    "validate_allowed_tools",
    "validate_headers",
    "validate_name",
    "validate_timeout_ms",
    "validate_url",
]
