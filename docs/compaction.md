# Conversation History Compaction

Attach `ContextCompressor` to `MemoryPlugin` on a session-backed runtime:

```python
from agentic import AgentRuntime, ContextCompressor, InMemoryLongTermMemory, MemoryPlugin

runtime = AgentRuntime.in_memory(
    agent,
    plugins=[MemoryPlugin(InMemoryLongTermMemory(), ContextCompressor(max_messages=40))],
)
```

Before adding the current input, the plugin replaces older exchanges with an
excerpt and leaves stored session history intact. `max_messages` is a soft
target: the compressor keeps the newest exchange whole, including tool calls
and replies, and preserves system messages and injected memory. The default
excerpt omits tool result bodies and non-text content.

Pass `summarizer=` for custom behavior. The sync or async callback receives the
removed messages, including tool and non-text payloads, as read-only input and
must return a string. Callback errors propagate. The summary body is limited to
`max_summary_chars` (default 2,000), excluding its header. Use `ContextBudget`
separately to enforce a token limit on the final model request.

## Model-Based Summaries

Use `ModelHistorySummarizer` as the `summarizer=` callback. Supply a model that
the application has approved to receive historical conversation text.

```python
from agentic import ContextCompressor, ModelHistorySummarizer

compressor = ContextCompressor(
    max_messages=40,
    summarizer=ModelHistorySummarizer(summary_model, max_input_chars=12_000, timeout=30),
)
```

The summarizer sends bounded text excerpts from removed exchanges, prioritizing
recent excerpts within that range and presenting them in chronological order.
It omits tool output by default. Set `include_tool_outputs=True` to send text
tool results. Use `instructions=` to guide the summary toward application needs.
The request exposes zero tools. A timeout, refusal, or unusable response aborts
compaction before the main model runs. The runtime preserves stored history.
The separate summary request does not contribute to the main run's usage totals.

## Compaction Hooks

`before_compaction` receives a `CompactionEvent` once an eligible set of older
exchanges has been selected. Return `True` to proceed or `False` to pass the
original history through. `after_compaction` receives the completed event
before the model runs. Both hooks accept sync or async callbacks.

```python
def allow_compaction(event):
    return event.covered_messages >= 4

compressor = ContextCompressor(40, before_compaction=allow_compaction)
```

Events contain input, covered, and projected message counts. After compaction,
`summary_chars` reports the length of the bounded summary body. Hooks receive
counts only. A no-op emits neither hook, and a veto or failed summarizer skips
the completion hook. Callback exceptions abort the run before the model request.

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_history_compaction.py
uv run --locked --no-dev python examples/model_compaction.py
```
