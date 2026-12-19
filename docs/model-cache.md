# Local Model Cache

Wrap a model with `CachedModel` to reuse complete text replies for identical
tool-free requests. Use a separate wrapper per model configuration and workload.
Choose workloads where replaying a previous answer is acceptable and model
behavior depends only on its explicit request and fixed configuration.

```python
from agentic import Agent, CachedModel

agent = Agent("classifier", model=CachedModel(model, max_entries=128, ttl=60))
```

Cache keys include the ordered message roles and text, the system instructions,
and the active tenant and subject. Unauthenticated calls share a separate scope
within the wrapper. Entries live in process memory and may contain private text.
Use the wrapper on one event loop. `clear()` invalidates entries and prevents
already-running misses from refilling them. Concurrent misses may each call
the provider. Entries expire at the configured TTL and the least recently used
entry is evicted when capacity is exceeded.

Tool schemas, non-text messages, message metadata, native streaming and native
structured output bypass the cache. Failed or incomplete responses and responses
with tool calls or handoffs are never stored. `max_entry_chars` limits the stored
request and reply text per entry. A hit returns text and model metadata with zero
provider usage, without replaying raw provider payloads or response identifiers.

```console
uv run --locked --no-dev python examples/model_cache.py
```
