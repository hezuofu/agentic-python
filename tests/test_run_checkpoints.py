import asyncio
import subprocess
import sys
from threading import Event

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    RunCheckpointError,
    SQLiteRunCheckpointStore,
    ToolLoopError,
    handoff,
)
from agentic.hitl import ApprovalDecision
from agentic.protocol import ModelResponse, ScriptedModel, ToolCall
from agentic.runner import Runner
from agentic.tools import function_tool

WORKER = """
import asyncio
import os
import sys
from pathlib import Path

from agentic import Agent, Runner, SQLiteRunCheckpointStore
from agentic.hitl import ApprovalDecision
from agentic.protocol import ModelResponse, ScriptedModel, ToolCall
from agentic.tools import function_tool

mode, db, journal = sys.argv[1:]

async def review(context, agent, call):
    return call.id != 'first'

@function_tool(needs_approval=review)
def record(value: str) -> str:
    with Path(journal).open('a', encoding='utf-8') as file:
        print(value, file=file)
    if mode == 'crash':
        os._exit(23)
    return value

async def main():
    calls = [ToolCall('record', {'value': name}, name) for name in ('first', 'second', 'third')]
    initial = ModelResponse(tool_calls=calls, usage={'input_tokens': 4, 'cached_input_tokens': 2})
    final = ModelResponse(text='done', usage={
        'input_tokens': 5, 'output_tokens': 2,
        'cached_input_tokens': 3, 'reasoning_output_tokens': 1,
    })
    model = ScriptedModel([initial if mode == 'start' else final])
    agent = Agent('worker', tools=[record], model=model)
    store = SQLiteRunCheckpointStore(db, revision='v1')
    if mode == 'start':
        result = await Runner.run(agent, 'start', run_id='job', checkpoint_store=store)
    else:
        checkpoint = await store.get('job')
        assert checkpoint is not None and checkpoint.pending_approval is not None
        decision = ApprovalDecision(checkpoint.pending_approval.id, True)
        result = await Runner.run(agent, decision, run_id='job', checkpoint_store=store)
    if result.state.paused:
        print(result.state.pending_approvals[0]['request'].id)
    else:
        assert result.usage['tool_calls'] == 3
        assert result.usage['input_tokens'] == 9 and result.usage['output_tokens'] == 2
        assert result.usage['cached_input_tokens'] == 5
        assert result.usage['reasoning_output_tokens'] == 1
        assert [m.content for m in result.state.history if m.role == 'tool'] == [
            'first', 'second', 'third'
        ]
        assert isinstance(result.state.history[1].metadata['tool_calls'][0], ToolCall)
        print(result.final_output)

asyncio.run(main())
"""


def worker(tmp_path, mode):
    return subprocess.run(
        [sys.executable, "-c", WORKER, mode, str(tmp_path / "runs.db"), str(tmp_path / "log")],
        capture_output=True,
        text=True,
        timeout=30,
        check=mode != "crash",
    )


def test_checkpoints_resume_in_fresh_processes_without_replaying_tools(tmp_path):
    assert worker(tmp_path, "start").stdout.strip() == "second"
    assert worker(tmp_path, "resume").stdout.strip() == "third"
    assert worker(tmp_path, "resume").stdout.strip() == "done"
    assert (tmp_path / "log").read_text().splitlines() == ["first", "second", "third"]
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    assert asyncio.run(store.get("job")).status == "completed"


async def test_crash_after_side_effect_does_not_replay_tool(tmp_path):
    worker(tmp_path, "start")
    assert worker(tmp_path, "crash").returncode == 23
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    checkpoint = await store.get("job")
    assert checkpoint.status == "running" and checkpoint.pending_approval is None
    with pytest.raises(RunCheckpointError, match="no available"):
        await Runner.run(
            Agent("worker"), ApprovalDecision("second", True), run_id="job", checkpoint_store=store
        )
    assert (tmp_path / "log").read_text().splitlines() == ["first", "second"]


async def test_concurrent_approval_is_consumed_once(tmp_path):
    seen = []

    @function_tool(needs_approval=True)
    async def record() -> str:
        seen.append("executed")
        return "ok"

    def runtime(responses):
        return AgentRuntime(Agent("worker", tools=[record], model=ScriptedModel(responses)))

    def store(revision="v1"):
        return SQLiteRunCheckpointStore(tmp_path / "runs.db", revision=revision)

    options = {"run_id": "job"}
    response = ModelResponse(tool_calls=[ToolCall("record", {}, "approve")])
    await runtime([response]).run("start", checkpoint_store=store(), **options)
    decision = ApprovalDecision("approve", True)
    with pytest.raises(RunCheckpointError, match="revision"):
        await runtime([]).run(decision, checkpoint_store=store("v2"), **options)
    with pytest.raises(ValueError, match="does not match"):
        await runtime([]).run(ApprovalDecision("wrong", True), checkpoint_store=store(), **options)
    results = await asyncio.gather(
        *(
            runtime([ModelResponse(text="done")]).run(decision, checkpoint_store=store(), **options)
            for _ in range(2)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(result, RunCheckpointError) for result in results) == 1
    assert sum(getattr(result, "final_output", None) == "done" for result in results) == 1
    assert seen == ["executed"]
    with pytest.raises(RunCheckpointError, match="already exists"):
        await runtime([]).run("duplicate", checkpoint_store=store(), **options)


async def test_handoff_rebind_and_rejection(tmp_path):
    @function_tool(needs_approval=True)
    def review() -> str:
        raise AssertionError("Rejected tool must not execute")

    target = Agent(
        "target",
        tools=[review],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("review", {}, "review")]),
            ]
        ),
    )
    root = Agent(
        "root",
        handoffs=[handoff(target)],
        model=ScriptedModel(
            [
                ModelResponse(handoff="target"),
            ]
        ),
    )
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    options = {"run_id": "job", "checkpoint_store": store}
    await Runner.run(root, "start", **options)
    decision = ApprovalDecision("review", False)
    with pytest.raises(RunCheckpointError, match="handoff agent"):
        await Runner.run(Agent("root"), decision, **options)
    assert (await store.get("job")).status == "paused"
    with pytest.raises(PermissionError, match="rejected"):
        await Runner.run(
            Agent("root"),
            decision,
            checkpoint_agents={"target": Agent("target", tools=[review])},
            **options,
        )
    assert (await store.get("job")).status == "failed"


async def test_repeated_tool_batch_is_blocked_after_checkpoint_resume(tmp_path):
    invoked = []

    @function_tool(needs_approval=True)
    async def record(value: int) -> str:
        invoked.append(value)
        return str(value)

    def runtime(call_id):
        response = ModelResponse(tool_calls=[ToolCall("record", {"value": 1}, call_id)])
        return AgentRuntime(Agent("worker", tools=[record], model=ScriptedModel([response])))

    path = tmp_path / "runs.db"
    options = {"run_id": "job", "max_identical_tool_batches": 1}
    paused = await runtime("first").run(
        "start", checkpoint_store=SQLiteRunCheckpointStore(path, revision="v1"), **options
    )
    assert paused.state.paused and invoked == []

    reopened = SQLiteRunCheckpointStore(path, revision="v1")
    with pytest.raises(ToolLoopError):
        await runtime("second").run(
            ApprovalDecision("first", True), checkpoint_store=reopened, **options
        )
    assert invoked == [1]
    assert (await reopened.get("job")).status == "failed"


@pytest.mark.parametrize("phase", ["start", "claim", "finish"])
async def test_cancellation_waits_for_checkpoint_write(tmp_path, monkeypatch, phase):
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    options = {"run_id": "job", "checkpoint_store": store}
    invoked = []

    @function_tool(needs_approval=True)
    def record() -> str:
        invoked.append("executed")
        return "ok"

    responses = [ModelResponse(tool_calls=[ToolCall("record", {}, "approve")])]
    agent = Agent("worker", tools=[record], model=ScriptedModel(responses))
    input = "start"
    if phase == "claim":
        await Runner.run(agent, input, **options)
        input = ApprovalDecision("approve", True)

    loop = asyncio.get_running_loop()
    written = asyncio.Event()
    release = Event()
    method = f"_{phase}"
    original = getattr(store, method)

    def block_write(*args):
        original(*args)
        loop.call_soon_threadsafe(written.set)
        if not release.wait(5):
            raise TimeoutError("Test did not release checkpoint writer")

    monkeypatch.setattr(store, method, block_write)
    task = asyncio.create_task(Runner.run(agent, input, **options))
    try:
        await asyncio.wait_for(written.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        task.cancel()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    checkpoint = await store.get("job")
    assert checkpoint.status == ("paused" if phase == "finish" else "cancelled")
    if phase == "finish":
        assert checkpoint.pending_approval.id == "approve"
    else:
        assert checkpoint.pending_approval is None
        with pytest.raises(RunCheckpointError, match="no available"):
            await Runner.run(agent, ApprovalDecision("approve", True), **options)
    assert invoked == []


async def test_cancel_during_approved_tool_settles_without_replay(tmp_path):
    started = asyncio.Event()
    effects = []

    @function_tool(needs_approval=True)
    async def record() -> str:
        effects.append("executed")
        started.set()
        await asyncio.Future()
        return "ok"

    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    options = {"run_id": "job", "checkpoint_store": store}
    model = ScriptedModel([ModelResponse(tool_calls=[ToolCall("record", {}, "approve")])])
    agent = Agent("worker", tools=[record], model=model)
    await Runner.run(agent, "start", **options)
    decision = ApprovalDecision("approve", True)
    task = asyncio.create_task(Runner.run(agent, decision, **options))
    try:
        await asyncio.wait_for(started.wait(), 5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert (await store.get("job")).status == "cancelled"
    with pytest.raises(RunCheckpointError, match="no available"):
        await Runner.run(agent, decision, **options)
    assert effects == ["executed"]
