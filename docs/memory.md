# Local Long-Term Memory

`SQLiteLongTermMemory` stores explicit reference records, separate from chat
history. It supports JSON values and metadata, upsert, search, and deletion.
By default, search ranks by distinct matching terms (then by key), with Unicode
normalization and Han-character matching.

```python
from agentic import Agent, AgentRuntime, MemoryPlugin, SQLiteLongTermMemory

async def runtime_with_memory(model, db_path):
    memory = SQLiteLongTermMemory(db_path)
    await memory.store("shipping", {"shipping_days": 3}, source="policy")
    return AgentRuntime(Agent("chat", model=model), plugins=[MemoryPlugin(memory)])
```

Set `AGENTIC_MEMORY_DB_PATH` to a local SQLite file (its parent directory must
already exist) to enable read access in both default HTTP chat routes. Custom
runtime factories opt in explicitly with `MemoryPlugin`. Neither route writes
conversation history or exposes a memory management endpoint. Load curated
records with `store` and remove them with `delete`; only matching values, not
metadata, are included in model input.

Construct and use the store inside the verified `tenant_scope` in authenticated
services. Records are shared by that tenant and the server-selected `namespace`
(default `default`), not by all users or databases. An unscoped local store
cannot be used inside a tenant scope. Keep the database outside the repository
with restricted filesystem permissions, and store only records authorized for
disclosure to the tenant's users and model provider.

### Semantic Retrieval

Inject a local embedding callback into the same memory store. The callback can
be synchronous or asynchronous and returns a finite, nonzero vector. Use an
async wrapper with `asyncio.to_thread` for blocking local model inference.

```python
from agentic import MemoryEmbedding, SQLiteLongTermMemory

embedding = MemoryEmbedding("local-model-v1", 384, encode, min_similarity=0.4)
memory = SQLiteLongTermMemory(db_path, namespace="shipping", embedding=embedding)
await memory.store("delivery", "Standard parcels arrive within three business days.")
records = await memory.search("How long does shipping take?", limit=3)
```

The callback receives the record value (JSON text for structured values) or the
search query. Choose a model ID that identifies the model and preprocessing
version. The store filters by tenant, namespace, model ID, and dimension, then
ranks by cosine similarity and breaks ties by key. Exact search scans the
matching vectors and is intended for small local collections.

Re-store existing records with the embedding configured to index them. Each
record has one current vector. Re-storing through a lexical instance removes any
previous vector while retaining lexical search. Callback failures propagate and
leave existing records intact. Use a custom HTTP runtime factory to enable this
mode in the service.

## Run Locally

```sh
uv run --locked --no-dev python examples/memory.py
```
