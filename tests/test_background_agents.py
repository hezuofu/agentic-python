import asyncio

import pytest

from agentic import (
    Agent,
    AgentTask,
    AgentTaskOutcome,
    BackgroundAgentRuns,
    BackgroundCapacityError,
    ModelResponse,
    Runner,
    ScriptedModel,
    ToolCall,
    function_tool,
)
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope


async def test_background_waiter_cancellation_and_capacity():
    started = asyncio.Event()
    release = asyncio.Event()
    waiting = asyncio.Event()

    class Model:
        async def generate(self, messages, tools, *, system):
            started.set()
            await release.wait()
            return ModelResponse(text="reviewed")

    tasks = [AgentTask("review", Agent("reviewer", model=Model()), "review draft")]
    async with BackgroundAgentRuns(max_batches=1) as executor:
        run = executor.start(tasks)
        tasks.clear()
        await asyncio.wait_for(started.wait(), 3)
        with pytest.raises(BackgroundCapacityError):
            executor.start([])

        async def observe():
            waiting.set()
            return await run.wait()

        observer = asyncio.create_task(observe())
        await asyncio.wait_for(waiting.wait(), 3)
        observer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await observer
        assert not run.done
        release.set()
        outcomes = await asyncio.wait_for(run.wait(), 3)
        assert outcomes == {"review": AgentTaskOutcome("succeeded", output="reviewed")}
        assert run.done and not run.cancel()
        outcomes.clear()
        assert "review" in await run.wait()
        assert await executor.start([]).wait() == {}


@pytest.mark.parametrize("cancel_explicitly", [False, True])
async def test_executor_joins_branch_cleanup(cancel_explicitly):
    started = asyncio.Event()
    cleaning = asyncio.Event()
    cleaned = asyncio.Event()

    class Model:
        async def generate(self, messages, tools, *, system):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cleaning.set()
                await asyncio.sleep(0)
                cleaned.set()

    task = AgentTask("work", Agent("worker", model=Model()), "wait")
    async with BackgroundAgentRuns(max_batches=1) as executor:
        run = executor.start([task])
        await asyncio.wait_for(started.wait(), 3)
        if cancel_explicitly:
            assert run.cancel() and not run.cancel()
            await asyncio.wait_for(cleaning.wait(), 3)
    assert cleaned.is_set() and run.done
    with pytest.raises(asyncio.CancelledError):
        await run.wait()
    with pytest.raises(RuntimeError, match="active background executor"):
        executor.start([task])


async def test_background_graph_validation_and_tenant_context():
    task = AgentTask("work", Agent("worker", model=ScriptedModel([])), "review")
    async with BackgroundAgentRuns() as executor:
        invalid = executor.start([task, task])
        with pytest.raises(ValueError, match="Duplicate task key"):
            await invalid.wait()
        with tenant_scope(TenantPrincipal("tenant", "operator", {"other": frozenset()})):
            denied = executor.start([task])
        with pytest.raises(TenantAccessDenied):
            await denied.wait()


async def test_background_submission_rejected_inside_tool():
    async with BackgroundAgentRuns() as executor:

        @function_tool
        def submit() -> str:
            with pytest.raises(RuntimeError, match="outside tool calls"):
                executor.start([])
            return "rejected"

        model = ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("submit", {}, "submit")]),
                ModelResponse(text="done"),
            ]
        )
        result = await Runner.run(Agent("worker", tools=[submit], model=model), "submit")
        assert result.final_output == "done"
        assert any(message.content == "rejected" for message in result.state.history)
