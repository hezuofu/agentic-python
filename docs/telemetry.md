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
input/output token histograms; it does not infer billing costs. Set
`AGENT_MODEL_PROVIDER_NAME` when the provider is known: the Chat Completions
protocol alone does not identify the provider. Prompts, response text, tool
arguments and credentials are excluded. With model spans enabled, failed turn
and model spans record the exception type instead of its message.

## Run Locally

```sh
uv run --locked --no-dev --group test --extra otel pytest tests/test_gen_ai_tracing.py
```
