from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .result import OutputCodec

from .tools import RunContext, Tool, ToolProvider, ToolRegistry, ToolSource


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


@dataclass(slots=True)
class StreamEvent:
    type: str
    data: Any = None


class Model(Protocol):
    async def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> ModelResponse: ...


class ModelRouter:
    def __init__(self, default=None, *, provider=None, default_route: str | None = None):
        self.provider = provider
        self.default_route = default_route
        self.default = default
        self.routes = {}

    def register(self, key, model):
        self.routes[key] = model
        return self

    def resolve(self, agent, context=None):
        if callable(getattr(agent, "router", None)):
            return agent.router(agent, context)
        key = agent.metadata.get("model_route")
        if key in self.routes:
            return self.routes[key]
        if self.provider is not None:
            return self.provider.get_model(key if key is not None else self.default_route)
        return self.default if self.default is not None else agent.model

    @staticmethod
    async def validate_model(model: Any, agent: Agent) -> Model:
        if inspect.isawaitable(model):
            model = await model
        if model is None:
            raise ValueError(f"No model resolved for agent {agent.name}")
        if not callable(getattr(model, "generate", None)):
            raise TypeError(f"Invalid model for agent {agent.name}: expected generate()")
        return model


class ScriptedModel:
    def __init__(self, responses):
        self._responses = list(responses)
        self._index = 0

    async def generate(self, messages, tools=(), *, system=None):
        if self._index >= len(self._responses):
            raise RuntimeError("ScriptedModel exhausted")
        item = self._responses[self._index]
        self._index += 1
        return item

    def assert_complete(self):
        if self._index != len(self._responses):
            raise AssertionError("unused scripted responses")
