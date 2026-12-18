import asyncio
import os
from uuid import uuid4

import pytest

pytest.importorskip("temporalio")

from temporalio.client import Client, WorkflowFailureError, WorkflowUpdateFailedError
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode
from temporalio.testing import ActivityEnvironment, WorkflowEnvironment

from agentic import (
    Agent,
    AgentRuntime,
    ApprovalDecision,
    ModelResponse,
    ScriptedModel,
    ToolCall,
    function_tool,
)
from agentic.temporal import (
    TemporalAgentWorkflow,
    TemporalRunActivities,
    TemporalRunInput,
    TenantTemporalRuns,
    create_worker,
    start_run,
)
from agentic.temporal.workflow import SegmentInput
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, current_principal, tenant_scope


@pytest.fixture
async def temporal_client():
    address = os.getenv("AGENTIC_TEST_TEMPORAL_ADDRESS")
    if address:
        yield await Client.connect(address)
    elif server := os.getenv("AGENTIC_TEST_TEMPORAL_SERVER"):
        async with await WorkflowEnvironment.start_time_skipping(
            test_server_existing_path=server
        ) as env:
            yield env.client
    else:
        pytest.skip("Set AGENTIC_TEST_TEMPORAL_ADDRESS or AGENTIC_TEST_TEMPORAL_SERVER")


async def pending(handle, approval_id):
    async def poll():
        while True:
            approval = await handle.query(TemporalAgentWorkflow.pending_approval)
            if approval is not None and approval.id == approval_id:
                return approval
            await asyncio.sleep(0.05)

    return await asyncio.wait_for(poll(), 20)


@pytest.mark.parametrize("revoke", [None, "owner", "reviewer"])
async def test_tenant_temporal_review_is_isolated_and_revalidates_worker_permissions(
    temporal_client, revoke
):
    owner = TenantPrincipal("first", "owner", {"a": {"record"}})
    reviewer = TenantPrincipal("first", "reviewer", review_approvals=True)
    outsider = TenantPrincipal("second", "reviewer", review_approvals=True)
    principals = {(p.tenant_id, p.subject): p for p in (owner, reviewer, outsider)}
    queue = uuid4().hex
    effects = []
    calls = []

    @function_tool(needs_approval=True)
    def record():
        effects.append(current_principal().subject)

    def factory(name):
        calls.append(name)
        response = (
            ModelResponse(tool_calls=[ToolCall("record", {}, "approval")])
            if len(calls) == 1
            else ModelResponse(text="done")
        )
        return AgentRuntime(Agent(name, model=ScriptedModel([response]), tools=[record]))

    activities = TemporalRunActivities(
        factory,
        revision="v1",
        resolve_principal=lambda tenant, subject: principals.get((tenant, subject)),
    )
    runs = TenantTemporalRuns(temporal_client, task_queue=queue, revision="v1")
    decision = ApprovalDecision("approval", True, reviewer="forged")

    async def wait_for_approval():
        while (approval := await runs.pending_approval("run-1")) is None:
            await asyncio.sleep(0.05)
        return approval

    with pytest.raises(TenantAccessDenied):
        await runs.result("run-1")
    async with create_worker(temporal_client, task_queue=queue, activities=activities):
        with tenant_scope(owner):
            await runs.start(TemporalRunInput("a", "v1", "task"), run_id="run-1")
            with pytest.raises(TenantAccessDenied):
                await runs.decide("run-1", decision)
        with tenant_scope(outsider):
            for action in (runs.pending_approval("run-1"), runs.decide("run-1", decision)):
                with pytest.raises((RPCError, WorkflowUpdateFailedError)) as raised:
                    await action
                if isinstance(raised.value, RPCError):
                    assert raised.value.status == RPCStatusCode.NOT_FOUND
        with tenant_scope(reviewer):
            assert (await asyncio.wait_for(wait_for_approval(), 20)).id == "approval"
            if revoke == "owner":
                principals[("first", "owner")] = TenantPrincipal("first", "owner", {"a": ()})
            elif revoke == "reviewer":
                principals[("first", "reviewer")] = TenantPrincipal("first", "reviewer")
            await runs.decide("run-1", decision)
        with tenant_scope(owner):
            if revoke:
                with pytest.raises(WorkflowFailureError):
                    await asyncio.wait_for(runs.result("run-1"), 20)
                assert not effects
            else:
                assert (await asyncio.wait_for(runs.result("run-1"), 20)).output == "done"
                assert effects == ["owner"]


@pytest.mark.parametrize("approve_second", [True, False])
async def test_approval_survives_worker_restart_and_deduplicates_decisions(
    temporal_client, approve_second
):
    effects = []
    created = []

    @function_tool(needs_approval=True)
    def record(value: str) -> str:
        effects.append(value)
        return value

    def factory(name):
        created.append(name)
        if len(created) == 1:
            responses = [
                ModelResponse(
                    tool_calls=[
                        ToolCall("record", {"value": "approved"}, "first"),
                        ToolCall("record", {"value": "second"}, "second"),
                    ]
                )
            ]
        else:
            responses = [ModelResponse(text="finished")]
        return AgentRuntime(Agent(name, model=ScriptedModel(responses), tools=[record]))

    task_queue = f"agentic-test-{uuid4().hex}"

    def worker():
        activities = TemporalRunActivities(factory, revision="v1")
        return create_worker(
            temporal_client,
            task_queue=task_queue,
            activities=activities,
            max_cached_workflows=0,
        )

    request = TemporalRunInput("a", "v1", "task")
    async with worker():
        handle = await start_run(temporal_client, request, run_id=task_queue, task_queue=task_queue)
        assert (await pending(handle, "first")).arguments == {"value": "approved"}
        assert not effects

    async with worker():
        await pending(handle, "first")
        with pytest.raises(WorkflowUpdateFailedError):
            await handle.execute_update(
                TemporalAgentWorkflow.decide, ApprovalDecision("wrong", True)
            )
        await handle.execute_update(
            TemporalAgentWorkflow.decide, ApprovalDecision("first", True), id="approve-first"
        )
        await pending(handle, "second")
        await handle.execute_update(
            TemporalAgentWorkflow.decide, ApprovalDecision("first", True), id="approve-first"
        )
        with pytest.raises(WorkflowUpdateFailedError):
            await handle.execute_update(
                TemporalAgentWorkflow.decide, ApprovalDecision("first", True)
            )
        await handle.execute_update(
            TemporalAgentWorkflow.decide, ApprovalDecision("second", approve_second)
        )
        if approve_second:
            result = await asyncio.wait_for(handle.result(), 20)
            assert result.status == "completed" and result.output == "finished"
            assert result.usage["turns"] == 2
            assert effects == ["approved", "second"]
        else:
            with pytest.raises(WorkflowFailureError) as raised:
                await asyncio.wait_for(handle.result(), 20)
            assert "PermissionError" in str(raised.value.cause.cause)
            assert effects == ["approved"]
        assert len(created) == 3
        with pytest.raises(WorkflowAlreadyStartedError):
            await start_run(temporal_client, request, run_id=task_queue, task_queue=task_queue)


async def test_approval_timeout_does_not_resume_the_activity(temporal_client):
    effects = []

    @function_tool(needs_approval=True)
    def record() -> None:
        effects.append("executed")

    activities = TemporalRunActivities(
        lambda name: AgentRuntime(
            Agent(
                name,
                tools=[record],
                model=ScriptedModel(
                    [
                        ModelResponse(tool_calls=[ToolCall("record", {}, "approval")]),
                    ]
                ),
            )
        ),
        revision="v1",
    )
    queue = f"agentic-timeout-{uuid4().hex}"
    async with create_worker(
        temporal_client,
        task_queue=queue,
        activities=activities,
    ):
        handle = await start_run(
            temporal_client,
            TemporalRunInput("a", "v1", "work", approval_timeout_seconds=2),
            run_id=queue,
            task_queue=queue,
        )
        result = await asyncio.wait_for(handle.result(), 20)
        assert result.status == "approval_timed_out" and result.usage["turns"] == 1
        assert not effects


async def test_activity_timeout_is_not_replayed(temporal_client):
    starts = []

    class WaitingModel:
        async def generate(self, *args, **kwargs):
            starts.append(1)
            await asyncio.sleep(3)
            return ModelResponse(text="too late")

    activities = TemporalRunActivities(
        lambda name: AgentRuntime(Agent(name, model=WaitingModel())), revision="v1"
    )
    queue = f"agentic-no-retry-{uuid4().hex}"
    async with create_worker(
        temporal_client,
        task_queue=queue,
        activities=activities,
    ):
        handle = await start_run(
            temporal_client,
            TemporalRunInput("a", "v1", "work", activity_timeout_seconds=1),
            run_id=queue,
            task_queue=queue,
        )
        with pytest.raises(WorkflowFailureError):
            await asyncio.wait_for(handle.result(), 20)
    assert starts == [1]


async def test_activity_rejects_revision_before_creating_runtime():
    from temporalio.exceptions import ApplicationError

    def factory(name):
        raise AssertionError("wrong-revision request reached the factory")

    activities = TemporalRunActivities(factory, revision="v2")
    with pytest.raises(ApplicationError, match="revision does not match"):
        await ActivityEnvironment().run(activities.run_segment, SegmentInput("a", "v1", "task"))


async def test_worker_sandbox_can_load_workflow():
    from temporalio.workflow import _Definition

    from agentic.temporal import _workflow_runner

    _workflow_runner().prepare_workflow(_Definition.must_from_class(TemporalAgentWorkflow))
