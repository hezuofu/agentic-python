import asyncio

import pytest

from agentic import Agent, AgentRuntime, Runner, ToolLoopError
from agentic.hitl import ApprovalDecision
from agentic.protocol import ModelResponse, ScriptedModel, ToolCall
from agentic.tools import function_tool


def batch(*values, name="work", turn=0):
    return ModelResponse(
        tool_calls=[
            ToolCall(name, {"value": value}, f"{turn}-{i}") for i, value in enumerate(values)
        ]
    )


async def test_streamed_runtime_overlaps_tools_and_commits_in_model_order():
    second_finished = asyncio.Event()
    finished = []

    @function_tool
    async def work(value: int) -> str:
        if value == 1:
            await asyncio.wait_for(second_finished.wait(), 2)
        if value == 3:
            assert finished == [2, 1]
        finished.append(value)
        if value == 2:
            second_finished.set()
        return str(value)

    model = ScriptedModel([batch(1, 2, 3), ModelResponse(text="done")])
    runtime = AgentRuntime(Agent("worker", model=model, tools=[work]))
    async with runtime.run_streamed("go", max_parallel_tools=2) as run:
        events = [event async for event in run.stream_events()]
        assert events and run.final.usage["tool_calls"] == 3
        assert [m.content for m in run.final.state.history if m.role == "tool"] == ["1", "2", "3"]
    assert finished == [2, 1, 3]


async def test_parallel_preflight_denies_batch_before_any_invocation():
    invoked = []

    @function_tool
    async def work(value: int) -> str:
        invoked.append(value)
        return str(value)

    @function_tool(permissions={"restricted"})
    async def restricted(value: int) -> str:
        invoked.append(value)
        return str(value)

    response = batch(1)
    response.tool_calls.extend(batch(2, name="restricted", turn=1).tool_calls)
    agent = Agent("worker", model=ScriptedModel([response]), tools=[work, restricted])
    with pytest.raises(PermissionError, match="Missing permission"):
        await Runner.run(agent, "go", max_parallel_tools=2)
    assert invoked == []


async def test_parallel_failure_cancels_running_sibling_before_return():
    running, cancelled = asyncio.Event(), asyncio.Event()

    @function_tool
    async def work(value: int) -> str:
        if value == 1:
            await asyncio.wait_for(running.wait(), 2)
            raise RuntimeError("tool failed")
        running.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        return "unused"

    agent = Agent("worker", model=ScriptedModel([batch(1, 2)]), tools=[work])
    with pytest.raises(RuntimeError, match="tool failed"):
        await Runner.run(agent, "go", max_parallel_tools=2)
    assert cancelled.is_set()


async def test_parallel_option_preserves_approval_order_and_resume():
    invoked = []

    @function_tool(needs_approval=lambda context, agent, call: call.arguments["value"] == 2)
    async def work(value: int) -> str:
        invoked.append(value)
        return str(value)

    model = ScriptedModel([batch(1, 2, 3), ModelResponse(text="done")])
    agent = Agent("worker", model=model, tools=[work])
    paused = await Runner.run(agent, "go", max_parallel_tools=3)
    assert paused.state.paused and invoked == [1]
    result = await Runner.run(
        agent, ApprovalDecision("0-1", True), state=paused.state, max_parallel_tools=3
    )
    assert result.final_output == "done" and invoked == [1, 2, 3]


@pytest.mark.parametrize("limit", [2, None])
async def test_repeated_batch_ignores_new_ids_and_different_order(limit):
    invoked = []

    @function_tool
    async def work(value: int) -> str:
        invoked.append(value)
        return str(value)

    model = ScriptedModel(
        [batch(1, 2), batch(2, 1, turn=1), batch(1, 2, turn=2), ModelResponse(text="done")]
    )
    agent = Agent("worker", model=model, tools=[work])
    if limit is None:
        result = await Runner.run(agent, "go", max_identical_tool_batches=None)
        assert result.final_output == "done" and invoked == [1, 2, 2, 1, 1, 2]
    else:
        with pytest.raises(ToolLoopError, match="2 consecutive turns"):
            await Runner.run(agent, "go", max_identical_tool_batches=limit)
        assert invoked == [1, 2, 2, 1]


@pytest.mark.parametrize("streamed", [False, True])
async def test_runtime_preserves_explicit_disabled_loop_limit(streamed):
    invoked = []

    @function_tool
    async def work(value: int) -> str:
        invoked.append(value)
        return str(value)

    model = ScriptedModel([batch(1, turn=i) for i in range(4)] + [ModelResponse(text="done")])
    runtime = AgentRuntime(Agent("worker", model=model, tools=[work]))
    if streamed:
        async with runtime.run_streamed("go", max_identical_tool_batches=None) as run:
            async for _ in run.stream_events():
                pass
            result = run.final
    else:
        result = await runtime.run("go", max_identical_tool_batches=None)
    assert result.final_output == "done"
    assert invoked == [1, 1, 1, 1]
