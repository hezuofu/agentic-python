import asyncio

import pytest

from agentic import Agent, FallbackModel, ModelEndpointError, ModelResponse, Runner, ScriptedModel
from agentic.agent import ModelTextDelta
from agentic.exceptions import ModelRefusalError


class FailingModel:
    def __init__(self, error):
        self.error = error

    async def generate(self, messages, tools=(), *, system=None):
        raise self.error


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
async def test_runner_recovers_from_transient_http_errors(status):
    backup = ScriptedModel([ModelResponse(text="backup")])
    model = FallbackModel(
        FailingModel(ModelEndpointError("unavailable", status_code=status)), backup
    )
    assert (await Runner.run(Agent("assistant", model=model), "hello")).final_output == "backup"
    backup.assert_complete()


@pytest.mark.parametrize(
    "error", [ModelEndpointError("forbidden", status_code=403), ValueError("bad response")]
)
async def test_default_policy_propagates_permanent_errors(error):
    with pytest.raises(type(error)) as failure:
        await FallbackModel(FailingModel(error), ScriptedModel([])).generate([])
    assert failure.value is error


@pytest.mark.parametrize("error", [ModelRefusalError("refused"), asyncio.CancelledError()])
async def test_custom_policy_cannot_override_cancellation_or_refusal(error):
    with pytest.raises(type(error)) as failure:
        await FallbackModel(
            FailingModel(error), ScriptedModel([]), retry_on=lambda _: True
        ).generate([])
    assert failure.value is error


async def test_chain_exhaustion_propagates_last_error():
    error = RuntimeError("last error")
    model = FallbackModel(
        FailingModel(TimeoutError()), FailingModel(ConnectionError()), FailingModel(error)
    )
    with pytest.raises(RuntimeError) as failure:
        await model.generate([])
    assert failure.value is error


@pytest.mark.parametrize("emit_first", [False, True])
async def test_stream_switches_only_before_first_event(emit_first):
    closed = []

    class Primary(FailingModel):
        async def stream(self, messages, tools=(), *, system=None):
            try:
                if emit_first:
                    yield ModelTextDelta("partial")
                raise self.error
            finally:
                closed.append(True)

    class Backup(ScriptedModel):
        async def generate(self, messages, tools=(), *, system=None):
            assert closed == [True]
            return await super().generate(messages, tools, system=system)

    backup = Backup([] if emit_first else [ModelResponse(text="backup")])
    model = FallbackModel(Primary(TimeoutError("stream failed")), backup)
    run = Runner.run_streamed(Agent("assistant", model=model), "hello")
    if emit_first:
        with pytest.raises(TimeoutError, match="stream failed"):
            async for _ in run.stream_events():
                pass
    else:
        async for _ in run.stream_events():
            pass
        assert run.final is not None and run.final.final_output == "backup"
    assert closed == [True]
    backup.assert_complete()


async def test_schema_is_bound_to_each_candidate_without_mutating_originals():
    class Native(ScriptedModel):
        def with_output_schema(self, schema):
            assert schema == {"type": "object"}
            schema.clear()
            return self.bound

    primary = Native([])
    primary.bound = FailingModel(TimeoutError())
    backup = Native([])
    backup.bound = ScriptedModel([ModelResponse(text='{"answer":"ok"}')])
    schema = {"type": "object"}
    model = FallbackModel(primary, backup).with_output_schema(schema)
    assert (await model.generate([])).text == '{"answer":"ok"}'
    assert schema == {"type": "object"}
    with pytest.raises(TypeError, match="Every fallback candidate"):
        FallbackModel(primary, ScriptedModel([])).with_output_schema(schema)
