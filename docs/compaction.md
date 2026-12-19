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

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_history_compaction.py
```
