import asyncio

import pytest

from agentic import (
    Agent,
    CircuitBreakerModel,
    FallbackModel,
    ModelCircuitOpen,
    ModelEndpointError,
    ModelResponse,
    Runner,
    ScriptedModel,
)
from agentic.agent import ModelTextDelta
from agentic.exceptions import ModelRefusalError
from agentic.models import circuit_breaker


class Scripted(ScriptedModel):
    async def generate(self, messages, tools=(), *, system=None):
        response = await super().generate(messages, tools, system=system)
        if isinstance(response, BaseException):
            raise response
        return response


async def test_threshold_skips_primary_and_recovers_through_runner(monkeypatch):
    now = 0.0
    monkeypatch.setattr(circuit_breaker, "monotonic", lambda: now)
    primary = Scripted([TimeoutError(), TimeoutError(), ModelResponse(text="recovered")])
    model = CircuitBreakerModel(primary, failure_threshold=2, cooldown=5)
    backup = ScriptedModel([ModelResponse(text="backup")] * 3)
    agent = Agent("assistant", model=FallbackModel(model, backup))
    for _ in range(3):
        assert (await Runner.run(agent, "hello")).final_output == "backup"
    now = 5
    assert (await Runner.run(agent, "hello")).final_output == "recovered"
    primary.assert_complete()
    backup.assert_complete()


async def test_stale_success_and_cancelled_probe_do_not_destroy_circuit_state(monkeypatch):
    now = 0.0
    monkeypatch.setattr(circuit_breaker, "monotonic", lambda: now)
    stale_started, stale_finish, probing = (asyncio.Event() for _ in range(3))

    class Endpoint:
        calls = 0

        async def generate(self, *_args, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                stale_started.set()
                await stale_finish.wait()
            elif self.calls == 2:
                raise TimeoutError()
            elif self.calls == 3:
                probing.set()
                await asyncio.Future()
            return ModelResponse(text="ok")

    model = CircuitBreakerModel(Endpoint(), failure_threshold=1, cooldown=5)
    stale = asyncio.create_task(model.generate([]))
    await asyncio.wait_for(stale_started.wait(), 3)
    with pytest.raises(TimeoutError):
        await model.generate([])
    stale_finish.set()
    await stale
    with pytest.raises(ModelCircuitOpen):
        await model.generate([])
    now = 5
    probe = asyncio.create_task(model.generate([]))
    await asyncio.wait_for(probing.wait(), 3)
    with pytest.raises(ModelCircuitOpen):
        await model.generate([])
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe
    assert (await model.generate([])).text == "ok"
    assert (await model.generate([])).text == "ok"


@pytest.mark.parametrize(
    "probe_error", [TimeoutError(), ModelEndpointError("denied", status_code=401)]
)
async def test_failed_probe_restarts_cooldown(monkeypatch, probe_error):
    now = 0.0
    monkeypatch.setattr(circuit_breaker, "monotonic", lambda: now)
    model = CircuitBreakerModel(
        Scripted([TimeoutError(), probe_error, ModelResponse(text="ok")]),
        failure_threshold=1,
        cooldown=5,
    )
    with pytest.raises(TimeoutError):
        await model.generate([])
    now = 5
    with pytest.raises(type(probe_error)):
        await model.generate([])
    now = 9
    with pytest.raises(ModelCircuitOpen):
        await model.generate([])
    now = 10
    assert (await model.generate([])).text == "ok"


async def test_schema_bindings_share_health_and_refusal_clears_failures():
    class Native(Scripted):
        def with_output_schema(self, schema):
            assert schema == {"type": "object"}
            return self

    model = CircuitBreakerModel(
        Native([TimeoutError(), ModelRefusalError("refused"), TimeoutError(), TimeoutError()]),
        failure_threshold=2,
    )
    for error in (TimeoutError, ModelRefusalError, TimeoutError, TimeoutError, ModelCircuitOpen):
        with pytest.raises(error):
            await model.with_output_schema({"type": "object"}).generate([])
    with pytest.raises(ModelCircuitOpen):
        await model.generate([])


async def test_partial_stream_failure_trips_circuit_for_next_turn_only():
    class Streaming(Scripted):
        async def stream(self, *_args, **_kwargs):
            yield ModelTextDelta("partial")
            raise TimeoutError()

    primary = CircuitBreakerModel(Streaming([]), failure_threshold=1)
    backup = ScriptedModel([ModelResponse(text="backup")])
    agent = Agent("assistant", model=FallbackModel(primary, backup))
    async with Runner.run_streamed(agent, "hello") as run:
        with pytest.raises(TimeoutError):
            async for _ in run.stream_events():
                pass
    async with Runner.run_streamed(agent, "hello") as run:
        async for _ in run.stream_events():
            pass
    assert run.final is not None and run.final.final_output == "backup"
    backup.assert_complete()
