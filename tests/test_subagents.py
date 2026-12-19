import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from agentic import (
    Agent,
    AgentRuntime,
    ApprovalDecision,
    BudgetExceeded,
    InMemorySession,
    JsonOutput,
    Runner,
    SQLiteRunCheckpointStore,
    SubagentApprovalRequired,
    SubagentDepthError,
    TokenBudget,
    ToolContext,
    ToolExecution,
    current_tool_context,
    function_tool,
)
from agentic.models import CallableModel
from agentic.protocol import Message, ModelResponse, ScriptedModel, ToolCall


def delegate(task="child task", call_id="delegate-1"):
    return ModelResponse(tool_calls=[ToolCall("delegate", {"task": task}, call_id)])


async def test_child_only_receives_explicit_task_and_parent_only_receives_structured_final():
    class Answer(BaseModel):
        value: int

    seen = {}

    @function_tool
    async def prime(ctx: ToolContext) -> str:
        ctx.run.shared["parent_data"] = "private-shared"
        seen["parent_id"] = ctx.run.run_id
        return "private-parent-tool-result"

    @function_tool
    async def inspect_child(ctx: ToolContext) -> str:
        assert ctx.context is None and ctx.run.shared == {}
        assert ctx.run.run_id != seen["parent_id"]
        ctx.run.shared["child_data"] = "private-child-shared"
        ctx.run.agent.metadata["nest"]["key"] = "changed-only-here"
        return "private-child-intermediate"

    def child_model(messages, tools, *, system):
        assert current_tool_context() is None
        assert [t["name"] for t in tools] == ["inspect_child"]
        assert [m.content for m in messages if m.role == "user"] == ["child task"]
        if len(messages) == 1:
            return ModelResponse(tool_calls=[ToolCall("inspect_child", {}, "check")])
        return ModelResponse(text='{"value":7}')

    def parent_model(messages, tools, *, system):
        assert [t["name"] for t in tools] == ["prime", "delegate"]
        assert set(tools[1]["parameters"]["properties"]) == {"task"}
        if messages[-1].role == "user":
            return ModelResponse(tool_calls=[ToolCall("prime", {}, "prime")])
        if messages[-1].name == "prime":
            return delegate()
        assert messages[-1].content == {"value": 7}
        return ModelResponse(text="parent answer")

    child = Agent(
        "child",
        tools=[inspect_child],
        model=CallableModel(child_model),
        output_codec=JsonOutput(Answer),
        metadata={"nest": {"key": "original"}},
    )
    parent = Agent(
        "parent", tools=[prime, child.as_tool("delegate")], model=CallableModel(parent_model)
    )
    session = InMemorySession()
    await session.add_items([Message("user", "private-session-message")])
    result = await Runner.run(
        parent, "private-parent-prompt", context={"token": "private"}, session=session
    )
    assert result.final_output == "parent answer" and result.last_agent is parent
    assert result.state.shared == {"parent_data": "private-shared"}
    assert child.metadata == {"nest": {"key": "original"}}
    assert not any("private-child" in str(m.content) for m in await session.get_items())


async def test_parallel_child_calls_have_fresh_context_and_shared_memory():
    second_entered = asyncio.Event()
    contexts = []
    run_ids = []

    async def fresh_context():
        assert current_tool_context() is None
        value = {}
        contexts.append(value)
        return value

    @function_tool
    async def take(ctx: ToolContext, task: str) -> str:
        assert ctx.run.shared == {} and ctx.context == {}
        ctx.context["task"] = ctx.run.shared["task"] = task
        run_ids.append(ctx.run.run_id)
        if task == "one":
            await asyncio.wait_for(second_entered.wait(), 2)
        else:
            second_entered.set()
        assert ctx.context == ctx.run.shared == {"task": task}
        return task

    def worker(messages, tools, *, system):
        if messages[-1].role == "user":
            return ModelResponse(tool_calls=[ToolCall("take", {"task": messages[-1].content}, "t")])
        return ModelResponse(text=messages[-1].content)

    child = Agent("child", tools=[take], model=CallableModel(worker))
    calls = delegate("one")
    calls.tool_calls.extend(delegate("two", "delegate-2").tool_calls)
    parent = Agent(
        "parent",
        tools=[child.as_tool("delegate", context_factory=fresh_context)],
        model=ScriptedModel([calls, ModelResponse(text="done")]),
    )
    async with AgentRuntime(parent) as runtime:
        async with runtime.run_streamed("run both", max_parallel_tools=2) as stream:
            events = [event async for event in stream.stream_events()]
            result = stream.final
    assert len(set(run_ids)) == 2 and len(contexts) == 2 and contexts[0] is not contexts[1]
    assert [m.content for m in result.state.history if m.role == "tool"] == ["one", "two"]
    assert result.state.shared == {}
    assert all(getattr(event, "run_id", "run") == "run" for event in events)


async def test_usage_is_aggregated_through_nested_delegation():
    usage = {
        "input_tokens": 3,
        "output_tokens": 2,
        "cached_input_tokens": 2,
        "reasoning_output_tokens": 1,
    }
    leaf = Agent("leaf", model=ScriptedModel([ModelResponse(text="leaf", usage=usage)]))
    middle = Agent(
        "middle",
        tools=[leaf.as_tool("delegate")],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=delegate().tool_calls, usage=usage),
                ModelResponse(text="middle", usage=usage),
            ]
        ),
    )
    parent = Agent(
        "parent",
        tools=[middle.as_tool("delegate")],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=delegate().tool_calls, usage=usage),
                ModelResponse(text="parent", usage=usage),
            ]
        ),
    )
    result = await Runner.run(parent, "start")
    assert result.usage["input_tokens"] == 15 and result.usage["output_tokens"] == 10
    assert result.usage["cached_input_tokens"] == 10
    assert result.usage["reasoning_output_tokens"] == 5
    assert result.usage["tool_calls"] == 1


@pytest.mark.parametrize("parent_budget", [True, False])
async def test_child_usage_enforces_parent_or_child_budget_before_tool_dispatch(parent_budget):
    @function_tool
    def side_effect() -> str:
        pytest.fail("budget was not checked before child execution")

    def error_handler(scope, error):
        pytest.fail("budget exceedance must be terminal")

    usage = {"input_tokens": 2, "output_tokens": 1}
    child = Agent(
        "child",
        tools=[side_effect],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("side_effect", {}, "side")], usage=usage),
            ]
        ),
    )
    budget = TokenBudget(max_total=2)
    parent = Agent(
        "parent",
        tools=[child.as_tool("delegate", token_budget=None if parent_budget else budget)],
        model=ScriptedModel([delegate()]),
    )
    with pytest.raises(BudgetExceeded):
        await Runner.run(
            parent,
            "start",
            token_budget=budget if parent_budget else None,
            tool_error_handler=error_handler,
        )


async def test_parent_approval_resumes_from_checkpoint_before_child_runs(tmp_path):
    invoked = []

    def model(messages, tools, *, system):
        invoked.append(messages[-1].content)
        return ModelResponse(text="approved result")

    def make_parent(responses):
        child = Agent("child", model=CallableModel(model))
        tool = child.as_tool("delegate", needs_approval=True)
        return Agent("parent", tools=[tool], model=ScriptedModel(responses))

    path = tmp_path / "run.db"
    store = SQLiteRunCheckpointStore(path, revision="v1")
    paused = await Runner.run(
        make_parent([delegate()]), "start", checkpoint_store=store, run_id="parent"
    )
    assert paused.state.paused and invoked == []
    result = await Runner.run(
        make_parent([ModelResponse(text="finished")]),
        ApprovalDecision("delegate-1", True),
        checkpoint_store=SQLiteRunCheckpointStore(path, revision="v1"),
        run_id="parent",
    )
    assert result.final_output == "finished" and invoked == ["child task"]


async def test_child_approval_does_not_execute_or_leak_as_parent_success():
    @function_tool(needs_approval=True)
    def review() -> str:
        pytest.fail("unapproved child tool ran")

    child = Agent(
        "child",
        tools=[review],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("review", {}, "secret-approval")]),
            ]
        ),
    )
    parent = Agent("parent", tools=[child.as_tool("delegate")], model=ScriptedModel([delegate()]))
    with pytest.raises(SubagentApprovalRequired) as exc:
        await Runner.run(parent, "start")
    assert "secret-approval" not in str(exc.value)


async def test_parent_permissions_are_not_inherited_by_child():
    @function_tool(permissions={"parent-only"})
    def restricted() -> str:
        pytest.fail("child gained a parent permission")

    child = Agent(
        "child",
        tools=[restricted],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("restricted", {}, "internal")]),
            ]
        ),
    )
    parent = Agent(
        "parent",
        tools=[child.as_tool("delegate", permissions={"parent-only"})],
        model=ScriptedModel([delegate()]),
    )
    with pytest.raises(PermissionError, match="Missing permission.*restricted"):
        await Runner.run(parent, "start", context=SimpleNamespace(permissions={"parent-only"}))


async def test_recursive_child_cannot_raise_inherited_depth_limit():
    def model(messages, tools, *, system):
        return delegate()

    child = Agent("child", model=CallableModel(model))
    child.add_tool(child.as_tool("delegate", max_depth=99))
    with pytest.raises(SubagentDepthError):
        await child.as_tool("start", max_depth=2).invoke({"task": "recurse"})
    assert current_tool_context() is None


async def test_child_failure_does_not_retry_completed_side_effects():
    performed = []

    @function_tool
    def side_effect() -> str:
        performed.append("once")
        return "ok"

    def model(messages, tools, *, system):
        if messages[-1].role == "user":
            return ModelResponse(tool_calls=[ToolCall("side_effect", {}, "side")])
        raise ValueError("model failed after effect")

    child = Agent("child", model=CallableModel(model), tools=[side_effect])
    parent = Agent("parent", tools=[child.as_tool("delegate")], model=ScriptedModel([delegate()]))
    with pytest.raises(ValueError, match="model failed"):
        await Runner.run(parent, "start")
    assert performed == ["once"]


async def test_delegation_timeout_cancels_child_before_return():
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def model(messages, tools, *, system):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    child = Agent("child", model=CallableModel(model))
    parent = Agent("parent", tools=[child.as_tool("delegate")], model=ScriptedModel([delegate()]))
    with pytest.raises(asyncio.TimeoutError):
        await Runner.run(parent, "start", tool_execution=lambda *args: ToolExecution(timeout=0.1))
    assert started.is_set() and stopped.is_set() and current_tool_context() is None
