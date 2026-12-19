# GenAI Telemetry

Install `.[otel]` for the OpenTelemetry SDK. Attach `OTelProcessor` to a
`Tracer` and opt in with `TracingPlugin` (or pass `tracer` and `tracing_config`
directly to the runner). Configure SDK providers and exporters in your application.

```python
from opentelemetry import metrics, trace
from agentic import AgentRuntime, OTelProcessor, Tracer, TracingPlugin

processor = OTelProcessor(trace.get_tracer("my-agent"), meter=metrics.get_meter("my-agent"))
plugin = TracingPlugin(Tracer([processor]), {"include_model_spans": True})
async with AgentRuntime(agent, plugins=[plugin]) as runtime:
    result = await runtime.run("Summarize the findings")
```

Model spans cover ordinary and streaming calls, with one span per model attempt
in the retry policy. They include available request and response identifiers,
finish reasons, and reported token counts. A meter adds operation duration and
input/output token histograms. Set
`AGENT_MODEL_PROVIDER_NAME` when the provider is known: the Chat Completions
protocol alone does not identify the provider. Prompts, response text, tool
arguments and credentials are excluded. With model spans enabled, failed turn
and model spans record the exception type instead of its message.

## Context Manifest

Set `include_context_manifest=True` alongside `include_model_spans=True` in
`TracingPlugin` to record `agentic.context.*` attributes on model spans. The
manifest counts final messages by role, including a separate category for
injected memory and summaries. It also records the message count before the
request budget runs, repair message count, visible tool count, and flags for
instructions contributed by the context builder and output codec. Role counts
reflect the actual request after budget fitting. Payload trimming can reduce
tokens while leaving message counts unchanged.

The manifest is off by default. It contains only counts and booleans and
applies to regular and streamed calls. Budget rejections happen before model
dispatch and produce no model span.

## Estimated Cost

Inject `CostProcessor` before `OTelProcessor` so the estimate is attached to
the completed model span before export. The processor works with a plain `Tracer`
too. The application supplies USD prices per million tokens.

```python
from agentic import CostProcessor, TokenRates, Tracer, TracingPlugin

prices = {("my-provider", "my-model"): TokenRates(input=2, output=8, cached_input=0.5)}
plugin = TracingPlugin(
    Tracer([CostProcessor(prices), processor]), {"include_model_spans": True}
)
```

The example uses illustrative prices. Match the exact provider and response
model, or the request model if the response has no model name. Pricing requires
reported input and output totals. Cached tokens are part of the input total
and use the input rate when `cached_input` is omitted. If cache usage is absent,
the input rate applies to the entire input. Reasoning tokens are already part of
the output total. The processor skips failed calls and unknown prices.

`agentic.usage.estimated_cost_usd` is a token-based estimate. Provider invoices
can include separate fees, discounts, or other billing adjustments. With a meter,
`agentic.client.estimated_cost` sums estimates in USD. Enable `include_tenant=True`
to add the authenticated `agentic.tenant.id` to priced spans. Tenant IDs are
excluded from metric labels.

## Run Locally

```sh
uv run --locked --no-dev --group test --extra otel pytest tests/test_gen_ai_tracing.py
```
