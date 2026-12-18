from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from functools import wraps
from typing import Any, Protocol

from .agent import Agent, Message, Model, ModelRouter, ToolCall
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
from .governance import (
    ApprovalDecision,
    ApprovalRequest,
    AuditLogger,
    BudgetManager,
    HITLController,
    TokenBudget,
)
from .handoffs import resolve_handoff
from .memory import Session
from .policies import RetryPolicy, evaluate
from .result import (
    OutputCodec,
    OutputValidationError,
    RunResult,
)
from .tools import (
    DefaultToolAccess,
    LocalToolExecutor,
    RunContext,
    ToolAccess,
    ToolErrorHandler,
    ToolExecution,
    ToolExecutionPolicy,
    ToolExecutor,
    ToolOutputMapper,
    ToolPolicy,
    ToolRegistry,
    UnknownToolError,
    _active_tool,
    collect_tools,
    tool_enabled,
)
from .tracing import TracingConfig, trace_turn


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
    async def guarded(agent, input=None, *, state=None, **options):
        if state is None:
            factory = options.get("state_factory", RunState)
            state = factory(input=input, context=options.get("context"), agent_name=agent.name)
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


class Runner:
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
        context: Any = None,
        retry_policy: RetryStrategy | None = None,
        tool_executor: ToolExecutor | None = None,
        context_factory: Callable[..., RunContext] = RunContext,
        context_builder: ContextBuilder | None = None,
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
        **kwargs: Any,
    ) -> RunResult:
        del kwargs, state_factory
        if type(max_output_repairs) is not int or max_output_repairs < 0:
            raise ValueError("max_output_repairs must be a non-negative integer")
        repairs = 0
        correction: list[Message] = []
        assert state is not None
        if state.done:
            raise ValueError("cannot resume a completed run")
        if state.run_id is None:
            state.run_id = run_id
        run_id = state.run_id
        state.context = context
        current = (
            state.pending_approvals[0]["agent"]
            if state.paused and state.pending_approvals
            else agent
        )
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
        )

        if state.paused:
            if not state.pending_approvals:
                raise ValueError("paused state has no pending approval")
            decision = input if isinstance(input, ApprovalDecision) else None
            if decision is None:
                raise ValueError("resume requires an ApprovalDecision")
            pending = state.pending_approvals[0]
            current = pending["agent"]
            try:
                await batch.execute(
                    current,
                    pending.get("remaining", [pending["tool_call"]]),
                    decision,
                    registry=pending.get("registry"),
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
            for policy in policies:
                await policy.check_input(context, current, input)
            await guardrail_evaluator(current.input_guardrails, context, current, input)
            if not messages and session is not None:
                messages = list(await session.get_items())
            if prepare_history is not None and state.turn == 0:
                messages = await prepare_history(messages, input)
            if input is not None:
                user_message = Message("user", input)
                messages.append(user_message)
                if session is not None:
                    await session.add_items([user_message])
            state.input = input if input is not None else state.input
            state.history = messages
            await audit.record("run.started", run_id, agent=current.name)

        catalogs: dict[int, tuple[Agent, ToolCatalog]] = {}
        while state.turn < max_turns:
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
                    scope.agent, scope.turn = current, state.turn
                    prompt = context_builder.build(scope, list(messages))
                    if inspect.isawaitable(prompt):
                        prompt = await prompt
                    if not isinstance(prompt, ModelInput):
                        raise TypeError("Context builder must return ModelInput")
                    codec = output_codec if output_codec is not None else current.output_codec
                    system = prompt.system
                    if codec is not None:
                        hint = codec.instructions(scope)
                        if inspect.isawaitable(hint):
                            hint = await hint
                        if not isinstance(hint, str):
                            raise TypeError("Output instructions must be text")
                        system = "\n".join(filter(None, (system, hint)))
                    if id(current) not in catalogs:
                        registry = tool_registry_factory(current.tools)
                        await collect_tools(registry, current.tool_sets)
                        catalogs[id(current)] = (current, registry)
                    else:
                        registry = catalogs[id(current)][1]
                    visible = [
                        tool
                        for tool in registry.as_function_tools()
                        if not correction and await tool_enabled(scope, tool, tool_policy)
                    ]
                    response = await state.call(
                        retry_policy,
                        active_model.generate,
                        prompt.messages + correction,
                        [tool.schema() for tool in visible],
                        system=system,
                    )
                    budget.account(response.usage)
                    state.usage["input_tokens"] = budget.input
                    state.usage["output_tokens"] = budget.output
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
                        target = await handoff_resolver(current, response.handoff, handoff_registry)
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
                        state.history = messages
                        state.agent_name = current.name
                        continue
                    if response.tool_calls:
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
                    final_message = Message("assistant", response.text)
                    messages.append(final_message)
                    if session is not None:
                        await session.add_items([final_message])
                    state.done = True
                    state.history = messages
                    await audit.record("run.completed", run_id, agent=current.name)
                    if result_journal is not None:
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

    async def invoke(self, tool, call, settings, lookup_error=None):
        scope = self.scope.for_tool(call.name, call.id)
        token = _active_tool.set(scope)
        try:
            if lookup_error is not None:
                raise lookup_error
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
        except PermissionError:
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
            _active_tool.reset(token)

    async def authorize(self, tool, call):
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
        await self.append(Message("assistant", "", metadata={"tool_calls": calls}))
        await self.execute(agent, calls, registry=registry, visible=visible)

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
            lookup_error = None
            try:
                tool = registry.resolve(call.name)
            except UnknownToolError as exc:
                if self.error_handler is None or (index == 0 and resume is not None):
                    raise
                tool, lookup_error = None, exc
            if tool is not None and visible is not None and call.name not in visible:
                raise PermissionError(f"Tool disabled: {call.name}")
            decision = resume if index == 0 else None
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
                    raise PermissionError(f"Tool call rejected: {call.name}")
            settings = ToolExecution()
            if self.execution is not None and tool is not None:
                settings = self.execution(self.scope, tool, call)
                if inspect.isawaitable(settings):
                    settings = await settings
                if not isinstance(settings, ToolExecution):
                    raise TypeError("Tool execution policy must return ToolExecution")
            if self.journal is not None:
                await self.journal.tool_called(call)
            if decision is not None:
                if request.tool_name != call.name or request.arguments != call.arguments:
                    raise ValueError("Tool call changed after approval request")
                call = deepcopy(call)
            if index == 0 and resume is not None:
                self.state.pending_approvals.pop(0)
                self.state.paused = False
            output, failed = await self.invoke(tool, call, settings, lookup_error)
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
                approved=decision is not None,
            )
