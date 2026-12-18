from __future__ import annotations

import inspect
import math
from collections.abc import Awaitable, Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import (
    TYPE_CHECKING,
    Any,
    Generic,
    Protocol,
    TypeVar,
    get_origin,
    get_type_hints,
    runtime_checkable,
)

from .contracts import NamedRegistry, RetryStrategy, ToolCatalog

if TYPE_CHECKING:
    from .agent import ToolCall
    from .runner import RunResult
    from .runtime import RunInvocation, RunNext

from pydantic import BaseModel, ConfigDict, Field, ValidationError, create_model

T = TypeVar("T")


@dataclass(slots=True)
class RunContext(Generic[T]):
    context: T
    run_id: str
    agent: Any
    turn: int
    usage: dict[str, int]
    shared: dict[str, Any]

    def for_tool(self, name: str, call_id: str) -> ToolContext[T]:
        return ToolContext(self, name, call_id)


@dataclass(slots=True)
class ToolContext(Generic[T]):
    run: RunContext[T]
    tool_name: str
    tool_call_id: str

    @property
    def context(self) -> T:
        return self.run.context


_active_tool: ContextVar[ToolContext[Any] | None] = ContextVar("active_tool", default=None)


def current_tool_context() -> ToolContext[Any] | None:
    """Available to executors and protocol tools without changing their raw context."""
    return _active_tool.get()


@runtime_checkable
class Tool(Protocol):
    name: str

    def schema(self) -> dict[str, Any]: ...
    async def invoke(self, arguments: dict[str, Any], *, context: Any = None) -> Any: ...


class UnknownToolError(ValueError, LookupError):
    """The requested name was not registered for this turn."""


class ToolAccess(Protocol):
    def authorize(
        self, scope: RunContext, tool: Tool, call: ToolCall
    ) -> bool | Awaitable[bool]: ...
    def requires_approval(
        self, scope: RunContext, tool: Tool, call: ToolCall
    ) -> bool | Awaitable[bool]: ...


class DefaultToolAccess:
    def authorize(self, scope: RunContext, tool: Tool, call: ToolCall) -> bool:
        permissions = getattr(tool, "permissions", ())
        if permissions:
            granted = getattr(scope.context, "permissions", ())
            missing = set(permissions) - set(granted)
            if missing:
                raise PermissionError(
                    f"Missing permission(s) for tool {tool.name}: {', '.join(sorted(missing))}"
                )
        return True

    def requires_approval(
        self, scope: RunContext, tool: Tool, call: ToolCall
    ) -> bool | Awaitable[bool]:
        required = getattr(tool, "needs_approval", False)
        return required(scope.context, scope.agent, call) if callable(required) else required


@dataclass(frozen=True, slots=True)
class ToolExecution:
    retry_policy: RetryStrategy | None = None
    timeout: float | None = None

    def __post_init__(self):
        if self.timeout is not None and (
            isinstance(self.timeout, bool) or not math.isfinite(self.timeout) or self.timeout <= 0
        ):
            raise ValueError("Tool timeout must be positive and finite")


class ToolExecutionPolicy(Protocol):
    def __call__(
        self, scope: RunContext, tool: Tool, call: ToolCall
    ) -> ToolExecution | Awaitable[ToolExecution]: ...


class ToolPolicy(Protocol):
    def __call__(self, scope: RunContext[Any], tool: Tool) -> bool | Awaitable[bool]: ...


async def tool_enabled(scope: RunContext[Any], tool: Tool, policy: ToolPolicy | None) -> bool:
    enabled = getattr(tool, "enabled", True)
    if callable(enabled):
        enabled = enabled(scope)
    if inspect.isawaitable(enabled):
        enabled = await enabled
    if not isinstance(enabled, bool):
        raise TypeError("Tool enabled must return bool")
    if not enabled or policy is None:
        return enabled
    allowed = policy(scope, tool)
    if inspect.isawaitable(allowed):
        allowed = await allowed
    if not isinstance(allowed, bool):
        raise TypeError("Tool policy must return bool")
    return allowed


class ToolOutputMapper(Protocol):
    def __call__(self, scope: ToolContext[Any], output: Any) -> Any: ...


class ToolErrorHandler(Protocol):
    def __call__(self, context: ToolContext[Any], error: Exception) -> str | Awaitable[str]: ...


@dataclass(slots=True)
class FunctionTool:
    name: str
    function: Callable[..., Any]
    description: str
    parameters: dict[str, Any] | None = None
    needs_approval: bool | Callable[..., Any] = False
    permissions: frozenset[str] = field(default_factory=frozenset)
    strict_json_schema: bool = True
    enabled: bool | Callable[[RunContext[Any]], bool | Awaitable[bool]] = True
    _injections: dict[str, type] = field(default_factory=dict, init=False, repr=False)
    _schema_cache: tuple[type[BaseModel], dict[str, Any]] | None = field(
        default=None, init=False, repr=False
    )

    def _function_schema(self) -> tuple[type[BaseModel], dict[str, Any]]:
        if self._schema_cache is None:
            signature = inspect.signature(self.function)
            try:
                hints = get_type_hints(self.function)
            except (NameError, TypeError):
                hints = {}
            fields: dict[str, Any] = {}
            for param_name, param in signature.parameters.items():
                if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
                    raise TypeError(f"Tool {self.name} cannot use variadic parameters")
                annotation = hints.get(param_name, param.annotation)
                if param.kind == param.POSITIONAL_ONLY:
                    raise TypeError(f"Tool {self.name} requires named parameters")
                kind = get_origin(annotation) or annotation
                if kind in (ToolContext, RunContext):
                    self._injections[param_name] = kind
                    continue
                if annotation is inspect.Parameter.empty:
                    annotation = Any
                default = ... if param.default is inspect.Parameter.empty else param.default
                fields[param_name] = (annotation, Field(default))
            model = create_model(
                f"{self.name}_arguments", __config__=ConfigDict(extra="forbid"), **fields
            )
            schema = model.model_json_schema()
            self._schema_cache = (model, schema)
        return self._schema_cache

    async def invoke(self, arguments: dict[str, Any], *, context: Any = None) -> Any:
        model, _ = self._function_schema()
        try:
            validated = model.model_validate(arguments)
        except ValidationError as exc:
            raise ValueError(f"Invalid arguments for tool {self.name}: {exc}") from exc
        values = {key: getattr(validated, key) for key in model.model_fields}
        if self._injections:
            scope = current_tool_context()
            if scope is None or scope.tool_name != self.name or scope.context is not context:
                scope = RunContext(context, "", None, 0, {}, {}).for_tool(self.name, "")
            for key, kind in self._injections.items():
                values[key] = scope if kind is ToolContext else scope.run
        value = self.function(**values)
        return await value if inspect.isawaitable(value) else value

    def schema(self) -> dict[str, Any]:
        _, generated = self._function_schema()
        params = self.parameters or generated
        if self._injections.keys() & params.get("properties", {}).keys():
            raise ValueError("Tool schema cannot expose injected context")
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": params,
            "strict": self.strict_json_schema,
        }


def function_tool(
    fn: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
    needs_approval: bool | Callable[..., Any] = False,
    permissions: Any = (),
    strict_json_schema: bool = True,
    enabled: bool | Callable[[RunContext[Any]], bool | Awaitable[bool]] = True,
):
    def wrap(function: Callable[..., Any]) -> FunctionTool:
        tool_name = name or getattr(function, "__name__", type(function).__name__)
        tool_description = description or inspect.getdoc(function) or tool_name
        return FunctionTool(
            tool_name,
            function,
            tool_description,
            needs_approval=needs_approval,
            permissions=frozenset(permissions),
            strict_json_schema=strict_json_schema,
            enabled=enabled,
        )

    return wrap(fn) if fn else wrap


@runtime_checkable
class ToolProvider(Protocol):
    def as_function_tools(self) -> Iterable[Tool] | Awaitable[Iterable[Tool]]: ...


class ToolAdapter(Protocol):
    def to_function_tool(self) -> Tool: ...


ToolSource = Tool | ToolProvider | ToolAdapter | Callable[..., Any]


def _expand(source: ToolSource, ancestors: tuple[int, ...]):
    if id(source) in ancestors:
        raise ValueError("Cyclic tool set reference")
    if isinstance(source, Tool):
        return source
    if isinstance(source, ToolSet):
        return source.sources
    if isinstance(source, ToolSets):
        return source.values()
    if callable(getattr(source, "as_function_tools", None)):
        return source.as_function_tools()
    if callable(getattr(source, "to_function_tool", None)):
        tool = source.to_function_tool()
        if not isinstance(tool, Tool):
            raise TypeError("to_function_tool() must return a Tool")
        return tool
    if callable(source):
        return function_tool(source)
    raise TypeError("Expected a Tool, callable, tool adapter or tool provider")


def _sync_tools(sources, ancestors=()):
    for source in sources:
        value = _expand(source, ancestors)
        if isinstance(value, Tool):
            yield value
        elif inspect.isawaitable(value):
            if inspect.iscoroutine(value):
                value.close()
            raise TypeError("Async tool provider: use await registry.register_async(provider)")
        else:
            yield from _sync_tools(value, (*ancestors, id(source)))


class ToolRegistry(NamedRegistry[Tool]):
    kind = "tool"

    def __init__(self, tools: Iterable[ToolSource] | ToolProvider = ()):
        super().__init__()
        self._commit(_sync_tools((tools,) if isinstance(tools, ToolProvider) else tools))

    def _validate(self, name, value):
        if not isinstance(value, Tool) or not callable(value.schema) or not callable(value.invoke):
            raise TypeError("Expected a Tool with schema() and invoke()")
        super()._validate(name, value)

    def _commit(self, tools: Iterable[Tool]) -> None:
        pending = {}
        for tool in tools:
            self._validate(tool.name, tool)
            if tool.name in self or tool.name in pending:
                raise ValueError(f"Duplicate tool: {tool.name}")
            pending[tool.name] = tool
        self._entries.update(pending)

    def register(self, tool: ToolSource, *others: ToolSource) -> ToolRegistry:
        self._commit(_sync_tools((tool, *others)))
        return self

    async def register_async(self, *sources: ToolSource) -> ToolRegistry:
        self._commit([tool async for tool in _async_tools(sources)])
        return self

    def resolve(self, name: str) -> Tool:
        try:
            return self.get(name)
        except KeyError:
            raise UnknownToolError(f"Unknown tool: {name}") from None

    @classmethod
    async def from_providers(cls, *sources: ToolSource) -> ToolRegistry:
        return await cls().register_async(*sources)

    def list_tools(self) -> list[Tool]:
        return list(self.values())

    def as_function_tools(self) -> list[Tool]:
        return self.list_tools()


async def _async_tools(sources, ancestors=()):
    for source in sources:
        value = _expand(source, ancestors)
        if inspect.isawaitable(value):
            value = await value
        if isinstance(value, Tool):
            yield value
        else:
            async for tool in _async_tools(value, (*ancestors, id(source))):
                yield tool


async def collect_tools(registry: ToolCatalog, sources: Iterable[ToolSource]) -> None:
    async for tool in _async_tools(sources):
        registry.register(tool)


@dataclass(frozen=True, slots=True, init=False)
class ToolSet:
    """A named composition of local tools and synchronous or async providers."""

    name: str
    sources: tuple[ToolSource, ...]

    def __init__(self, name: str, *sources: ToolSource):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Empty tool set name")
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "sources", sources)

    async def as_function_tools(self) -> list[Tool]:
        return (await ToolRegistry.from_providers(self)).list_tools()


class ToolSets(NamedRegistry[ToolSet]):
    kind = "tool set"

    def __init__(self, *groups: ToolSet):
        super().__init__()
        for group in groups:
            self.register(group)

    def _validate(self, name, value):
        super()._validate(name, value)
        if not callable(getattr(value, "as_function_tools", None)):
            raise TypeError("Tool set requires as_function_tools()")

    def register(self, group: ToolSet) -> ToolSets:
        self.add(group.name, group)
        return self

    def select(self, *names: str) -> ToolSets:
        return ToolSets(*(self.resolve(name) for name in names))

    async def as_function_tools(self) -> list[Tool]:
        return (await ToolRegistry.from_providers(self)).list_tools()


class ToolExecutor(Protocol):
    async def execute(self, tool: Tool, arguments: dict[str, Any], *, context: Any) -> Any: ...


class LocalToolExecutor:
    async def execute(self, tool: Tool, arguments: dict[str, Any], *, context: Any) -> Any:
        return await tool.invoke(arguments, context=context)


class ToolPlugin:
    name = "tools"

    def __init__(
        self,
        *providers: ToolSource,
        executor: ToolExecutor | None = None,
        policy: ToolPolicy | None = None,
        output_mapper: ToolOutputMapper | None = None,
        access: ToolAccess | None = None,
        execution: ToolExecutionPolicy | None = None,
    ):
        if executor is not None and not callable(getattr(executor, "execute", None)):
            raise TypeError("Tool executor requires execute()")
        self.executor = executor
        self.providers = providers
        self.policy = policy
        self.output_mapper = output_mapper
        self.access = access
        self.execution = execution

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        if self.access is not None:
            request.options.setdefault("tool_access", self.access)
        if self.execution is not None:
            request.options.setdefault("tool_execution", self.execution)
        if self.output_mapper is not None:
            request.options.setdefault("tool_output_mapper", self.output_mapper)
        if self.policy is not None:
            request.options.setdefault("tool_policy", self.policy)
        if self.executor is not None:
            request.options.setdefault("tool_executor", self.executor)
        registry = request.options.get("tool_registry_factory", ToolRegistry)(request.agent.tools)
        await collect_tools(registry, self.providers)
        request.agent.tools = list(registry.as_function_tools())
        return await call_next(request)
