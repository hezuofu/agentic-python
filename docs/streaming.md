# Stream an Agent Run

Use `Runner.run_streamed(agent, input)` or `runtime.run_streamed(input)`. The
run starts when you consume its events. Exhaust the iterator to read `.final`,
or exit the async context to stop early. Model and tool failures propagate from
the iterator. An early exit does not undo tools that already ran.

```python
from agentic import ModelTextDelta, RawResponsesStreamEvent, Runner

async with Runner.run_streamed(agent, 'Summarize the report') as run:
    async for event in run.stream_events():
        if isinstance(event, RawResponsesStreamEvent) and isinstance(event.data, ModelTextDelta):
            print(event.data.text, end='', flush=True)
    result = run.final
```

- `ChatCompletionsHTTPModel` reads vendor SSE without an SDK. It requires a
  complete `stop` or `tool_calls` finish and a `[DONE]` event. It assembles tool
  calls before execution and accounts for the endpoint's reported token usage.
  Both response modes expose `cached_input_tokens` and `reasoning_output_tokens`
  when the endpoint reports them. Run usage (including JSON and SSE results) sums
  each field only across requests that report it. A missing or null detail is not
  counted; an explicit zero is retained. These are subsets of `input_tokens`
  and `output_tokens`, respectively, and do not increase the token budget charge.
  Model spans record nonzero details as `gen_ai.usage.cache_read.input_tokens`
  and `gen_ai.usage.reasoning.output_tokens`; token metrics still record totals only.
  Set `extra_body={'stream_options': {'include_usage': False}}` if the endpoint
  does not support streaming usage. An in-flight blocking read can finish in
  the background after cancellation, subject to the socket timeout.
- Custom streaming models yield `ModelTextDelta` events and one terminal
  `ModelResponse`. `generate()`-only models still emit live semantic events
  such as tool calls, results, handoffs, and the final message; they do not
  synthesize text deltas. Native streaming requests are not automatically
  retried. Tool execution and approval retain the ordinary runner behavior.
- Deltas are provisional and identified by turn. The runner withholds them
  when output guardrails, run policies, or a structured output codec are set.
  Use `.final.final_output` for the accepted output, and `.final.state` to
  check for a pending approval. The same checkpoint options work when resuming.

## Run Locally

```sh
uv run --locked --no-dev --extra api python examples/sse.py
```
