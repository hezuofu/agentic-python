from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .context_budget import ContextBudget
    from .governance import TokenBudget
    from .result import OutputCodec
    from .testing.doubles import ScriptedModel as ScriptedModel

from .model import Model as Model, ModelRouter as ModelRouter, _bind_agent_types
from .tools import FunctionTool, RunContext, Tool, ToolProvider, ToolRegistry, ToolSource


@dataclass(slots=True)
class Handoff:
    agent: Any
    description: str = ""


def handoff(agent, description=""):
    return Handoff(agent, description)


@dataclass
class Agent:
    name: str
    instructions: str | Callable[[RunContext[Any]], str | Awaitable[str]] = ""
    tools: list[Tool] | ToolProvider = field(default_factory=list)
    handoffs: list[Handoff] = field(default_factory=list)
    input_guardrails: list[Any] = field(default_factory=list)
    output_guardrails: list[Any] = field(default_factory=list)
    model: Any = None
    router: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)

    output_codec: OutputCodec | None = None
    tool_sets: list[ToolProvider] | ToolProvider = field(default_factory=list)

    def __post_init__(self):
        if isinstance(self.tool_sets, ToolProvider):
            self.tool_sets = [self.tool_sets]
        else:
            self.tool_sets = list(self.tool_sets)

        if isinstance(self.tools, ToolProvider):
            self.tool_sets.insert(0, self.tools)
            self.tools = []

    def for_run(self) -> Agent:
        """Isolate mutable configuration before handing the agent to middleware."""
        return replace(
            self,
            tools=list(self.tools),
            tool_sets=list(self.tool_sets),
            metadata=dict(self.metadata),
            handoffs=list(self.handoffs),
            input_guardrails=list(self.input_guardrails),
            output_guardrails=list(self.output_guardrails),
        )

    def add_tool(self, t: ToolSource) -> Agent:
        self.tools.extend(ToolRegistry().register(t).list_tools())
        return self

    def add_tool_set(self, group: ToolProvider) -> Agent:
        self.tool_sets.append(group)
        return self

    def add_handoff(self, a, description=""):
        self.handoffs.append(Handoff(a, description))
        return self

    def as_tool(
        self,
        name: str | None = None,
        description: str = "",
        *,
        max_turns: int = 4,
        max_depth: int = 3,
        token_budget: TokenBudget | None = None,
        context_budget: ContextBudget | None = None,
        context_factory: Callable[[], Any] | None = None,
        needs_approval: bool | Callable[..., Any] = False,
        permissions: Iterable[str] = (),
    ) -> FunctionTool:
        """Delegate an explicit task to this agent without handing over the caller's run."""
        from .subagents import make_subagent_tool

        return make_subagent_tool(
            self,
            name if name is not None else self.name,
            description,
            max_turns=max_turns,
            max_depth=max_depth,
            token_budget=token_budget,
            context_budget=context_budget,
            context_factory=context_factory,
            needs_approval=needs_approval,
            permissions=permissions,
        )


@dataclass(slots=True)
class Message:
    role: str
    content: Any
    name: str | None = None
    tool_call_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ToolCall:
    name: str
    arguments: dict[str, Any]
    id: str = ""


@dataclass(slots=True)
class ModelUsage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reported_tokens: frozenset[str] = field(default_factory=frozenset, repr=False, compare=False)
    cached_input_tokens: int | None = None
    reasoning_output_tokens: int | None = None

    @property
    def total_tokens(self):
        return self.input_tokens + self.output_tokens


@dataclass(slots=True)
class ModelResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: ModelUsage | dict[str, int] = field(default_factory=ModelUsage)
    raw: Any = None
    finish_reason: str | None = None
    handoff: str | None = None
    response_id: str | None = None
    response_model: str | None = None


@dataclass(frozen=True, slots=True)
class ModelTextDelta:
    text: str


@dataclass(slots=True)
class StreamEvent:
    type: str
    data: Any = None


def __getattr__(name: str) -> Any:
    if name == "ScriptedModel":
        from .testing.doubles import ScriptedModel

        return ScriptedModel
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_bind_agent_types(Agent, Message, ModelResponse)
