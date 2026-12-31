"""Structural contracts shared by independent adapters and the run loop."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar, runtime_checkable

from typing_extensions import Self

if TYPE_CHECKING:
    from .agent import Agent, Message, ToolCall
    from .governance import ApprovalDecision, ApprovalRequest
    from .memory.long_term import MemoryRecord
    from .model import Model
    from .result import RunResult
    from .runtime import RunEngine, RunInvocation
    from .tools import Tool


T = TypeVar("T")


@runtime_checkable
class RegistryAPI(Protocol[T]):
    """Shared surface for module registries, including independent implementations."""

    def add(self, name: str, value: T) -> Self: ...
    def replace(self, name: str, value: T) -> T: ...
    def unregister(self, name: str) -> T: ...
    def get(self, name: str) -> T: ...
    def resolve(self, name: str) -> T: ...
    def names(self) -> tuple[str, ...]: ...
    def values(self) -> tuple[T, ...]: ...
    def items(self) -> tuple[tuple[str, T], ...]: ...
    def __contains__(self, name: object) -> bool: ...
    def __iter__(self) -> Iterator[str]: ...
    def __len__(self) -> int: ...


class Registry(Generic[T]):
    """Ordered, instance-local registry. Subclasses validate domain constraints."""

    kind = "entry"

    def __init__(self) -> None:
        self._entries: dict[str, T] = {}

    def _validate(self, name: str, value: T) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Empty {self.kind} name")
        if value is None:
            raise TypeError(f"Missing {self.kind}: {name}")

    def add(self, name: str, value: T) -> Self:
        self._validate(name, value)
        if name in self._entries:
            raise ValueError(f"Duplicate {self.kind}: {name}")
        self._entries[name] = value
        return self

    def replace(self, name: str, value: T) -> T:
        previous = self.resolve(name)
        self._validate(name, value)
        self._entries[name] = value
        return previous

    def unregister(self, name: str) -> T:
        self.resolve(name)
        return self._entries.pop(name)

    def get(self, name: str) -> T:
        return self._entries[name]

    def resolve(self, name: str) -> T:
        return self.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(self._entries)

    def values(self) -> tuple[T, ...]:
        return tuple(self._entries.values())

    def items(self) -> tuple[tuple[str, T], ...]:
        return tuple(self._entries.items())

    def __contains__(self, name: object) -> bool:
        return name in self._entries

    def __iter__(self) -> Iterator[str]:
        return iter(self.names())

    def __len__(self) -> int:
        return len(self._entries)


class NamedRegistry(Registry[T]):
    def _validate(self, name: str, value: T) -> None:
        super()._validate(name, value)
        if getattr(value, "name", None) != name:
            raise ValueError(f"Mismatched {self.kind} name: {name}")


class ModelRouting(Protocol):
    def resolve(self, agent: Agent, context: Any = None) -> Model | Awaitable[Model]: ...


class ToolCatalog(Protocol):
    def register(self, tool: Tool) -> Any: ...
    def resolve(self, name: str) -> Tool: ...
    def as_function_tools(self) -> Iterable[Tool]: ...


class AuditSink(Protocol):
    async def record(self, name: str, run_id: str, **attributes: Any) -> Any: ...


class ApprovalService(Protocol):
    async def request(self, req: ApprovalRequest) -> ApprovalDecision | None: ...


class UsageBudget(Protocol):
    input: int
    output: int

    def account(self, usage: Any) -> None: ...


class RetryStrategy(Protocol):
    async def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any: ...


class RunPolicy(Protocol):
    async def check_input(self, context: Any, agent: Agent, value: Any) -> None: ...
    async def check_output(self, context: Any, agent: Agent, value: Any) -> None: ...


class GuardrailEvaluator(Protocol):
    async def __call__(
        self,
        guardrails: Iterable[Callable[..., Any]],
        context: Any,
        agent: Agent,
        value: Any,
        *,
        phase: str = "input",
    ) -> None: ...


class HandoffResolver(Protocol):
    async def __call__(self, source: Agent, name: str, registry: Any) -> Agent: ...


class MemoryStore(Protocol):
    async def search(self, query: str, *, limit: int = 5) -> list[MemoryRecord]: ...
    async def store(self, key: str, value: Any, **metadata: Any) -> None: ...


class HistoryCompressor(Protocol):
    async def compress(self, messages: list[Message]) -> list[Message]: ...


class TurnTracer(Protocol):
    def start(self, name: str, **attributes: Any) -> Any: ...
    def end(self, span: Any, *, error: str | None = None) -> None: ...


class ResultSink(Protocol):
    async def tool_called(self, call: ToolCall) -> None: ...
    async def tool_output(self, call: ToolCall, output: Any) -> None: ...
    async def handoff_requested(self, name: str) -> None: ...
    async def handoff_completed(self, name: str) -> None: ...
    async def message(self, text: str) -> None: ...


class RunPipeline(Protocol):
    async def execute(self, request: RunInvocation, engine: RunEngine) -> RunResult: ...
