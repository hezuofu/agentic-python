from __future__ import annotations

import math
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from mcp import Client

    from . import MCPClient, MCPTool


class MCPRemoteToolError(RuntimeError):
    """A remote MCP tool returned an error result instead of a successful output."""


class _SDKClient:
    def __init__(self, client: Client, allowed_tools: frozenset[str] | None, max_pages: int):
        self._client = client
        self._allowed = allowed_tools
        self._max_pages = max_pages

    async def list_tools(self) -> list[MCPTool]:
        from . import MCPTool

        tools = []
        names: set[str] = set()
        cursors: set[str] = set()
        cursor = None
        for _ in range(self._max_pages):
            page = await self._client.list_tools(cursor=cursor)
            for tool in page.tools:
                if self._allowed is not None and tool.name not in self._allowed:
                    continue
                if tool.name in names:
                    raise ValueError(f"Duplicate MCP tool: {tool.name}")
                names.add(tool.name)
                tools.append(
                    MCPTool(
                        tool.name,
                        tool.description or "",
                        deepcopy(tool.input_schema),
                        annotations=tool.annotations.model_dump(mode="json", exclude_none=True)
                        if tool.annotations is not None
                        else None,
                    )
                )
            cursor = page.next_cursor
            if cursor is None:
                return tools
            if cursor in cursors:
                raise ValueError("MCP server repeated a tool listing cursor")
            cursors.add(cursor)
        raise ValueError("MCP tool listing exceeded max_pages")

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._allowed is not None and name not in self._allowed:
            raise PermissionError(f"MCP tool not allowed: {name}")
        result = await self._client.call_tool(name, arguments)
        if result.is_error:
            raise MCPRemoteToolError(f"Remote MCP tool failed: {name}")
        return result.model_dump(
            mode="json", by_alias=True, include={"content", "structured_content"}, exclude_none=True
        )


@asynccontextmanager
async def streamable_http_mcp_client(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    allowed_tools: Collection[str] | None = None,
    request_timeout: float = 30.0,
    max_pages: int = 100,
) -> AsyncIterator[MCPClient]:
    """Open an SDK-owned Streamable HTTP connection for use with MCPToolProvider."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("MCP endpoint must be an HTTP(S) URL with a host")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError("MCP endpoint must not include URL credentials or a fragment")
    if not math.isfinite(request_timeout) or request_timeout <= 0:
        raise ValueError("request_timeout must be finite and positive")
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive integer")
    if isinstance(allowed_tools, str):
        raise TypeError("allowed_tools must be a collection of tool names, not a string")
    allowlist = None if allowed_tools is None else frozenset(allowed_tools)

    try:
        import httpx2
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client
    except ImportError as exc:
        raise ImportError("Streamable HTTP requires agentic-framework[mcp]") from exc

    timeout = httpx2.Timeout(request_timeout, read=max(request_timeout, 300.0))
    async with httpx2.AsyncClient(headers=headers, timeout=timeout) as http:
        transport = streamable_http_client(url, http_client=http)
        async with Client(transport, read_timeout_seconds=request_timeout) as client:
            yield _SDKClient(client, allowlist, max_pages)
