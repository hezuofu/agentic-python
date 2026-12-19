import asyncio
import json

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ChatCompletionsHTTPModel,
    ContextBudget,
    ContextBudgetExceeded,
    CostProcessor,
    ModelResponse,
    OTelProcessor,
    Runner,
    TokenRates,
    Tracer,
    TracingPlugin,
)
from agentic.policies import RetryPolicy
from agentic.tenancy import TenantPrincipal, tenant_scope
from agentic.tracing.cost import COST_ATTRIBUTE, COST_METRIC

CONFIG = {"include_model_spans": True}


@pytest.mark.parametrize("streamed", [False, True])
async def test_http_model_exports_gen_ai_spans_and_histograms(monkeypatch, streamed):
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import SpanKind

    sdk = TracerProvider()
    exporter = InMemorySpanExporter()
    sdk.add_span_processor(SimpleSpanProcessor(exporter))
    reader = InMemoryMetricReader()
    meters = MeterProvider(metric_readers=[reader])
    otel = sdk.get_tracer(__name__)
    processor = OTelProcessor(otel, meter=meters.get_meter(__name__))
    prices = {("test-provider", "actual-model"): TokenRates(2, 4, 0.5)}
    tracer = Tracer([CostProcessor(prices, include_tenant=True), processor])
    metadata = {"model": "actual-model", "id": "response-1"}
    usage = {
        "prompt_tokens": 12,
        "completion_tokens": 3,
        "prompt_tokens_details": {"cached_tokens": 5},
        "completion_tokens_details": {"reasoning_tokens": 2},
    }
    if streamed:
        frames = [
            {**metadata, "choices": [{"delta": {"content": "private reply"}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": usage},
        ]

        def stream_data(*args):
            yield from (json.dumps(frame) for frame in frames)
            yield "[DONE]"

        monkeypatch.setattr(ChatCompletionsHTTPModel, "_stream_data", stream_data)
    else:
        monkeypatch.setattr(
            ChatCompletionsHTTPModel,
            "_post",
            lambda *args: {
                **metadata,
                "usage": usage,
                "choices": [{"message": {"content": "private reply"}, "finish_reason": "stop"}],
            },
        )
    model = ChatCompletionsHTTPModel(
        base_url="http://localhost/v1",
        api_key="private credential",
        model="requested-model",
        provider_name="test-provider",
        temperature=0.25,
        max_tokens=100,
    )
    try:
        principal = TenantPrincipal("tenant-a", "private subject", {"a": frozenset()})
        with otel.start_as_current_span("upstream"), tenant_scope(principal):
            async with AgentRuntime(
                Agent("a", model=model, instructions="private instructions"),
                plugins=[TracingPlugin(tracer, CONFIG)],
            ) as runtime:
                if streamed:
                    run = runtime.run_streamed("private prompt")
                    async for _ in run.stream_events():
                        pass
                    result = run.final
                else:
                    result = await runtime.run("private prompt")
        assert result.final_output == "private reply"
        client, turn, upstream = exporter.get_finished_spans()
        assert client.kind == SpanKind.CLIENT and client.name == "chat requested-model"
        assert client.parent.span_id == turn.context.span_id
        assert turn.parent.span_id == upstream.context.span_id
        assert client.context.trace_id == upstream.context.trace_id
        assert client.attributes == {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": "test-provider",
            "gen_ai.request.model": "requested-model",
            "gen_ai.request.temperature": 0.25,
            "gen_ai.request.max_tokens": 100,
            "gen_ai.response.id": "response-1",
            "gen_ai.response.model": "actual-model",
            "gen_ai.response.finish_reasons": ("stop",),
            "gen_ai.usage.input_tokens": 12,
            "gen_ai.usage.output_tokens": 3,
            "gen_ai.usage.cache_read.input_tokens": 5,
            "gen_ai.usage.reasoning.output_tokens": 2,
            COST_ATTRIBUTE: pytest.approx(0.0000285),
            "agentic.tenant.id": "tenant-a",
        }
        assert "private" not in repr(tracer.export())
        data = {
            metric.name: metric.data.data_points
            for resource in reader.get_metrics_data().resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
        }
        assert data["gen_ai.client.operation.duration"][0].sum > 0
        points = data["gen_ai.client.token.usage"]
        assert {p.attributes["gen_ai.token.type"]: p.sum for p in points} == {
            "input": 12,
            "output": 3,
        }
        assert all("gen_ai.response.id" not in p.attributes for p in points)
        (cost,) = data[COST_METRIC]
        assert cost.value == pytest.approx(0.0000285)
        assert "agentic.tenant.id" not in cost.attributes
    finally:
        sdk.shutdown()
        meters.shutdown()


async def test_retry_attempts_are_separate_and_failures_do_not_leak_exception_text():
    class Model:
        attempts = 0

        async def generate(self, *args, **kwargs):
            self.attempts += 1
            if self.attempts <= 2:
                raise RuntimeError("private upstream failure")
            return ModelResponse(text="ok")

    tracer = Tracer()
    model = Model()
    agent = Agent("a", model=model)
    with pytest.raises(RuntimeError, match="private upstream failure"):
        await Runner.run(
            agent,
            "input",
            tracer=tracer,
            tracing_config=CONFIG,
            retry_policy=RetryPolicy(max_retries=1),
        )
    assert [span.error for span in tracer.spans] == ["RuntimeError"] * 3
    assert all(
        span.ended and span.attributes["error.type"] == "RuntimeError" for span in tracer.spans
    )
    assert "private" not in repr(tracer.export())
    result = await Runner.run(agent, "input", tracer=tracer)
    assert result.final_output == "ok"
    assert [span.name for span in tracer.spans] == ["agent.turn", "chat", "chat", "agent.turn"]


async def test_cancelled_stream_ends_model_span_and_omits_unreported_usage():
    started = asyncio.Event()

    class Model:
        async def stream(self, *args, **kwargs):
            started.set()
            await asyncio.Event().wait()
            yield ModelResponse(text="unreachable")

        async def generate(self, *args, **kwargs):
            raise AssertionError("non-streaming path used")

    tracer = Tracer()
    run = Runner.run_streamed(
        Agent("a", model=Model()),
        "input",
        tracer=tracer,
        tracing_config={**CONFIG, "include_task_and_turn_spans": False},
    )

    async def consume():
        async for _ in run.stream_events():
            pass

    consumer = asyncio.create_task(consume())
    await asyncio.wait_for(started.wait(), 2)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer
    (span,) = tracer.spans
    assert span.ended and span.error == "CancelledError" and span.parent is None
    assert not any(key.startswith("gen_ai.usage") for key in span.attributes)


async def test_context_preflight_failure_does_not_count_as_a_model_call():
    class Model:
        async def generate(self, *args, **kwargs):
            raise AssertionError("over-budget request was dispatched")

    tracer = Tracer()
    with pytest.raises(ContextBudgetExceeded):
        await Runner.run(
            Agent("a", model=Model()),
            "input",
            tracer=tracer,
            tracing_config=CONFIG,
            context_budget=ContextBudget(1),
        )
    assert [span.name for span in tracer.spans] == ["agent.turn"]


@pytest.mark.parametrize(
    ("changes", "error", "expected"),
    [
        ({}, None, 0.000016),
        ({"gen_ai.usage.input_tokens": 0, "gen_ai.usage.output_tokens": 0}, None, 0),
        ({"gen_ai.usage.input_tokens": None}, None, None),
        ({"gen_ai.usage.output_tokens": False}, None, None),
        ({"gen_ai.usage.cache_read.input_tokens": 5}, None, None),
        ({"gen_ai.response.model": "unpriced"}, None, None),
        ({"gen_ai.provider.name": "other"}, None, None),
        ({"gen_ai.operation.name": "other"}, None, None),
        ({}, "CancelledError", None),
    ],
)
def test_cost_processor_skips_unpriceable_calls(changes, error, expected):
    tracer = Tracer([CostProcessor({("provider", "model"): TokenRates(2, 4)})])
    attributes = {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "provider",
        "gen_ai.request.model": "model",
        "gen_ai.usage.input_tokens": 4,
        "gen_ai.usage.output_tokens": 2,
        **changes,
    }
    with tenant_scope(TenantPrincipal("tenant-a", "subject")):
        span = tracer.start("chat model", **attributes)
        tracer.end(span, error=error)
    if expected is None:
        assert COST_ATTRIBUTE not in span.attributes
    else:
        assert span.attributes[COST_ATTRIBUTE] == pytest.approx(expected)
    assert "agentic.tenant.id" not in span.attributes


@pytest.mark.parametrize("invalid", [-1, float("nan"), float("inf"), True, None])
def test_token_rates_reject_invalid_prices(invalid):
    with pytest.raises(ValueError, match="nonnegative"):
        TokenRates(invalid, 1)
