from __future__ import annotations

import asyncio
import copy
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from typing import Any
from uuid import uuid4

from anyio import CancelScope, create_task_group, current_time, fail_after
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.types import Receive, Scope, Send

from agentic import (
    Agent,
    AgentRuntime,
    ApprovalDecision,
    RunResult,
)
from agentic.agent import Message
from agentic.checkpoints import RunCheckpointError, SQLiteRunCheckpointStore
from agentic.memory.session import InMemorySession, await_session_mutation
from agentic.result import JsonOutput
from agentic.tenancy import TenantPrincipal, TenantSession, tenant_scope
from agentic.tracing.cost import TokenRates
from api.errors import (
    ModelUnavailable,
    _approval_response,
    _ApprovalUnsupported,
    _error,
)
from api.limits import ChatLimits
from api.schemas.chat import ChatError, ChatRequest, ChatResult
from api.schemas.events import RunEvent
from api.schemas.planning import Plan
from api.schemas.runs import ApprovalSubmission, ApprovalView
from api.schemas.tasks import JobResult, JobStatus
from api.services.activity import ActivityMetrics, project_event
from api.services.artifacts import ArtifactStore
from api.services.capabilities import ModelCatalog, ModelDirectory
from api.services.jobs import Job, JobQueue
from api.services.run_controls import RunControls
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceError, WorkspaceStore


class _SSE(StreamingResponse):
    media_type = "text/event-stream"

    def __init__(self, events: AsyncGenerator[str, None], status_code: int = 200):
        self._events = events
        super().__init__(
            events,
            status_code=status_code,
            headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Watch for disconnects even when an upstream model is not sending events.
        async with create_task_group() as tasks:

            async def transmit() -> None:
                try:
                    await self.stream_response(send)
                except OSError:
                    pass  # The peer disconnected during a send.
                finally:
                    with CancelScope(shield=True):
                        await self._events.aclose()
                    tasks.cancel_scope.cancel()

            tasks.start_soon(transmit)
            await self.listen_for_disconnect(receive)
            tasks.cancel_scope.cancel()


class PlanOutput(JsonOutput):
    def __init__(self) -> None:
        super().__init__(Plan)

    def instructions(self, context: Any) -> str:
        return str(super().instructions(context)) + "\nDraft a plan only. Do not execute any step."


def _result(result: RunResult, run_id: str, metrics: ActivityMetrics | None) -> ChatResult:
    if result.state is not None and result.state.paused:
        raise _ApprovalUnsupported
    output = result.final_output
    if isinstance(output, BaseModel):
        output = output.model_dump(mode="json")
    payload = ChatResult(run_id=run_id, output=output, usage=result.usage)
    if metrics is not None and metrics.context is not None:
        payload.context = metrics.context
        if metrics.cost is not None:
            payload.estimated_cost_usd = metrics.cost
    return payload


def _frame(event: str, data: BaseModel) -> str:
    return f"event: {event}\ndata: {data.model_dump_json(exclude_unset=True)}\n\n"


def _paused(result: RunResult) -> bool:
    return result.state is not None and result.state.paused


class RunService:
    def __init__(
        self,
        *,
        factory: Callable[[str | None], AgentRuntime] | None,
        managed_models: bool,
        tenant_runtime_factory: Callable[[TenantPrincipal], AgentRuntime] | None,
        tenant_agent: str,
        limits: ChatLimits,
        checkpoint_store: SQLiteRunCheckpointStore | None,
        checkpoint_agents: dict[str, Agent] | None,
        token_rates: Mapping[tuple[str, str], TokenRates] | None,
        workspace_store: WorkspaceStore | None,
        artifact_store: ArtifactStore | None,
        task_store: SQLiteTaskStore | None = None,
        model_catalog: ModelDirectory | None = None,
    ) -> None:
        self.factory = factory
        self.managed_models = managed_models
        self.model_catalog = model_catalog or ModelCatalog()
        self.tenant_runtime_factory = tenant_runtime_factory
        self.tenant_agent = tenant_agent
        self.limits = limits
        self.checkpoint_store = checkpoint_store
        self.checkpoint_agents = dict(checkpoint_agents or {})
        self.checkpoint_options: dict[str, Any] = (
            {
                "checkpoint_store": checkpoint_store,
                "checkpoint_agents": self.checkpoint_agents,
            }
            if checkpoint_store is not None
            else {}
        )
        self.rates = dict(token_rates or {})
        self.workspace_store = workspace_store
        self.artifact_store = artifact_store
        self.controls = RunControls()
        self.jobs = JobQueue(min(8, limits.max_in_flight), task_store)

    async def task_checkpoint_status(self, job: Job) -> str | None:
        if self.checkpoint_store is None:
            return None
        principal = TenantPrincipal(*job.owner, {self.tenant_agent: frozenset()})
        try:
            with tenant_scope(principal):
                return await self.checkpoint_store.get_status(job.id, root_agent=self.tenant_agent)
        except RunCheckpointError:
            return None

    def submit_task(self, principal: TenantPrincipal, body: ChatRequest) -> Job:
        """Queue a chat request as a tracked background job."""

        async def execute(run_id: str) -> tuple[JobStatus, JobResult]:
            result = await self.execute_chat(body, "activity", principal, run_id)
            if isinstance(result, ChatResult):
                return "completed", result
            payload = ChatError.model_validate_json(bytes(result.body))
            status: JobStatus = "failed"
            if payload.code == "approval_required":
                status = "paused"
            elif payload.code == "run_stopped":
                status = "cancelled"
            return status, payload

        return self.jobs.submit(principal, execute, body.session_id)

    def job_status(self, principal: TenantPrincipal, run_id: str) -> JobStatus | None:
        try:
            return self.jobs.get(principal, run_id).status
        except WorkspaceError:
            return None

    def run_options(
        self, activity: bool, *, planning: bool = False
    ) -> tuple[ActivityMetrics | None, dict[str, Any]]:
        metrics = ActivityMetrics(self.rates) if activity or self.rates else None
        options = {} if planning else dict(self.checkpoint_options)
        if metrics is not None:
            options["model_turn_observer"] = metrics.observe
        if planning:
            options.update(plan_only=True, output_codec=PlanOutput(), session=None)
        return metrics, options

    @asynccontextmanager
    async def resume_job(
        self, job: Job | None, principal: TenantPrincipal | None
    ) -> AsyncIterator[dict[str, Any]]:
        if job is None:
            yield {}
            return
        assert self.checkpoint_store is not None and principal is not None
        self.jobs.ensure_capacity()
        job.start_resume()
        try:
            owner = TenantPrincipal(*job.owner, {self.tenant_agent: frozenset()})
            with self.controls.attach(owner, job.id) as options:
                job.cancel_resume = options["run_control"].stop
                yield dict(options)
        finally:
            job.cancel_resume = None
            if job.status == "running":
                with CancelScope(shield=True), tenant_scope(principal):
                    status = await self.checkpoint_store.get_status(
                        job.id, root_agent=self.tenant_agent
                    )
                if status == "paused":
                    job.update("paused", ChatError(code="approval_required", run_id=job.id))
                elif status == "cancelled":
                    job.update("cancelled")
                else:
                    job.update("failed", ChatError(code="run_failed", run_id=job.id))

    async def publish(
        self, result: RunResult, payload: ChatResult, principal: TenantPrincipal | None
    ) -> None:
        if self.artifact_store is not None and principal is not None:
            payload.artifacts = await self.artifact_store.record(principal, payload.run_id, result)

    def _validate_model(self, model: str | None) -> None:
        if model is not None and not self.model_catalog.allows(model):
            raise ModelUnavailable(model)

    @staticmethod
    def _apply_model(runtime: AgentRuntime, model: str | None) -> None:
        if model is None:
            return
        current = getattr(runtime, "model", None) or getattr(runtime.agent, "model", None)
        if current is None or not hasattr(current, "model") or current.model == model:
            return
        clone = copy.copy(current)
        clone.model = model
        runtime.model = clone
        runtime.agent.model = clone

    @asynccontextmanager
    async def open_runtime(
        self, principal: TenantPrincipal | None, model: str | None = None
    ) -> AsyncIterator[AgentRuntime]:
        self._validate_model(model)
        with tenant_scope(principal) if principal is not None else nullcontext():
            if self.tenant_runtime_factory is None:
                assert self.factory is not None
                runtime = self.factory(model)
            else:
                assert principal is not None
                runtime = self.tenant_runtime_factory(principal)
            try:
                if principal is not None and runtime.agent.name != self.tenant_agent:
                    raise ValueError("Runtime factory returned the wrong entry agent")
                if not self.managed_models:
                    self._apply_model(runtime, model)
                yield runtime
            finally:
                with CancelScope(shield=True):
                    await runtime.aclose()

    @asynccontextmanager
    async def conversation(
        self,
        principal: TenantPrincipal | None,
        key: str | None,
        run_id: str,
        *,
        planning: bool = False,
        resuming: bool = False,
        continuing: bool = False,
    ) -> AsyncIterator[tuple[dict[str, Any], Callable[[RunResult], Awaitable[None]] | None]]:
        workspace = self.workspace_store
        binding = None
        if resuming and workspace is not None and principal is not None:
            binding = await asyncio.to_thread(workspace.run_session, principal, run_id)
            if binding is not None:
                key = binding[0]
        if key is None:
            yield {}, None
            return
        if workspace is None or principal is None:
            raise WorkspaceError("workspace_unavailable", 409)
        async with workspace.lock(key):
            version, messages = await workspace.load(principal, key)
            if binding is not None and version != binding[1]:
                raise WorkspaceError("session_conflict", 409)
            if not resuming and not planning and self.checkpoint_store is not None:
                await await_session_mutation(
                    asyncio.to_thread(
                        workspace.bind_run,
                        principal,
                        run_id,
                        key,
                        version,
                    )
                )
            session_options: dict[str, Any] = {}
            if continuing:
                session_options["continuation_agent"] = await asyncio.to_thread(
                    workspace.continuation_agent,
                    principal,
                    key,
                )
            if not planning:

                async def save_step(turn: int, agent: str, history: list[Message]) -> None:
                    await asyncio.to_thread(
                        workspace.save_step, principal, key, run_id, turn, agent, history
                    )

                session_options["step_observer"] = save_step
            if not resuming:
                with tenant_scope(principal):
                    session = TenantSession(key, InMemorySession)
                    await session.add_items(messages)
                session_options["session"] = session

            async def finish(result: RunResult) -> None:
                if result.state is None:
                    raise RuntimeError("Managed conversation requires run state")
                await await_session_mutation(
                    asyncio.to_thread(
                        workspace.commit,
                        principal,
                        key,
                        version,
                        run_id,
                        result.state.history,
                    )
                )

            # A managed conversation commits at a completed run boundary.
            yield session_options, finish

    def bind_continuation(self, runtime: AgentRuntime, options: dict[str, Any]) -> None:
        name = options.pop("continuation_agent", None)
        if name is None:
            return
        agent = runtime.agent if runtime.agent.name == name else self.checkpoint_agents.get(name)
        if agent is None or agent.name != name:
            raise WorkspaceError("continuation_agent_unavailable", 409)
        options["initial_agent"] = agent

    async def execute_chat(
        self,
        body: ChatRequest,
        events: str | None,
        principal: TenantPrincipal | None,
        run_id: str,
    ) -> ChatResult | JSONResponse:
        try:
            planning = body.mode == "plan_only"
            self._validate_model(body.model)
            with fail_after(self.limits.run_timeout):
                async with (
                    self.conversation(
                        principal,
                        body.session_id,
                        run_id,
                        planning=planning,
                        continuing=body.mode == "continue",
                    ) as (
                        session_options,
                        finish,
                    ),
                    self.open_runtime(principal, body.model) as runtime,
                ):
                    self.bind_continuation(runtime, session_options)
                    metrics, options = self.run_options(events == "activity", planning=planning)
                    if self.checkpoint_store is not None and body.model is not None:
                        options["checkpoint_model_selection"] = body.model
                    with self.controls.attach(principal, run_id) as control_options:
                        result = await runtime.run(
                            body.run_input(),
                            run_id=run_id,
                            **(options | session_options | control_options),
                        )
                    if self.checkpoint_store is not None and _paused(result):
                        return _approval_response(run_id, "approval_required", 409)
                    payload = _result(result, run_id, metrics)
                    if finish is not None and not planning:
                        await finish(result)
                    if not planning:
                        await self.publish(result, payload, principal)
                    return payload
        except Exception as exc:
            status, error = _error(exc, run_id)
            return JSONResponse(error.model_dump(), status_code=status)

    def stream_run(
        self,
        input: str | ApprovalDecision | None,
        run_id: str,
        principal: TenantPrincipal | None,
        *,
        activity: bool,
        session_id: str | None = None,
        planning: bool = False,
        continuing: bool = False,
        job: Job | None = None,
        model: str | None = None,
    ) -> StreamingResponse:
        async def events() -> AsyncGenerator[str, None]:
            deadline = current_time() + self.limits.run_timeout
            try:
                async with AsyncExitStack() as stack:
                    with fail_after(deadline - current_time()):
                        resume_options = await stack.enter_async_context(
                            self.resume_job(job, principal)
                        )
                        session_options, finish = await stack.enter_async_context(
                            self.conversation(
                                principal,
                                session_id,
                                run_id,
                                planning=planning,
                                continuing=continuing,
                                resuming=isinstance(input, ApprovalDecision),
                            )
                        )
                        runtime = await stack.enter_async_context(
                            self.open_runtime(principal, model)
                        )
                    self.bind_continuation(runtime, session_options)
                    metrics, options = self.run_options(activity, planning=planning)
                    if self.checkpoint_store is not None and model is not None:
                        options["checkpoint_model_selection"] = model
                    with (
                        nullcontext(resume_options)
                        if job is not None
                        else self.controls.attach(principal, run_id)
                    ) as control_options:
                        run = runtime.run_streamed(
                            input, run_id=run_id, **(options | session_options | control_options)
                        )
                        try:
                            if activity and not isinstance(input, ApprovalDecision):
                                yield _frame("run_started", RunEvent(run_id=run_id))
                            stream = run.stream_events()
                            while True:
                                try:
                                    with fail_after(deadline - current_time()):
                                        event = await anext(stream)
                                except StopAsyncIteration:
                                    break
                                if projected := project_event(event, run_id, activity=activity):
                                    yield _frame(*projected)
                        finally:
                            with CancelScope(shield=True):
                                await run.aclose()
                    if run.final is None:
                        raise RuntimeError("Stream completed without a result")
                    if self.checkpoint_store is not None and _paused(run.final):
                        terminal = _frame(
                            "approval_requested" if activity else "approval_required",
                            ChatError(run_id=run_id, code="approval_required"),
                        )
                    else:
                        payload = _result(run.final, run_id, metrics)
                        if finish is not None and not planning:
                            await finish(run.final)
                        if not planning:
                            await self.publish(run.final, payload, principal)
                        terminal = _frame("completed", payload)
                        if job is not None:
                            job.update("completed", payload)
                yield terminal
            except Exception as exc:
                _, error = _error(exc, run_id)
                yield _frame("error", error)

        response = _SSE(events())
        response.headers["X-Run-ID"] = run_id
        return response

    async def stream_chat(self, body: ChatRequest, principal, activity: bool) -> StreamingResponse:
        run_id = uuid4().hex
        self._validate_model(body.model)
        return self.stream_run(
            body.run_input(),
            run_id,
            principal,
            activity=activity,
            session_id=body.session_id,
            planning=body.mode == "plan_only",
            continuing=body.mode == "continue",
            model=body.model,
        )

    async def review(
        self,
        run_id: str,
        principal: TenantPrincipal | None,
        body: ApprovalSubmission | None,
        *,
        stream: bool = False,
        activity: bool = False,
    ) -> JSONResponse | StreamingResponse:
        assert principal is not None and self.checkpoint_store is not None
        try:
            with fail_after(self.limits.run_timeout), tenant_scope(principal):
                if self.workspace_store is not None:
                    await asyncio.to_thread(self.workspace_store.run_session, principal, run_id)
                checkpoint = await self.checkpoint_store.get(run_id, root_agent=self.tenant_agent)
                if checkpoint is None:
                    return _approval_response(run_id, "run_not_found", 404)
                pending = checkpoint.pending_approval
                if pending is None:
                    return _approval_response(run_id, "approval_not_pending", 409)
                if body is None:
                    return JSONResponse(
                        ApprovalView(
                            run_id=run_id,
                            request_id=pending.id,
                            tool_name=pending.tool_name,
                            arguments=pending.arguments,
                            reason=pending.reason,
                        ).model_dump(mode="json"),
                        headers={"Cache-Control": "no-store"},
                    )
                if body.request_id != pending.id:
                    return _approval_response(run_id, "approval_mismatch", 409)
                decision = ApprovalDecision(body.request_id, body.approved, reason=body.reason)
                job = self.jobs.approval_job(principal, run_id)
                model = checkpoint.model_selection
                if stream:
                    return self.stream_run(
                        decision, run_id, principal, activity=True, job=job, model=model
                    )
                async with (
                    self.resume_job(job, principal) as resume_options,
                    self.conversation(principal, None, run_id, resuming=True) as (
                        session_opts,
                        finish,
                    ),
                    self.open_runtime(principal, model) as runtime,
                ):
                    metrics, options = self.run_options(activity)
                    if model is not None:
                        options["checkpoint_model_selection"] = model
                    with (
                        nullcontext(resume_options)
                        if job is not None
                        else self.controls.attach(principal, run_id)
                    ) as control_options:
                        result = await runtime.run(
                            decision, run_id=run_id, **(options | session_opts | control_options)
                        )
                    if _paused(result):
                        return _approval_response(run_id, "approval_required", 409)
                    if finish is not None:
                        await finish(result)
                    response = _result(result, run_id, metrics)
                    await self.publish(result, response, principal)
                    payload = response.model_dump(mode="json", exclude_unset=True)
                    if job is not None:
                        job.update("completed", response)
                return JSONResponse(payload, headers={"Cache-Control": "no-store"})
        except Exception as exc:
            status, error = _error(exc, run_id)
            return _approval_response(run_id, error.code, status)
