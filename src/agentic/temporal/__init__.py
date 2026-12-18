"""Optional Temporal worker and client integration for approval-gated runs."""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

try:
    from temporalio import activity
except ModuleNotFoundError as exc:
    if exc.name != "temporalio":
        raise
    raise ImportError("Install agentic-framework[temporal] to use Temporal runs") from exc

from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions

from ..checkpoints import _decode, _json_value, _restore_paused_state, _snapshot
from ..governance import ApprovalDecision, ApprovalRequest
from ..runner import RunState
from ..tenancy import (
    TenantAccessDenied,
    TenantPrincipal,
    _check_agent,
    _check_review,
    _resource_key,
    _reviewer,
    current_principal,
    tenant_scope,
)
from .workflow import (
    RUN_SEGMENT,
    SegmentInput,
    SegmentResult,
    TemporalAgentWorkflow,
    TemporalRunInput,
    TemporalRunResult,
)

if TYPE_CHECKING:
    from temporalio.client import Client, WorkflowHandle

    from ..agent import Agent
    from ..runtime import AgentRuntime

__all__ = [
    "TemporalAgentWorkflow",
    "TemporalRunActivities",
    "TemporalRunInput",
    "TemporalRunResult",
    "TenantTemporalRuns",
    "create_worker",
    "start_run",
]


class TemporalRunActivities:
    def __init__(
        self,
        runtime_factory: Callable[[str], AgentRuntime],
        *,
        revision: str,
        checkpoint_agents: Mapping[str, Agent] | None = None,
        resolve_principal: Callable[
            [str, str], TenantPrincipal | None | Awaitable[TenantPrincipal | None]
        ]
        | None = None,
    ):
        if not callable(runtime_factory):
            raise TypeError("runtime_factory must be callable")
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("A non-empty worker revision is required")
        self.runtime_factory = runtime_factory
        self.revision = revision
        self.checkpoint_agents = dict(checkpoint_agents or {})
        self.resolve_principal = resolve_principal

    async def _resolve(self, tenant: str, subject: str) -> TenantPrincipal:
        resolver = self.resolve_principal
        if resolver is None:
            raise TenantAccessDenied("Worker does not accept tenant runs")
        principal = resolver(tenant, subject)
        if inspect.isawaitable(principal):
            principal = await principal
        if not isinstance(principal, TenantPrincipal) or (
            principal.tenant_id,
            principal.subject,
        ) != (tenant, subject):
            raise TenantAccessDenied("Tenant principal is unavailable")
        return principal

    @asynccontextmanager
    async def _scope(self, request: SegmentInput):
        if request.tenant_id is None and request.subject is None and self.resolve_principal is None:
            yield
            return
        if not request.tenant_id or not request.subject:
            raise TenantAccessDenied("Worker requires a tenant identity")
        principal = await self._resolve(request.tenant_id, request.subject)
        reviewer = None
        if request.decision is not None:
            if not request.decision.reviewer:
                raise TenantAccessDenied("Approval reviewer is required")
            reviewer = await self._resolve(request.tenant_id, request.decision.reviewer)
            if not reviewer.review_approvals:
                raise TenantAccessDenied("Approval review denied")
        with tenant_scope(principal):
            _check_agent(request.agent_name)
            token = _reviewer.set(reviewer)
            try:
                yield
            finally:
                _reviewer.reset(token)

    @activity.defn(name=RUN_SEGMENT)
    async def run_segment(self, request: SegmentInput) -> SegmentResult:
        if request.revision != self.revision:
            raise ApplicationError("Runtime revision does not match the worker", non_retryable=True)
        run_id = activity.info().workflow_id
        try:
            async with self._scope(request), self.runtime_factory(request.agent_name) as runtime:
                if runtime.agent.name != request.agent_name:
                    raise ValueError("Wrong root agent")
                if request.checkpoint is None and request.decision is None:
                    result = await runtime.run(request.input, run_id=run_id)
                elif request.checkpoint is not None and request.decision is not None:
                    state = _restore_paused_state(
                        request.checkpoint,
                        runtime.agent,
                        self.checkpoint_agents,
                        request.decision,
                        runtime.components.state_factory or RunState,
                        None,
                    )
                    result = await runtime.run(request.decision, run_id=run_id, state=state)
                else:
                    raise ValueError("Incomplete continuation")

                if result.state is not None and result.state.paused:
                    checkpoint = _snapshot(result.state)
                    approval = ApprovalRequest(**_decode(checkpoint)["request"])
                    return SegmentResult(result.usage, checkpoint=checkpoint, approval=approval)
                output = result.final_output
                if isinstance(output, BaseModel):
                    output = output.model_dump(mode="json")
                output = _json_value(output)
                json.dumps(
                    output, allow_nan=False
                )  # Reject NaN/Infinity before recording a result.
                return SegmentResult(result.usage, output)
        except Exception as exc:
            raise ApplicationError(
                f"Agent segment failed ({type(exc).__name__})", non_retryable=True
            ) from None


def _workflow_runner() -> SandboxedWorkflowRunner:
    # Do not reinitialize the framework's native dependencies in the workflow sandbox.
    return SandboxedWorkflowRunner(
        restrictions=SandboxRestrictions.default.with_passthrough_modules("agentic")
    )


def create_worker(
    client: Client, *, task_queue: str, activities: TemporalRunActivities, **options: Any
) -> Worker:
    """Build a worker with the workflow and matching activity registered together."""
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[TemporalAgentWorkflow],
        activities=[activities.run_segment],
        workflow_runner=_workflow_runner(),
        **options,
    )


async def start_run(
    client: Client, request: TemporalRunInput, *, run_id: str, task_queue: str
) -> WorkflowHandle[TemporalAgentWorkflow, TemporalRunResult]:
    """Start a run without allowing a closed workflow ID to be reused."""
    if (
        current_principal() is not None
        or request.tenant_id is not None
        or request.subject is not None
    ):
        raise TenantAccessDenied("Use TenantTemporalRuns for tenant workflows")
    return await _start_run(
        client, request, run_id=_resource_key("temporal", run_id), task_queue=task_queue
    )


async def _start_run(client, request, *, run_id, task_queue):
    if not isinstance(run_id, str) or not run_id.strip() or run_id == "run":
        raise ValueError("An explicit, unique run_id is required")
    json.dumps(_json_value(request.input), allow_nan=False)
    return await client.start_workflow(
        TemporalAgentWorkflow.run,
        request,
        id=run_id,
        task_queue=task_queue,
        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
    )


class TenantTemporalRuns:
    """Tenant-facing operations backed by a private, trusted Temporal client."""

    def __init__(self, client: Client, *, task_queue: str, revision: str):
        self._client = client
        self._task_queue = task_queue
        self._revision = revision

    @staticmethod
    def _principal() -> TenantPrincipal:
        principal = current_principal()
        if principal is None:
            raise TenantAccessDenied("An authenticated tenant is required")
        return principal

    def _handle(self, run_id: str):
        self._principal()
        return self._client.get_workflow_handle_for(
            TemporalAgentWorkflow.run, _resource_key("temporal", run_id)
        )

    async def start(self, request: TemporalRunInput, *, run_id: str) -> None:
        principal = self._principal()
        _check_agent(request.agent_name)
        if not isinstance(run_id, str) or not run_id.strip() or run_id == "run":
            raise ValueError("An explicit, unique run_id is required")
        if (
            request.revision != self._revision
            or request.tenant_id is not None
            or request.subject is not None
        ):
            raise ValueError("Use the service revision and omit identity fields")
        await _start_run(
            self._client,
            replace(request, tenant_id=principal.tenant_id, subject=principal.subject),
            run_id=_resource_key("temporal", run_id),
            task_queue=self._task_queue,
        )

    async def pending_approval(self, run_id: str) -> ApprovalRequest | None:
        handle = self._handle(run_id)
        _check_review()
        return await handle.query(TemporalAgentWorkflow.pending_approval)

    async def decide(
        self, run_id: str, decision: ApprovalDecision, *, update_id: str | None = None
    ) -> None:
        handle = self._handle(run_id)
        _check_review()
        await handle.execute_update(
            TemporalAgentWorkflow.decide,
            replace(decision, reviewer=self._principal().subject),
            id=update_id,
        )

    async def result(self, run_id: str) -> TemporalRunResult:
        return await self._handle(run_id).result()
