from __future__ import annotations

import inspect
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Protocol

from jsonschema.exceptions import SchemaError, ValidationError
from jsonschema.validators import validator_for
from referencing import Registry
from referencing.exceptions import Unresolvable

from ..contracts import NamedRegistry
from ..tools import FunctionTool
from .http import MCPRemoteToolError, streamable_http_mcp_client


@dataclass(slots=True)
class MCPTool:
    name: str
    description: str = ""
    input_schema: dict[str, Any] | None = None
    handler: Any = None
    annotations: dict[str, Any] | None = None

    async def call(self, arguments: dict[str, Any]) -> Any:
        return await self.to_function_tool().invoke(arguments)

    def to_function_tool(self) -> FunctionTool:
        if self.handler is None:
            raise ValueError(f"MCP tool {self.name} has no handler")
        return _MCPFunctionTool(self)


class _MCPFunctionTool(FunctionTool):
    def __init__(self, tool: MCPTool):
        params = (
            deepcopy(tool.input_schema) if tool.input_schema is not None else {"type": "object"}
        )
        if not isinstance(params, dict) or params.get("type", "object") != "object":
            raise ValueError("MCP input schema must describe an object")
        try:
            factory = (
                validator_for(params, default=None)
                if "$schema" in params
                else validator_for(params)
            )
            if factory is None:
                raise ValueError("Unsupported schema dialect")
            factory.check_schema(params)
            self._validator = factory(params, registry=Registry())
        except SchemaError as exc:
            raise ValueError(f"Invalid schema for tool {tool.name}: {exc.message}") from exc
        super().__init__(
            tool.name, tool.handler, tool.description, params, strict_json_schema=False
        )

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": deepcopy(self.parameters),
            "strict": self.strict_json_schema,
        }

    async def invoke(self, arguments: dict[str, Any], *, context: Any = None) -> Any:
        if not isinstance(arguments, dict):
            raise ValueError(f"Invalid arguments for tool {self.name}: expected object")
        try:
            self._validator.validate(arguments)
        except (ValidationError, Unresolvable) as exc:
            raise ValueError(f"Invalid arguments for tool {self.name}: {exc}") from exc
        value = self.function(arguments)
        return await value if inspect.isawaitable(value) else value


class MCPClient(Protocol):
    async def list_tools(self) -> list[MCPTool]: ...
    async def call_tool(self, name: str, arguments: dict[str, Any]): ...


@dataclass(frozen=True, slots=True)
class MCPToolProvider:
    """Adapt a caller-owned asynchronous client to the normal validated tool pipeline."""

    client: MCPClient

    async def as_function_tools(self) -> list[FunctionTool]:
        descriptors = await self.client.list_tools()
        return [
            replace(tool, handler=partial(self.client.call_tool, tool.name)).to_function_tool()
            for tool in descriptors
        ]


class MCPRegistry(NamedRegistry[MCPTool]):
    kind = "MCP tool"

    @property
    def tools(self) -> dict[str, MCPTool]:
        return self._entries

    def _validate(self, name, value):
        if not isinstance(value, MCPTool):
            raise TypeError("Expected MCPTool")
        super()._validate(name, value)

    def register(self, tool: MCPTool) -> MCPRegistry:
        self.add(getattr(tool, "name", ""), tool)
        return self

    def list_tools(self) -> list[MCPTool]:
        return list(self.values())

    def as_function_tools(self) -> list[FunctionTool]:
        return [tool.to_function_tool() for tool in self.tools.values()]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        tool = self.resolve(name)
        if tool.handler is None:
            raise RuntimeError(f"MCP tool {name} has no local handler")
        return await tool.call(arguments)


__all__ = [
    "MCPTool",
    "MCPClient",
    "MCPRegistry",
    "MCPRemoteToolError",
    "MCPToolProvider",
    "streamable_http_mcp_client",
]
