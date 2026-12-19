import asyncio

import pytest

from agentic import (
    Agent,
    CircuitBreakerModel,
    ConcurrencyLimitedModel,
    FallbackModel,
    ModelCapacityExceeded,
    ModelResponse,
    Runner,
    ScriptedModel,
)
from agentic.agent import ModelTextDelta


async def test_overflow_switches_to_backup_without_tripping_circuit():
    started, release = asyncio.Event(), asyncio.Event()

    class Primary:
        async def generate(self, messages, tools=(), *, system=None):
            started.set()
            await release.wait()
            return ModelResponse(text="primary")

    primary = CircuitBreakerModel(
        ConcurrencyLimitedModel(Primary(), max_concurrency=1), failure_threshold=1
    )
    backup = ScriptedModel([ModelResponse(text="backup")])
    agent = Agent("chat", model=FallbackModel(primary, backup))
    first = asyncio.create_task(Runner.run(agent, "first"))
    try:
        await asyncio.wait_for(started.wait(), 3)
        assert (await asyncio.wait_for(Runner.run(agent, "overflow"), 3)).final_output == "backup"
        backup.assert_complete()
    finally:
        release.set()
        assert (await asyncio.wait_for(first, 3)).final_output == "primary"
    assert (await Runner.run(agent, "third")).final_output == "primary"


async def test_schema_binding_shares_capacity_and_cancel_releases_slot():
    started = asyncio.Event()

    class Native:
        def with_output_schema(self, schema):
            assert schema == {"type": "object"}
            return ScriptedModel([ModelResponse(text="{}")])

        async def generate(self, messages, tools=(), *, system=None):
            started.set()
            await asyncio.Future()

    model = ConcurrencyLimitedModel(Native(), max_concurrency=1)
    bound = model.with_output_schema({"type": "object"})
    running = asyncio.create_task(model.generate([]))
    try:
        await asyncio.wait_for(started.wait(), 3)
        with pytest.raises(ModelCapacityExceeded):
            await bound.generate([])
    finally:
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
    assert (await bound.generate([])).text == "{}"


@pytest.mark.parametrize("exit_mode", ["close", "error", "exhaust"])
async def test_stream_holds_slot_and_releases_it_after_cleanup(exit_mode):
    closed = asyncio.Event()

    class Streaming(ScriptedModel):
        async def stream(self, messages, tools=(), *, system=None):
            try:
                yield ModelTextDelta("partial")
                if exit_mode == "error":
                    raise RuntimeError("stream failed")
                yield ModelResponse(text="complete")
            finally:
                await asyncio.sleep(0)
                closed.set()

    model = ConcurrencyLimitedModel(Streaming([ModelResponse(text="available")]), max_concurrency=1)
    stream = model.stream([])
    try:
        assert await anext(stream) == ModelTextDelta("partial")
        with pytest.raises(ModelCapacityExceeded):
            await model.generate([])
        if exit_mode == "error":
            with pytest.raises(RuntimeError, match="stream failed"):
                await anext(stream)
        elif exit_mode == "exhaust":
            assert await anext(stream) == ModelResponse(text="complete")
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
    finally:
        await stream.aclose()
    assert closed.is_set()
    assert (await model.generate([])).text == "available"


def test_concurrency_limit_must_be_positive_integer():
    for value in (0, True, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            ConcurrencyLimitedModel(ScriptedModel([]), max_concurrency=value)
