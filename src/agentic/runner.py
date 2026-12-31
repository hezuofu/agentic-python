from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import partial, wraps
from typing import Any, Protocol, cast

from .agent import Agent, Message, ModelResponse, ModelTextDelta, ToolCall
from .checkpoints import (
    RunCheckpointError,
    SQLiteRunCheckpointStore,
    _restore_paused_state,
    _snapshot,
)
from .context_budget import ContextBudget
from .contracts import (
    ApprovalService,
    AuditSink,
    GuardrailEvaluator,
    HandoffResolver,
    ModelRouting,
    ResultSink,
    RetryStrategy,
    RunPolicy,
    ToolCatalog,
    TurnTracer,
    UsageBudget,
)
from .control import RunControl, RunStopped
from .governance import (
    ApprovalDecision,
    ApprovalRejected,
    ApprovalRequest,
    AuditLogger,
    BudgetExceeded,
    BudgetManager,
    HITLController,
    TokenBudget,
)
from .handoffs import resolve_handoff
from .memory import Session, await_session_mutation
from .model import Model, ModelRouter
from .policies import RetryPolicy, evaluate
from .result import (
    AgentUpdatedStreamEvent,
    OutputCodec,
    OutputValidationError,
    RawResponsesStreamEvent,
    RunResult as RunResult,
    RunResultStreaming,
    StreamEvent,
    _ResultFanout,
    _StreamingJournal,
)
from .subagents import _active_usage_account, _SubagentTool
from .tenancy import (
    TenantAccessDenied,
    TenantSession,
    _check_agent,
    _check_review,
    _resource_key,
    _reviewer,
    _tenant_id,
    _tool_allowed,
    current_principal,
)
from .tools import (
    DefaultToolAccess,
    LocalToolExecutor,
    RunContext,
    Tool,
    ToolAccess,
    ToolErrorHandler,
    ToolExecution,
    ToolExecutionPolicy,
    ToolExecutor,
    ToolOutputMapper,
    ToolPolicy,
    ToolProvider,
    ToolRegistry,
    UnknownToolError,
    _active_tool,
    collect_tools,
    tool_enabled,
)
from .tracing import TracingConfig, _trace_model_call, trace_turn
from .tracing.context import context_manifest


@dataclass(slots=True)
class RunState:
    input: Any
    context: Any = None
    agent_name: str = ""
    turn: int = 0
    usage: dict[str, int] = field(
        default_factory=lambda: {
            "turns": 0,
            "tool_calls": 0,
            "retries": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }
    )
    history: list[Any] = field(default_factory=list)
    pending_approvals: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False
    error: Exception | None = None
    paused: bool = False
    handoffs: int = 0
    shared: dict[str, Any] = field(default_factory=dict, repr=False)
    run_id: str | None = None

    _approval_ids: set[str] = field(default_factory=set, init=False, repr=False)
    _running: bool = field(default=False, init=False, repr=False)
    _tenant_id: str | None = field(default=None, init=False, repr=False)

    async def call(self, policy, fn, *args, **kwargs):
        attempted = False

        def invoke(*a, **kw):
            nonlocal attempted
            if attempted:
                self.usage["retries"] = self.usage.get("retries", 0) + 1
            attempted = True
            return fn(*a, **kw)

        return await policy.call(invoke, *args, **kwargs)

    def to_dict(self):
        return {
            "input": self.input,
            "agent_name": self.agent_name,
            "turn": self.turn,
            "handoffs": self.handoffs,
            "usage": dict(self.usage),
            "history": self.history,
            "pending_approvals": [
                {
                    k: v
                    for k, v in p.items()
                    if k
                    not in {
                        "agent",
                        "tool_call",
                        "remaining",
                        "evaluation_case",
                        "registry",
                        "visible",
                    }
                }
                for p in self.pending_approvals
            ],
            "done": self.done,
            "paused": self.paused,
        }


@dataclass(slots=True)
class ModelInput:
    messages: list[Message]
    system: str | None = None


class ContextBuilder(Protocol):
    def build(
        self, scope: RunContext, messages: list[Message]
    ) -> ModelInput | Awaitable[ModelInput]: ...


@dataclass(frozen=True, slots=True)
class ContextWindow:
    """Keep whole user exchanges, including every tool call and its reply."""

    max_exchanges: int | None = None

    def __post_init__(self):
        if self.max_exchanges is not None and (
            type(self.max_exchanges) is not int or self.max_exchanges < 1
        ):
            raise ValueError("max_exchanges must be a positive integer")

    async def build(self, scope: RunContext, messages: list[Message]) -> ModelInput:
        if self.max_exchanges is not None:
            remaining = self.max_exchanges
            for i in range(len(messages) - 1, -1, -1):
                if messages[i].role == "user" and not messages[i].metadata.get("context_memory"):
                    remaining -= 1
                    if not remaining:
                        pinned = [
                            m
                            for m in messages[:i]
                            if m.role == "system"
                            or (m.role == "user" and m.metadata.get("context_memory"))
                        ]
                        messages = pinned + messages[i:]
                        break
        system = scope.agent.instructions
        if callable(system):
            system = system(scope)
            if inspect.isawaitable(system):
                system = await system
            if not isinstance(system, str):
                raise TypeError("Dynamic instructions must return text")
        return ModelInput(messages, system)


def _exclusive_state(fn):
    @wraps(fn)
    async def guarded(
        agent, input=None, *, state=None, checkpoint_store=None, checkpoint_agents=None, **options
    ):
        model_selection = options.pop("checkpoint_model_selection", None)
        _check_agent(agent.name)
        session = options.get("session")
        if _tenant_id() is not None and session is not None:
            if not isinstance(session, TenantSession):
                raise TenantAccessDenied("A tenant-bound session is required")
            session._check()
        if isinstance(input, ApprovalDecision):
            _check_review()
            principal = _reviewer.get() or current_principal()
            if principal is not None:
                input = replace(input, reviewer=principal.subject)
        if checkpoint_store is not None:
            if state is not None:
                raise ValueError("Use the stored run ID, not a RunState, to resume")
            return await _durable_run(
                fn, agent, input, checkpoint_store, checkpoint_agents, options, model_selection
            )
        if state is None:
            factory = options.get("state_factory", RunState)
            state = factory(input=input, context=options.get("context"), agent_name=agent.name)
            state._tenant_id = _tenant_id()
        elif state._tenant_id != _tenant_id():
            raise TenantAccessDenied("Run state access denied")
        if state._running:
            raise RuntimeError("Run state is already executing")
        if isinstance(input, ApprovalDecision) and not state.paused and not state.done:
            raise ValueError("No pending approval for this decision")
        state._running = True
        try:
            return await fn(agent, input, state=state, **options)
        finally:
            state._running = False

    return guarded


async def _durable_run(
    fn: Callable[..., Awaitable[RunResult]],
    agent: Agent,
    input: Any,
    store: SQLiteRunCheckpointStore,
    agents: dict[str, Agent] | None,
    options: dict[str, Any],
    model_selection: str | None,
) -> RunResult:
    run_id = options.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip() or run_id == "run":
        raise ValueError("Checkpointed runs require an explicit, unique run_id")
    storage_id = _resource_key("checkpoint", run_id)
    factory = options.get("state_factory", RunState)
    context = options.get("context")
    if isinstance(input, ApprovalDecision):
        input = deepcopy(input)
        row = await asyncio.to_thread(store._read, storage_id)
        if row is None or row[0] != "paused":
            raise RunCheckpointError("Run has no available approval checkpoint")
        _, revision, root_agent, generation, payload = row
        if revision != store.revision or root_agent != agent.name:
            raise RunCheckpointError("Checkpoint runtime revision or root agent does not match")
        state = _restore_paused_state(payload, agent, agents, input, factory, context)
        _check_agent(state.agent_name)
        if input.approved and not _tool_allowed(
            state.agent_name, state.pending_approvals[0]["request"].tool_name
        ):
            raise TenantAccessDenied("Tool access denied")
        acquire = partial(store._claim, storage_id, generation)
        generation += 1
    else:
        generation = 0
        state = factory(input=input, context=context, agent_name=agent.name)
        state._tenant_id = _tenant_id()
        acquire = partial(store._start, storage_id, agent.name)
    owned = False

    async def acquire_checkpoint() -> None:
        nonlocal owned
        await asyncio.to_thread(acquire)
        owned = True

    state.run_id, state._running = run_id, True
    try:
        await await_session_mutation(acquire_checkpoint())
        result = await fn(agent, input, state=state, **options)
        if state.paused:
            payload = _snapshot(state, model_selection=model_selection)
            status = "paused"
        else:
            payload, status = None, "completed"
    except (asyncio.CancelledError, RunStopped):
        if owned:
            await await_session_mutation(
                asyncio.to_thread(store._finish, storage_id, generation, "cancelled")
            )
        raise
    except Exception:
        if owned:
            await await_session_mutation(
                asyncio.to_thread(store._finish, storage_id, generation, "failed")
            )
        raise
    finally:
        state._running = False
    await await_session_mutation(
        asyncio.to_thread(store._finish, storage_id, generation, status, payload)
    )
    return result


async def _stream_turn(
    stream, messages, tools, system, emit, run_id, turn, *, expose_deltas: bool
) -> ModelResponse:
    events = stream(messages, tools, system=system)
    response = None
    try:
        async for event in events:
            if response is not None:
                raise ValueError("Model stream yielded an event after its complete response")
            if isinstance(event, ModelTextDelta):
                if expose_deltas:
                    await emit(RawResponsesStreamEvent(event, run_id=run_id, turn=turn))
            elif isinstance(event, ModelResponse):
                response = event
            else:
                raise TypeError("Model stream must yield ModelTextDelta or ModelResponse")
    finally:
        close = getattr(events, "aclose", None)
        if close is not None:
            await close()
    if response is None:
        raise ValueError("Model stream ended without a complete response")
    return response


class Runner:
    @staticmethod
    def run_streamed(agent: Agent, input: Any = None, **options: Any) -> RunResultStreaming:
        """Run the same loop as run(), exposing model deltas and semantic events live."""
        return RunResultStreaming._start(
            lambda emit: Runner.run(agent, input, _stream_emit=emit, **options)
        )

    @staticmethod
    @_exclusive_state
    async def run(
        agent: Agent,
        input: Any = None,
        *,
        state: RunState | None = None,
        model: Model | None = None,
        model_router: ModelRouting | None = None,
        session: Session | None = None,
        prepare_history: Callable[[list[Message], Any], Awaitable[list[Message]]] | None = None,
        tracer: TurnTracer | None = None,
        tracing_config: TracingConfig | None = None,
        max_turns: int = 20,
        max_parallel_tools: int = 1,
        max_identical_tool_batches: int | None = 3,
        context: Any = None,
        retry_policy: RetryStrategy | None = None,
        tool_executor: ToolExecutor | None = None,
        context_factory: Callable[..., RunContext] = RunContext,
        context_builder: ContextBuilder | None = None,
        context_budget: ContextBudget | None = None,
        tool_access: ToolAccess | None = None,
        tool_execution: ToolExecutionPolicy | None = None,
        tool_policy: ToolPolicy | None = None,
        output_codec: OutputCodec | None = None,
        max_output_repairs: int = 1,
        tool_output_mapper: ToolOutputMapper | None = None,
        tool_error_handler: ToolErrorHandler | None = None,
        tool_registry_factory: Callable[..., ToolCatalog] = ToolRegistry,
        budget_factory: Callable[..., UsageBudget] = BudgetManager,
        policies: tuple[RunPolicy, ...] = (),
        token_budget: TokenBudget | None = None,
        hitl: ApprovalService | None = None,
        audit: AuditSink | None = None,
        run_id: str = "run",
        max_handoffs: int = 8,
        handoff_registry: Any = None,
        handoff_resolver: HandoffResolver = resolve_handoff,
        guardrail_evaluator: GuardrailEvaluator = evaluate,
        trace_scope: Callable[..., Any] = trace_turn,
        state_factory: Callable[..., RunState] = RunState,
        result_factory: Callable[..., RunResult] = RunResult,
        result_journal: ResultSink | None = None,
        checkpoint_store: SQLiteRunCheckpointStore | None = None,
        checkpoint_agents: dict[str, Agent] | None = None,
        model_turn_observer: Callable[[Model, ModelResponse, dict[str, int | bool]], None]
        | None = None,
        plan_only: bool = False,
        run_control: RunControl | None = None,
        step_observer: Callable[[int, str, list[Message]], Awaitable[None]] | None = None,
        initial_agent: Agent | None = None,
        _stream_emit: Callable[[StreamEvent], Awaitable[None]] | None = None,
        _account_parent_usage: Callable[[Any], None] | None = None,
        **kwargs: Any,
    ) -> RunResult:
        del kwargs, state_factory, checkpoint_store, checkpoint_agents
        if type(max_parallel_tools) is not int or max_parallel_tools < 1:
            raise ValueError("max_parallel_tools must be a positive integer")
        if max_identical_tool_batches is not None and (
            type(max_identical_tool_batches) is not int or max_identical_tool_batches < 1
        ):
            raise ValueError("max_identical_tool_batches must be a positive integer or None")
        if type(max_output_repairs) is not int or max_output_repairs < 0:
            raise ValueError("max_output_repairs must be a non-negative integer")
        assert state is not None
        if plan_only and state.paused:
            raise ValueError("Planning cannot resume a tool approval")
        if initial_agent is not None and (input is not None or state.turn or state.paused):
            raise ValueError("A continuation agent requires a new run over saved history")
        if state.done:
            raise ValueError("cannot resume a completed run")
        if state.run_id is None:
            state.run_id = run_id
        run_id = state.run_id
        state.context = context
        current = (
            state.pending_approvals[0]["agent"]
            if state.paused and state.pending_approvals
            else initial_agent or agent
        )
        _check_agent(current.name)
        if _stream_emit is not None:
            stream_journal = _StreamingJournal(run_id, _stream_emit)
            result_journal = (
                stream_journal
                if result_journal is None
                else _ResultFanout(result_journal, stream_journal)
            )
            await _stream_emit(AgentUpdatedStreamEvent(current))
        scope = context_factory(
            context=context,
            run_id=run_id,
            agent=current,
            turn=state.turn,
            usage=state.usage,
            shared=state.shared,
        )
        if inspect.isawaitable(scope):
            scope = await scope
        if context_builder is None:
            context_builder = ContextWindow()
        router = model_router if model_router is not None else ModelRouter(default=model)
        retry_policy = retry_policy if retry_policy is not None else RetryPolicy()
        hitl = hitl if hitl is not None else HITLController()
        audit = audit if audit is not None else AuditLogger()
        budget = budget_factory(token_budget)
        budget.input = state.usage.get("input_tokens", 0)
        budget.output = state.usage.get("output_tokens", 0)

        def account_usage(usage: Any) -> None:
            try:
                budget.account(usage)
            finally:
                state.usage["input_tokens"] = budget.input
                state.usage["output_tokens"] = budget.output
                for key in ("cached_input_tokens", "reasoning_output_tokens"):
                    count = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
                    if type(count) is int and count >= 0:
                        state.usage[key] = state.usage.get(key, 0) + count
                if _account_parent_usage is not None:
                    _account_parent_usage(usage)

        messages = state.history
        items: list[Any] = []
        batch = _ToolBatch(
            state,
            items,
            context,
            session,
            audit,
            run_id,
            hitl,
            retry_policy,
            tool_executor if tool_executor is not None else LocalToolExecutor(),
            result_journal,
            scope,
            tool_error_handler,
            tool_registry_factory,
            tool_policy,
            tool_output_mapper,
            tool_access if tool_access is not None else DefaultToolAccess(),
            tool_execution,
            max_parallel_tools,
            max_identical_tool_batches,
            account_usage,
        )

        return await _RunExecution(
            agent=current,
            input=input,
            state=state,
            messages=messages,
            items=items,
            scope=scope,
            batch=batch,
            router=router,
            context_builder=context_builder,
            options=_RunExecutionOptions(
                max_turns=max_turns,
                run_control=run_control,
                policies=policies,
                guardrail_evaluator=guardrail_evaluator,
                context=context,
                session=session,
                prepare_history=prepare_history,
                audit=audit,
                run_id=run_id,
                result_factory=result_factory,
                plan_only=plan_only,
                output_codec=output_codec,
                tool_registry_factory=tool_registry_factory,
                tool_policy=tool_policy,
                model_turn_observer=model_turn_observer,
                tracer=tracer,
                tracing_config=tracing_config,
                context_budget=context_budget,
                stream_emit=_stream_emit,
                account_usage=account_usage,
                max_output_repairs=max_output_repairs,
                initial_agent=initial_agent,
                max_handoffs=max_handoffs,
                handoff_resolver=handoff_resolver,
                handoff_registry=handoff_registry,
                step_observer=step_observer,
                trace_scope=trace_scope,
                retry_policy=retry_policy,
                result_journal=result_journal,
            ),
        ).execute()


@dataclass(frozen=True, slots=True)
class _RunExecutionOptions:
    max_turns: int
    run_control: RunControl | None
    policies: tuple[RunPolicy, ...]
    guardrail_evaluator: GuardrailEvaluator
    context: Any
    session: Session | None
    prepare_history: Callable[[list[Message], Any], Awaitable[list[Message]]] | None
    audit: AuditSink
    run_id: str
    result_factory: Callable[..., RunResult]
    plan_only: bool
    output_codec: OutputCodec | None
    tool_registry_factory: Callable[..., ToolCatalog]
    tool_policy: ToolPolicy | None
    model_turn_observer: Callable[[Model, ModelResponse, dict[str, int | bool]], None] | None
    tracer: TurnTracer | None
    tracing_config: TracingConfig | None
    context_budget: ContextBudget | None
    stream_emit: Callable[[StreamEvent], Awaitable[None]] | None
    account_usage: Callable[[Any], None]
    max_output_repairs: int
    initial_agent: Agent | None
    max_handoffs: int
    handoff_resolver: HandoffResolver
    handoff_registry: Any
    step_observer: Callable[[int, str, list[Message]], Awaitable[None]] | None
    trace_scope: Callable[..., Any]
    retry_policy: RetryStrategy
    result_journal: ResultSink | None


@dataclass(slots=True)
class _PreparedModelTurn:
    model: Model
    messages: list[Message]
    schemas: list[dict[str, Any]]
    system: str | None
    codec: OutputCodec | None
    registry: ToolCatalog | None
    visible: list[Tool]
    context_attributes: dict[str, int | bool] | None


class _RunExecution:
    """Coordinate one invocation after the public runner has built its services."""

    def __init__(
        self,
        *,
        agent: Agent,
        input: Any,
        state: RunState,
        messages: list[Any],
        items: list[Any],
        scope: RunContext[Any],
        batch: _ToolBatch,
        router: ModelRouting,
        context_builder: ContextBuilder,
        options: _RunExecutionOptions,
    ) -> None:
        self.current = agent
        self.input = input
        self.state = state
        self.messages = messages
        self.items = items
        self.scope = scope
        self.batch = batch
        self.router = router
        self.context_builder = context_builder
        self.options = options

    async def _drain_run_control(self, current: Agent, messages: list[Message]) -> None:
        options = self.options
        if options.run_control is None:
            return
        for text in options.run_control.drain():
            for policy in options.policies:
                await policy.check_input(options.context, current, text)
            await options.guardrail_evaluator(
                current.input_guardrails, options.context, current, text
            )
            steer = Message("user", text)
            messages.append(steer)
            if options.session is not None:
                await options.session.add_items([steer])

    def _run_control_pending(self) -> bool:
        control = self.options.run_control
        if control is None:
            return False
        control.check()
        return control.pending

    async def _prepare_model_turn(
        self,
        current: Agent,
        active_model: Model,
        messages: list[Message],
        correction: list[Message],
        catalogs: dict[int, tuple[Agent, ToolCatalog]],
    ) -> _PreparedModelTurn:
        options = self.options
        state = self.state
        scope = self.scope
        scope.agent, scope.turn = current, state.turn
        prompt = self.context_builder.build(scope, list(messages))
        if inspect.isawaitable(prompt):
            prompt = await prompt
        if not isinstance(prompt, ModelInput):
            raise TypeError("Context builder must return ModelInput")
        codec = options.output_codec if options.output_codec is not None else current.output_codec
        system = prompt.system
        hint: str | Awaitable[str] = ""
        if codec is not None:
            bind_model = getattr(codec, "bind_model", None)
            if callable(bind_model):
                active_model = bind_model(active_model)
            hint = codec.instructions(scope)
            if inspect.isawaitable(hint):
                hint = await hint
            if not isinstance(hint, str):
                raise TypeError("Output instructions must be text")
            system = "\n".join(filter(None, (system, hint)))
        registry = None
        visible: list[Tool] = []
        if not options.plan_only:
            if id(current) not in catalogs:
                registry = options.tool_registry_factory(current.tools)
                await collect_tools(registry, cast(list[ToolProvider], current.tool_sets))
                catalogs[id(current)] = (current, registry)
            else:
                registry = catalogs[id(current)][1]
            visible = [
                tool
                for tool in registry.as_function_tools()
                if not correction
                and _tool_allowed(current.name, tool.name)
                and await tool_enabled(scope, tool, options.tool_policy)
            ]
        model_messages = prompt.messages + correction
        schemas = [tool.schema() for tool in visible]
        if options.context_budget is not None:
            model_messages = options.context_budget.fit(
                active_model, prompt.messages, schemas, system=system, repair=correction
            )
        context_attributes = None
        if options.model_turn_observer is not None or (
            options.tracer is not None
            and options.tracing_config
            and options.tracing_config.get("include_model_spans")
            and options.tracing_config.get("include_context_manifest")
        ):
            context_attributes = context_manifest(
                model_messages,
                messages_before_budget=len(prompt.messages) + len(correction),
                tool_count=len(schemas),
                repair_count=len(correction),
                builder_instructions=bool(prompt.system),
                codec_instructions=bool(hint),
            )
        return _PreparedModelTurn(
            active_model,
            model_messages,
            schemas,
            system,
            codec,
            registry,
            visible,
            context_attributes,
        )

    async def execute(self) -> RunResult:
        input = self.input
        state = self.state
        current = self.current
        messages = self.messages
        items = self.items
        scope = self.scope
        batch = self.batch
        router = self.router
        options = self.options

        max_turns = options.max_turns
        run_control = options.run_control
        policies = options.policies
        guardrail_evaluator = options.guardrail_evaluator
        context = options.context
        session = options.session
        prepare_history = options.prepare_history
        audit = options.audit
        run_id = options.run_id
        result_factory = options.result_factory
        plan_only = options.plan_only
        tool_registry_factory = options.tool_registry_factory
        model_turn_observer = options.model_turn_observer
        tracer = options.tracer
        tracing_config = options.tracing_config
        context_budget = options.context_budget
        stream_emit = options.stream_emit
        account_usage = options.account_usage
        max_output_repairs = options.max_output_repairs
        initial_agent = options.initial_agent
        max_handoffs = options.max_handoffs
        handoff_resolver = options.handoff_resolver
        handoff_registry = options.handoff_registry
        step_observer = options.step_observer
        trace_scope = options.trace_scope
        retry_policy = options.retry_policy
        result_journal = options.result_journal

        repairs = 0
        correction: list[Message] = []
        if state.paused:
            if run_control is not None:
                run_control.check()
            if not state.pending_approvals:
                raise ValueError("paused state has no pending approval")
            decision = input if isinstance(input, ApprovalDecision) else None
            if decision is None:
                raise ValueError("resume requires an ApprovalDecision")
            pending = state.pending_approvals[0]
            current = pending["agent"]
            try:
                registry = pending.get("registry")
                if registry is None:
                    registry = tool_registry_factory(current.tools)
                    await collect_tools(registry, cast(list[ToolProvider], current.tool_sets))
                await batch.execute(
                    current,
                    pending.get("remaining", [pending["tool_call"]]),
                    decision,
                    registry=registry,
                    visible=pending.get("visible"),
                )
            except Exception as exc:
                state.error = exc
                await audit.record(
                    "run.error", run_id, agent=current.name, error=type(exc).__name__
                )
                raise
            state.error = None
            if state.paused:
                return result_factory("", current, items, dict(state.usage), state)
        else:
            if not messages and session is not None:
                messages = list(await session.get_items())
            guard_input = input
            if initial_agent is not None:
                guard_input = next(
                    (item.content for item in reversed(messages) if item.role == "user"), None
                )
            for policy in policies:
                await policy.check_input(context, current, guard_input)
            await guardrail_evaluator(current.input_guardrails, context, current, guard_input)
            if prepare_history is not None and state.turn == 0:
                messages = await prepare_history(messages, input)
            if input is not None:
                user_message = Message("user", input)
                messages.append(user_message)
                if session is not None:
                    await session.add_items([user_message])
            state.input = guard_input if guard_input is not None else state.input
            state.history = messages
            await audit.record("run.started", run_id, agent=current.name)

        catalogs: dict[int, tuple[Agent, ToolCatalog]] = {}
        while state.turn < max_turns:
            await self._drain_run_control(current, messages)
            if step_observer is not None:
                await step_observer(state.turn, current.name, list(messages))
            try:
                active_model = await ModelRouter.validate_model(
                    router.resolve(current, context), current
                )
            except Exception as exc:
                state.error = exc
                await audit.record(
                    "run.error", run_id, agent=current.name, error=type(exc).__name__
                )
                raise
            state.turn += 1
            state.usage["turns"] += 1
            state.agent_name = current.name
            try:
                with trace_scope(
                    tracer, tracing_config, agent=current.name, turn=state.turn, run_id=run_id
                ):
                    prepared = await self._prepare_model_turn(
                        current, active_model, messages, correction, catalogs
                    )
                    active_model = prepared.model
                    model_messages = prepared.messages
                    schemas = prepared.schemas
                    system = prepared.system
                    codec = prepared.codec
                    registry = prepared.registry
                    visible = prepared.visible
                    context_attributes = prepared.context_attributes
                    stream = getattr(active_model, "stream", None) if stream_emit else None
                    if stream_emit is not None and callable(stream):
                        response = await _trace_model_call(
                            tracer,
                            tracing_config,
                            active_model,
                            _stream_turn,
                            stream,
                            model_messages,
                            schemas,
                            system,
                            stream_emit,
                            run_id,
                            state.turn,
                            expose_deltas=not (current.output_guardrails or policies or codec),
                            context_attributes=context_attributes,
                        )
                    else:
                        generate = active_model.generate
                        if (
                            tracer is not None
                            and tracing_config
                            and tracing_config.get("include_model_spans")
                        ):
                            generate = partial(
                                _trace_model_call,
                                tracer,
                                tracing_config,
                                active_model,
                                generate,
                                context_attributes=context_attributes,
                            )
                        response = await state.call(
                            retry_policy,
                            generate,
                            model_messages,
                            schemas,
                            system=system,
                        )
                    account_usage(response.usage)
                    if model_turn_observer is not None:
                        assert context_attributes is not None
                        if isinstance(context_budget, ContextBudget):
                            estimated_input = context_budget.count_tokens(
                                active_model, model_messages, schemas, system=system
                            )
                            context_attributes = {
                                **context_attributes,
                                "agentic.context.estimated_input_tokens": estimated_input,
                                "agentic.context.input_limit": context_budget.input_limit,
                            }
                        model_turn_observer(active_model, response, context_attributes)
                    if self._run_control_pending():
                        continue
                    if plan_only and (response.tool_calls or response.handoff):
                        raise OutputValidationError("Planning cannot invoke tools or hand off")
                    await audit.record(
                        "model.response",
                        run_id,
                        agent=current.name,
                        tool_calls=len(response.tool_calls),
                    )
                    if correction and (response.handoff or response.tool_calls):
                        raise OutputValidationError("Output repair cannot invoke tools or hand off")
                    if response.handoff:
                        if state.handoffs >= max_handoffs:
                            raise RuntimeError("Maximum handoffs exceeded")
                        _check_agent(response.handoff)
                        target = await handoff_resolver(current, response.handoff, handoff_registry)
                        _check_agent(target.name)
                        if result_journal is not None:
                            await result_journal.handoff_requested(response.handoff)
                        state.handoffs += 1
                        items.append({"type": "handoff", "from": current.name, "to": target.name})
                        await audit.record(
                            "agent.handoff", run_id, source=current.name, target=target.name
                        )
                        current = target
                        if result_journal is not None:
                            await result_journal.handoff_completed(target.name)
                        if stream_emit is not None:
                            await stream_emit(AgentUpdatedStreamEvent(target))
                        state.history = messages
                        state.agent_name = current.name
                        continue
                    if response.tool_calls:
                        assert registry is not None
                        await batch.start(
                            current,
                            response.tool_calls,
                            registry,
                            frozenset(t.name for t in visible),
                        )
                        if state.paused:
                            return result_factory("", current, items, dict(state.usage), state)
                        continue
                    output = response.text
                    if codec is not None:
                        try:
                            output = codec.parse(scope, response.text)
                            if inspect.isawaitable(output):
                                output = await output
                        except OutputValidationError:
                            await audit.record("output.invalid", run_id, agent=current.name)
                            if repairs >= max_output_repairs or state.turn >= max_turns:
                                raise
                            repairs += 1
                            state.usage["output_repairs"] = repairs
                            correction = [
                                Message("assistant", response.text),
                                Message(
                                    "user",
                                    "Fix the format using existing results only.",
                                ),
                            ]
                            continue
                    await guardrail_evaluator(
                        current.output_guardrails, context, current, output, phase="output"
                    )
                    for policy in policies:
                        await policy.check_output(context, current, output)
                    if self._run_control_pending():
                        continue
                    final_message = Message("assistant", response.text)
                    messages.append(final_message)
                    if session is not None:
                        await session.add_items([final_message])
                    state.done = True
                    state.history = messages
                    await audit.record("run.completed", run_id, agent=current.name)
                    if (result_journal := options.result_journal) is not None:
                        await result_journal.message(response.text)
                    return result_factory(output, current, items, dict(state.usage), state)
            except Exception as exc:
                state.error = exc
                state.history = messages
                await audit.record(
                    "run.error", run_id, agent=current.name, error=type(exc).__name__
                )
                raise
        state.error = RuntimeError("Maximum turns exceeded")
        raise state.error


class ToolLoopError(RuntimeError):
    """The model requested the same tool batch too many turns in a row."""


@dataclass(slots=True)
class _ToolBatch:
    state: RunState
    items: list[Any]
    context: Any
    session: Session | None
    audit: AuditSink
    run_id: str
    hitl: ApprovalService
    retry: RetryStrategy
    executor: ToolExecutor
    journal: ResultSink | None
    scope: RunContext
    error_handler: ToolErrorHandler | None
    registry_factory: Callable[..., ToolCatalog]

    policy: ToolPolicy | None
    output_mapper: ToolOutputMapper | None

    access: ToolAccess
    execution: ToolExecutionPolicy | None
    max_parallel_tools: int
    max_identical_tool_batches: int | None
    account_usage: Callable[[Any], None]

    async def invoke(self, tool, call, settings, lookup_error=None, *, approved=False):
        scope = self.scope.for_tool(call.name, call.id)
        token = _active_tool.set(scope)
        usage_token = _active_usage_account.set(self.account_usage)
        try:
            if lookup_error is not None:
                raise lookup_error
            if approved or isinstance(tool, _SubagentTool):
                operation = self.executor.execute(tool, call.arguments, context=self.context)
            else:
                operation = self.state.call(
                    settings.retry_policy if settings.retry_policy is not None else self.retry,
                    self.executor.execute,
                    tool,
                    call.arguments,
                    context=self.context,
                )
            if settings.timeout is not None:
                return await asyncio.wait_for(operation, settings.timeout), False
            return await operation, False
        except (BudgetExceeded, PermissionError):
            raise
        except Exception as exc:
            if self.error_handler is None:
                raise
            output = self.error_handler(scope, exc)
            if inspect.isawaitable(output):
                output = await output
            if not isinstance(output, str):
                raise TypeError("Tool error handler must return text") from exc
            return output, True
        finally:
            _active_usage_account.reset(usage_token)
            _active_tool.reset(token)

    async def authorize(self, tool, call):
        if not _tool_allowed(self.scope.agent.name, tool.name):
            raise TenantAccessDenied("Tool access denied")
        allowed = self.access.authorize(self.scope, tool, call)
        if inspect.isawaitable(allowed):
            allowed = await allowed
        if allowed is not True:
            raise PermissionError(f"Tool access denied: {call.name}")
        if not await tool_enabled(self.scope, tool, self.policy):
            raise PermissionError(f"Tool disabled: {tool.name}")

    async def append(self, message: Message) -> None:
        self.state.history.append(message)
        if self.session is not None:
            await self.session.add_items([message])

    async def start(
        self,
        agent: Agent,
        raw_calls: list[ToolCall],
        registry: ToolCatalog,
        visible: frozenset[str],
    ) -> None:
        calls = [
            call
            if isinstance(call, ToolCall)
            else ToolCall(call.get("name", ""), call.get("arguments", {}), call.get("id", ""))
            for call in raw_calls
        ]
        if any(not _tool_allowed(agent.name, call.name) for call in calls):
            raise TenantAccessDenied("Tool access denied")
        await self.check_loop(agent, calls)
        await self.append(
            Message(
                "assistant",
                "",
                metadata={
                    "tool_calls": deepcopy(calls),
                    "tool_batch": [self.run_id, agent.name, self.state.handoffs],
                },
            )
        )
        if await self.try_parallel(calls, registry, visible):
            return
        await self.execute(agent, calls, registry=registry, visible=visible)

    async def check_loop(self, agent: Agent, calls: list[ToolCall]) -> None:
        limit = self.max_identical_tool_batches
        if limit is None or self.state.turn <= limit:
            return
        marker = [self.run_id, agent.name, self.state.handoffs]
        repetitions = 0
        for message in reversed(self.state.history):
            if message.role == "tool":
                continue
            if message.role != "assistant" or message.metadata.get("tool_batch") != marker:
                break
            unmatched = list(message.metadata["tool_calls"])
            if len(unmatched) != len(calls):
                break
            for call in calls:
                for i, previous in enumerate(unmatched):
                    if call.name == previous.name and call.arguments == previous.arguments:
                        unmatched.pop(i)
                        break
            if unmatched:
                break
            repetitions += 1
            if repetitions == limit:
                await self.audit.record("tool.loop_detected", self.run_id, agent=agent.name)
                raise ToolLoopError(f"Identical tool batch exceeded {limit} consecutive turns")

    async def try_parallel(
        self, calls: list[ToolCall], registry: ToolCatalog, visible: frozenset[str]
    ) -> bool:
        if (
            self.max_parallel_tools == 1
            or len(calls) < 2
            or type(self.access) is not DefaultToolAccess
        ):
            return False
        try:
            tools = [registry.resolve(call.name) for call in calls]
        except UnknownToolError:
            return False
        if any(getattr(tool, "needs_approval", False) is not False for tool in tools):
            return False
        prepared = []
        for call, tool in zip(calls, tools, strict=True):
            if call.name not in visible:
                raise PermissionError(f"Tool disabled: {call.name}")
            await self.authorize(tool, call)
            prepared.append((call, tool, await self.execution_settings(tool, call)))
        for offset in range(0, len(prepared), self.max_parallel_tools):
            group = prepared[offset : offset + self.max_parallel_tools]
            if self.journal is not None:
                for call, _, _ in group:
                    await self.journal.tool_called(call)
            tasks = [
                asyncio.create_task(self.invoke(tool, call, settings))
                for call, tool, settings in group
            ]
            try:
                outputs = await asyncio.gather(*tasks)
            finally:
                if any(not task.done() for task in tasks):
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
            for (call, _, _), (output, failed) in zip(group, outputs, strict=True):
                await self.store_output(call, output, failed, approved=False)
        return True

    async def execute(
        self,
        agent: Agent,
        calls: list[ToolCall],
        resume: ApprovalDecision | None = None,
        *,
        registry: ToolCatalog | None = None,
        visible: frozenset[str] | None = None,
    ) -> None:
        if registry is None:
            registry = self.registry_factory(agent.tools)
        for index, call in enumerate(calls):
            decision = resume if index == 0 else None
            if (decision is None or decision.approved) and not _tool_allowed(agent.name, call.name):
                raise TenantAccessDenied("Tool access denied")
            lookup_error = None
            try:
                tool = registry.resolve(call.name)
            except UnknownToolError as exc:
                if self.error_handler is None or (index == 0 and resume is not None):
                    raise
                tool, lookup_error = None, exc
            if tool is not None and visible is not None and call.name not in visible:
                raise PermissionError(f"Tool disabled: {call.name}")
            if decision is not None:
                request = self.state.pending_approvals[0]["request"]
            elif tool is not None:
                await self.authorize(tool, call)
                required = self.access.requires_approval(self.scope, tool, call)
                if inspect.isawaitable(required):
                    required = await required
                if not isinstance(required, bool):
                    raise TypeError("requires_approval must return bool")
                if required:
                    request = ApprovalRequest(
                        call.id
                        or f"{self.state.turn}:{call.name}:{self.state.usage['tool_calls']}",
                        call.name,
                        deepcopy(call.arguments),
                    )
                    if request.id in self.state._approval_ids:
                        raise ValueError(f"Duplicate approval id: {request.id}")
                    self.state._approval_ids.add(request.id)
                    decision = await self.hitl.request(deepcopy(request))
                    if decision is None:
                        self.state.pending_approvals.append(
                            {
                                "request": request,
                                "agent": agent,
                                "tool_call": call,
                                "remaining": calls[index:],
                                "registry": registry,
                                "visible": visible,
                            }
                        )
                        self.state.paused = True
                        await self.audit.record("approval.pending", self.run_id, tool=call.name)
                        return
            if decision is not None:
                if not isinstance(decision, ApprovalDecision) or decision.request_id != request.id:
                    raise ValueError("approval decision does not match pending request")
                if type(decision.approved) is not bool:
                    raise ValueError("Approval must be a boolean")
                if decision.approved:
                    if request.tool_name != call.name or request.arguments != call.arguments:
                        raise ValueError("Tool call changed after approval request")
                    await self.authorize(tool, call)
                if not decision.approved and index == 0 and resume is not None:
                    self.state.pending_approvals.pop(0)
                    self.state.paused = False
                if not decision.approved:
                    await self.audit.record(
                        "approval.rejected", self.run_id, tool=call.name, reviewer=decision.reviewer
                    )
                    raise ApprovalRejected(f"Tool call rejected: {call.name}")
            settings = await self.execution_settings(tool, call)
            if self.journal is not None:
                await self.journal.tool_called(call)
            if decision is not None:
                if request.tool_name != call.name or request.arguments != call.arguments:
                    raise ValueError("Tool call changed after approval request")
                call = deepcopy(call)
            if index == 0 and resume is not None:
                self.state.pending_approvals.pop(0)
                self.state.paused = False
            output, failed = await self.invoke(
                tool, call, settings, lookup_error, approved=decision is not None
            )
            await self.store_output(call, output, failed, approved=decision is not None)

    async def execution_settings(self, tool, call: ToolCall) -> ToolExecution:
        if self.execution is None or tool is None:
            return ToolExecution()
        settings = self.execution(self.scope, tool, call)
        if inspect.isawaitable(settings):
            settings = await settings
        if not isinstance(settings, ToolExecution):
            raise TypeError("Tool execution policy must return ToolExecution")
        return settings

    async def store_output(
        self, call: ToolCall, output: Any, failed: bool, *, approved: bool
    ) -> None:
        if self.output_mapper is not None and not failed:
            output = self.output_mapper(self.scope.for_tool(call.name, call.id), output)
            if inspect.isawaitable(output):
                output = await output
        self.items.extend([call, output])
        self.state.usage["tool_calls"] += 1
        await self.append(Message("tool", output, name=call.name, tool_call_id=call.id))
        if self.journal is not None:
            await self.journal.tool_output(call, output)
        await self.audit.record(
            "tool.failed" if failed else "tool.completed",
            self.run_id,
            tool=call.name,
            approved=approved,
        )
