from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, fields, replace
from typing import Any, Protocol

from .agent import Agent, Message, Model, ModelRouter
from .context_budget import ContextBudget
from .contracts import (
    ApprovalService,
    AuditSink,
    GuardrailEvaluator,
    HandoffResolver,
    ModelRouting,
    Registry,
    ResultSink,
    RetryStrategy,
    RunPipeline,
    RunPolicy,
    ToolCatalog,
    TurnTracer,
    UsageBudget,
)
from .governance import TokenBudget
from .memory import InMemorySession, Session
from .result import OutputCodec, RunResultStreaming
from .runner import ContextBuilder, Runner, RunResult, RunState
from .tenancy import TenantAccessDenied, _check_agent, current_principal
from .tools import (
    RunContext,
    ToolAccess,
    ToolErrorHandler,
    ToolExecutionPolicy,
    ToolExecutor,
    ToolOutputMapper,
    ToolPolicy,
)


class RunEngine(Protocol):
    async def run(self, agent: Agent, input: Any = None, **options: Any) -> RunResult: ...


@dataclass(frozen=True, slots=True)
class RuntimeComponents:
    context_factory: Callable[..., RunContext | Awaitable[RunContext]] | None = None
    tool_registry_factory: Callable[..., ToolCatalog] | None = None
    context_builder: ContextBuilder | None = None
    tool_access: ToolAccess | None = None
    tool_execution: ToolExecutionPolicy | None = None
    tool_policy: ToolPolicy | None = None
    tool_executor: ToolExecutor | None = None
    output_codec: OutputCodec | None = None
    max_output_repairs: int | None = None
    tool_output_mapper: ToolOutputMapper | None = None
    tool_error_handler: ToolErrorHandler | None = None
    budget_factory: Callable[..., UsageBudget] | None = None
    retry_policy: RetryStrategy | None = None

    model: Model | None = None
    model_router: ModelRouting | None = None
    session: Session | None = None
    tracer: TurnTracer | None = None
    audit: AuditSink | None = None
    hitl: ApprovalService | None = None
    policies: tuple[RunPolicy, ...] = ()
    prepare_history: Callable[[list[Message], Any], Awaitable[list[Message]]] | None = None
    handoff_registry: Any = None
    handoff_resolver: HandoffResolver | None = None
    guardrail_evaluator: GuardrailEvaluator | None = None
    trace_scope: Callable[..., Any] | None = None
    state_factory: Callable[..., RunState] | None = None
    result_factory: Callable[..., RunResult] | None = None
    result_journal: ResultSink | None = None
    engine: RunEngine | None = None
    pipeline_factory: Callable[[tuple[RuntimePlugin, ...]], RunPipeline] | None = None
    context_budget: ContextBudget | None = None

    def __post_init__(self):
        methods = {
            "model": ("generate",),
            "model_router": ("resolve",),
            "session": ("get_items", "add_items"),
            "audit": ("record",),
            "hitl": ("request",),
            "tracer": ("start",),
            "context_builder": ("build",),
            "context_budget": ("fit",),
            "engine": ("run",),
            "tool_access": ("authorize", "requires_approval"),
            "tool_executor": ("execute",),
            "retry_policy": ("call",),
            "output_codec": ("instructions", "parse"),
            "handoff_registry": ("get",),
            "result_journal": (
                "tool_called",
                "tool_output",
                "message",
                "handoff_requested",
                "handoff_completed",
            ),
        }
        object.__setattr__(self, "policies", tuple(self.policies))
        for item in fields(self):
            value = getattr(self, item.name)
            if value is None:
                continue
            if item.name == "max_output_repairs":
                if type(value) is not int or value < 0:
                    raise ValueError("max_output_repairs must be a non-negative integer")
            elif item.name == "policies":
                for policy in value:
                    _require_methods(policy, "policies", ("check_input", "check_output"))
            elif item.name in methods:
                _require_methods(value, item.name, methods[item.name])
            elif not callable(value):
                raise TypeError(f"{item.name} must be callable")

    def with_overrides(self, **changes: Any) -> RuntimeComponents:
        return replace(self, **changes)

    def options(self) -> dict[str, Any]:
        return {
            f.name: value
            for f in fields(self)
            if f.name not in {"engine", "pipeline_factory"}
            and (value := getattr(self, f.name)) is not None
            and (f.name != "policies" or value)
        }


def _require_methods(value, slot, names):
    for name in names:
        if not callable(getattr(value, name, None)):
            raise TypeError(f"{slot} requires {name}()")


class ComponentRegistry(Registry[Callable[[], Any]]):
    """Factories are synchronous. Each build creates an independent component set."""

    kind = "component"

    def register(self, slot: str, factory: Callable[[], Any]) -> ComponentRegistry:
        self.add(slot, factory)
        return self

    def _validate(self, name, value):
        super()._validate(name, value)
        if name not in {f.name for f in fields(RuntimeComponents)}:
            raise LookupError(f"Unknown component: {name}")
        if not callable(value):
            raise TypeError(f"{name} requires a factory")

    def build(self, **overrides: Any) -> RuntimeComponents:
        values = dict(overrides)
        for slot, factory in self.items():
            if slot not in values:
                values[slot] = factory()
                if values[slot] is None:
                    raise TypeError(f"Factory for {slot} returned None")
        return RuntimeComponents(**values)


@dataclass(slots=True)
class RuntimeConfig:
    max_turns: int = 20
    max_handoffs: int = 8
    token_budget: TokenBudget | None = None
    run_id: str = "run"


@dataclass(slots=True)
class RunInvocation:
    agent: Agent
    input: Any
    state: Any
    options: dict[str, Any]


RunNext = Callable[[RunInvocation], Awaitable[RunResult]]


class RuntimePlugin(Protocol):
    name: str

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult: ...


@dataclass(frozen=True, slots=True)
class ContextPlugin:
    builder: ContextBuilder
    factory: Callable[..., RunContext | Awaitable[RunContext]] | None = None
    name = "context"

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        request.options.setdefault("context_builder", self.builder)
        if self.factory is not None:
            request.options.setdefault("context_factory", self.factory)
        return await call_next(request)


class PluginRegistry(Registry[Callable[[], RuntimePlugin]]):
    """An ordered collection of factories; each runtime gets its own instances."""

    kind = "plugin"

    def register(self, name: str, factory: Callable[[], RuntimePlugin]) -> PluginRegistry:
        self.add(name, factory)
        return self

    def _validate(self, name, value):
        super()._validate(name, value)
        if not callable(value):
            raise TypeError(f"{name} requires a factory")

    def build(self, *names: str) -> tuple[RuntimePlugin, ...]:
        selected = names or self.names()
        if len(set(selected)) != len(selected):
            raise ValueError("Duplicate plugin selection")
        for name in selected:
            if name not in self:
                raise LookupError(f"Unknown plugin: {name}")
        plugins = []
        for name in selected:
            plugin = self.resolve(name)()
            if getattr(plugin, "name", None) != name or not callable(
                getattr(plugin, "invoke", None)
            ):
                raise TypeError(f"Factory must return plugin {name!r} with invoke()")
            plugins.append(plugin)
        return tuple(plugins)


class PluginPipeline:
    def __init__(self, plugins: Iterable[RuntimePlugin] = ()):
        self.plugins = tuple(plugins)
        names: set[str] = set()
        for plugin in self.plugins:
            if (
                not isinstance(getattr(plugin, "name", None), str)
                or not plugin.name.strip()
                or not callable(getattr(plugin, "invoke", None))
            ):
                raise TypeError("Plugins require a name and invoke method")
            if plugin.name in names:
                raise ValueError(f"Duplicate plugin: {plugin.name}")
            names.add(plugin.name)

    async def execute(self, request: RunInvocation, engine: RunEngine = Runner) -> RunResult:
        async def dispatch(index: int, current: RunInvocation) -> RunResult:
            if index == len(self.plugins):
                return await engine.run(
                    current.agent, current.input, state=current.state, **current.options
                )

            async def next_step(updated: RunInvocation) -> RunResult:
                return await dispatch(index + 1, updated)

            return await self.plugins[index].invoke(current, next_step)

        return await dispatch(0, request)


class AgentRuntime:
    """Object-oriented facade for configuring and executing an agent graph."""

    def __init__(
        self,
        agent: Agent,
        *,
        model: Model | None = None,
        model_router: ModelRouting | None = None,
        session: Session | None = None,
        tracer: TurnTracer | None = None,
        audit: AuditSink | None = None,
        hitl: ApprovalService | None = None,
        config: RuntimeConfig | None = None,
        engine: RunEngine | None = None,
        components: RuntimeComponents | ComponentRegistry | None = None,
        plugins: Iterable[RuntimePlugin] | PluginRegistry = (),
    ):
        self.agent = agent
        explicit = {
            k: v
            for k, v in {
                "model": model,
                "model_router": model_router,
                "session": session,
                "tracer": tracer,
                "audit": audit,
                "hitl": hitl,
                "engine": engine,
            }.items()
            if v is not None
        }
        if isinstance(components, ComponentRegistry):
            self.components = components.build(**explicit)
        else:
            self.components = (components or RuntimeComponents()).with_overrides(**explicit)
        self.model = self.components.model
        self.model_router = self.components.model_router
        self.session = self.components.session
        self.tracer = self.components.tracer
        self.audit = self.components.audit
        self.hitl = self.components.hitl
        self.engine = self.components.engine if self.components.engine is not None else Runner
        self.config = config or RuntimeConfig()
        self.plugins = plugins.build() if isinstance(plugins, PluginRegistry) else tuple(plugins)
        factory = self.components.pipeline_factory
        if factory is None:
            factory = PluginPipeline
        self.pipeline = factory(self.plugins)
        _require_methods(self.pipeline, "pipeline", ("execute",))
        self._closed = False

    async def run(
        self, input: Any = None, *, state: Any = None, context: Any = None, **overrides: Any
    ) -> RunResult:
        if self._closed:
            raise RuntimeError("runtime is closed")
        options = {
            **self.components.options(),
            "model": self.model,
            "model_router": self.model_router,
            "session": self.session,
            "tracer": self.tracer,
            "audit": self.audit,
            "hitl": self.hitl,
            "max_turns": self.config.max_turns,
            "max_handoffs": self.config.max_handoffs,
            "token_budget": self.config.token_budget,
            "run_id": self.config.run_id,
            "context": context,
        }
        engine = overrides.pop("engine", None)
        if engine is None:
            engine = self.engine
        options.update(
            {
                key: value
                for key, value in overrides.items()
                if value is not None or key == "max_identical_tool_batches"
            }
        )
        agent = self.agent
        _check_agent(agent.name)
        if current_principal() is not None and engine is not Runner:
            raise TenantAccessDenied("Tenant runs require the standard Runner")
        if self.plugins or self.components.pipeline_factory is not None:
            agent = agent.for_run()
        return await self.pipeline.execute(RunInvocation(agent, input, state, options), engine)

    def run_streamed(self, input: Any = None, **options: Any) -> RunResultStreaming:
        """Stream through the same components and plugin pipeline as run()."""
        return RunResultStreaming._start(lambda emit: self.run(input, _stream_emit=emit, **options))

    async def aclose(self) -> None:
        """Close owned model, routed models, and session resources once."""
        if self._closed:
            return
        self._closed = True
        resources: list[Any] = [
            self.pipeline,
            *reversed(self.plugins),
            self.engine,
            *self.components.policies,
            *self.components.options().values(),
        ]
        if getattr(self.agent, "model", None) is not None:
            resources.append(self.agent.model)
        if isinstance(self.model_router, ModelRouter):
            if self.model_router.default is not None:
                resources.append(self.model_router.default)
            resources.extend(self.model_router.routes.values())
        seen: set[int] = set()
        error = None
        for resource in resources:
            if isinstance(resource, type) or id(resource) in seen:
                continue
            seen.add(id(resource))
            close = getattr(resource, "aclose", None) or getattr(resource, "close", None)
            if close is None:
                continue
            try:
                result = close()
                if hasattr(result, "__await__"):
                    await result
            except Exception as exc:
                if error is None:
                    error = exc
        if error is not None:
            raise error

    async def __aenter__(self) -> AgentRuntime:
        if self._closed:
            raise RuntimeError("runtime is closed")
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.aclose()

    def with_agent(self, agent: Agent) -> AgentRuntime:
        return AgentRuntime(
            agent,
            model=self.model,
            model_router=self.model_router,
            session=self.session,
            tracer=self.tracer,
            audit=self.audit,
            hitl=self.hitl,
            config=self.config,
            engine=self.engine,
            components=self.components,
            plugins=self.plugins,
        )

    @classmethod
    def in_memory(cls, agent: Agent, **kwargs: Any) -> AgentRuntime:
        return cls(agent, session=InMemorySession(), **kwargs)
