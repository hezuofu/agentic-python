import asyncio
import json

import pytest

from agentic import (
    Agent,
    AgentTask,
    AgentTaskOutcome,
    ModelResponse,
    ParallelAgents,
    ScriptedModel,
    SubagentApprovalRequired,
    ToolCall,
    function_tool,
)
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope


async def test_parallel_agents_bounds_workers_and_returns_submission_order():
    second_finished = asyncio.Event()
    active = peak = 0
    finished = []

    class Model:
        async def generate(self, messages, tools, *, system):
            nonlocal active, peak
            (message,) = messages
            text = message.content
            active += 1
            peak = max(peak, active)
            try:
                if text == "first":
                    await second_finished.wait()
                finished.append(text)
                if text == "second":
                    second_finished.set()
                return ModelResponse(text=text.upper())
            finally:
                active -= 1

    agent = Agent("worker", model=Model())
    tasks = [AgentTask(key, agent, key) for key in ("first", "second", "third")]
    result = await asyncio.wait_for(ParallelAgents(2).run(tasks), 3)
    assert list(result.items()) == [("first", "FIRST"), ("second", "SECOND"), ("third", "THIRD")]
    assert peak == 2 and finished.index("second") < finished.index("first")
    assert await ParallelAgents().run([]) == {}


@pytest.mark.parametrize("mode", ["failure", "cancel", "cancel_outcomes"])
async def test_parallel_agents_drains_siblings(mode):
    started = asyncio.Event()
    cleaned = asyncio.Event()

    class Slow:
        async def generate(self, *args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                cleaned.set()

    class Failing:
        async def generate(self, *args, **kwargs):
            await started.wait()
            raise RuntimeError("branch failed")

    tasks = [AgentTask("slow", Agent("slow", model=Slow()), "wait")]
    if mode == "failure":
        tasks.append(AgentTask("fail", Agent("fail", model=Failing()), "fail"))
    runner = ParallelAgents()
    run_batch = runner.run_with_outcomes if mode == "cancel_outcomes" else runner.run
    batch = asyncio.create_task(run_batch(tasks))
    if mode != "failure":
        await asyncio.wait_for(started.wait(), 3)
        batch.cancel()
        with pytest.raises(asyncio.CancelledError):
            await batch
    else:
        with pytest.raises(RuntimeError, match="branch failed"):
            await asyncio.wait_for(batch, 3)
    assert cleaned.is_set()


async def test_parallel_agents_preflights_keys_and_tenant_grants():
    allowed = AgentTask("allowed", Agent("allowed", model=ScriptedModel([])), "task")
    forbidden = AgentTask("forbidden", Agent("forbidden", model=ScriptedModel([])), "task")
    with pytest.raises(ValueError, match="Duplicate task key"):
        await ParallelAgents().run([allowed, allowed])
    with tenant_scope(TenantPrincipal("tenant", "user", {"allowed": frozenset()})):
        with pytest.raises(TenantAccessDenied):
            await ParallelAgents().run([allowed, forbidden])


async def test_parallel_agents_propagates_branch_approval_without_execution():
    @function_tool(needs_approval=True)
    def write() -> str:
        pytest.fail("Tool requires approval")

    response = ModelResponse(tool_calls=[ToolCall("write", {}, "write")])
    agent = Agent("worker", model=ScriptedModel([response]), tools=[write])
    with pytest.raises(SubagentApprovalRequired):
        await ParallelAgents().run([AgentTask("write", agent, "write")])

    agent.model = ScriptedModel([response])
    results = await ParallelAgents().run_with_outcomes([AgentTask("write", agent, "write")])
    assert results == {"write": AgentTaskOutcome("failed", error_type="SubagentApprovalRequired")}


async def test_graph_outcomes_continue_unrelated_work_and_block_descendants():
    failed = asyncio.Event()

    class Model:
        async def generate(self, messages, tools, *, system):
            (message,) = messages
            if message.content == "fail":
                failed.set()
                raise RuntimeError("private failure detail")
            if message.content == "continue":
                await failed.wait()
                return ModelResponse(text="ok")
            assert json.loads(message.content) == {"task": "join", "dependencies": {"ok": "ok"}}
            return ModelResponse(text="joined")

    agent = Agent("worker", model=Model())
    tasks = [
        AgentTask("leaf", agent, "blocked", depends_on=("middle", "bad")),
        AgentTask("bad", agent, "fail"),
        AgentTask("middle", agent, "blocked", depends_on=("bad", "ok")),
        AgentTask("ok", agent, "continue"),
        AgentTask("joined", agent, "join", depends_on=("ok",)),
    ]
    runner = ParallelAgents(2)
    results = await asyncio.wait_for(runner.run_with_outcomes(tasks), 3)
    assert list(results.items()) == [
        ("leaf", AgentTaskOutcome("blocked", blocked_by=("middle", "bad"))),
        ("bad", AgentTaskOutcome("failed", error_type="RuntimeError")),
        ("middle", AgentTaskOutcome("blocked", blocked_by=("bad",))),
        ("ok", AgentTaskOutcome("succeeded", output="ok")),
        ("joined", AgentTaskOutcome("succeeded", output="joined")),
    ]
    assert "private" not in repr(results)
    assert await runner.run_with_outcomes([]) == {}


async def test_dependency_graph_fans_in_without_waiting_for_unrelated_work():
    combined = asyncio.Event()

    class Model:
        async def generate(self, messages, tools, *, system):
            (message,) = messages
            if message.content == "unrelated":
                await combined.wait()
            elif message.content.startswith("{"):
                assert json.loads(message.content) == {
                    "task": "combine",
                    "dependencies": {"left": "LEFT", "right": "RIGHT"},
                }
                combined.set()
                return ModelResponse(text="combined")
            return ModelResponse(text=message.content.upper())

    agent = Agent("worker", model=Model())
    tasks = [
        AgentTask("merge", agent, "combine", depends_on=("left", "right")),
        AgentTask("slow", agent, "unrelated"),
        AgentTask("left", agent, "left"),
        AgentTask("right", agent, "right"),
    ]
    results = await asyncio.wait_for(ParallelAgents(2).run(tasks), 3)
    assert list(results.items()) == [
        ("merge", "combined"),
        ("slow", "UNRELATED"),
        ("left", "LEFT"),
        ("right", "RIGHT"),
    ]


@pytest.mark.parametrize(
    ("dependencies", "error"),
    [
        (("missing",), "Unknown dependency"),
        (("second",), "dependency cycle"),
        (("first",), "dependency cycle"),
    ],
)
async def test_invalid_graph_is_rejected_before_any_dispatch(dependencies, error):
    class Model:
        async def generate(self, *args, **kwargs):
            pytest.fail("Invalid graph must not dispatch any tasks")

    agent = Agent("worker", model=Model())
    with pytest.raises(ValueError, match=error):
        await ParallelAgents().run(
            [
                AgentTask("root", agent, "root"),
                AgentTask("first", agent, "first", depends_on=dependencies),
                AgentTask("second", agent, "second", depends_on=("first",)),
            ]
        )


async def test_orchestration_events_trace_task_lifecycle():
    """An optional observer sees each task's lifecycle without changing results."""
    events: list[dict] = []

    def sink(event: str, payload: dict) -> None:
        events.append(payload)

    class Model:
        async def generate(self, messages, tools, *, system):
            return ModelResponse(text=messages[-1].content.upper())

    agent = Agent("worker", model=Model())
    tasks = [
        AgentTask("root", agent, "root"),
        AgentTask("child", agent, "child", depends_on=("root",)),
        AgentTask("orphan", agent, "orphan", depends_on=("missing",)),
    ]
    # Drop the invalid dependency so the DAG is valid but the branch is blocked.
    tasks = tasks[:2]
    results = await ParallelAgents().run_with_outcomes(tasks, on_event=sink)
    assert all(result.status == "succeeded" for result in results.values())

    types = [event["type"] for event in events]
    assert types[0] == "task_pending"
    assert types[-1] == "run_complete"
    assert types.count("task_started") == 2
    assert types.count("task_succeeded") == 2
    started = [event["key"] for event in events if event["type"] == "task_started"]
    succeeded = [event["key"] for event in events if event["type"] == "task_succeeded"]
    assert set(started) == {"root", "child"}
    assert set(succeeded) == {"root", "child"}
    # child depends on root, so its start must follow root's success.
    assert succeeded.index("root") < started.index("child")
    complete = next(event for event in events if event["type"] == "run_complete")
    assert complete["outcomes"]["child"]["status"] == "succeeded"


async def test_orchestration_events_report_blocked_and_failed_branches():
    events: list[dict] = []

    def sink(event: str, payload: dict) -> None:
        events.append(payload)

    class Model:
        async def generate(self, messages, tools, *, system):
            if messages[-1].content == "bad":
                raise RuntimeError("secret failure detail")
            return ModelResponse(text="ok")

    agent = Agent("worker", model=Model())
    tasks = [
        AgentTask("bad", agent, "bad"),
        AgentTask("blocked", agent, "x", depends_on=("bad",)),
    ]
    results = await ParallelAgents().run_with_outcomes(tasks, on_event=sink)
    assert results["bad"].status == "failed"
    assert results["blocked"].status == "blocked"
    types = [event["type"] for event in events]
    assert "task_failed" in types
    assert "task_blocked" in types
    failed = next(event for event in events if event["type"] == "task_failed")
    assert failed["error_type"] == "RuntimeError"
    assert "secret failure detail" not in repr(events)
    blocked = next(event for event in events if event["type"] == "task_blocked")
    assert blocked["blocked_by"] == ["bad"]
