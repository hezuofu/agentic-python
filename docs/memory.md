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

### Expiration and Cleanup

Pass a timezone-aware `datetime` as `expires_at` when storing a record. Both
search modes exclude the record at or after that instant. Existing records
without an expiration remain searchable. Re-storing a key without an
expiration clears its previous deadline.

```python
from datetime import datetime, timedelta, timezone

deadline = datetime.now(timezone.utc) + timedelta(days=7)
await memory.store("delivery", "Standard delivery takes three days.", expires_at=deadline)
removed = await memory.prune(limit=100)
```

Call `prune` from your maintenance job inside the appropriate tenant scope.
Each call deletes up to `limit` expired records from that store's tenant and
namespace, earliest expiration first. It returns the number of records deleted
and removes their term and vector entries in the same transaction. Existing
SQLite files gain the expiration table on first use.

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

### Per-Turn Retrieval

Use `MemoryRetrieval` with `ContextPlugin` to choose a search query before each
model turn, including turns after tool calls. The callback may be synchronous
or asynchronous. It receives the run context and the projected conversation.
Treat its messages as read-only and return `None` or blank text to skip lookup.

```python
from agentic import AgentRuntime, ContextPlugin, MemoryRetrieval

def query(scope, messages):
    if messages and messages[-1].role == "tool":
        return "shipping policy"
    return None

retrieval = MemoryRetrieval(memory, query, limit=3, max_chars=1200)
runtime = AgentRuntime(agent, plugins=[ContextPlugin(retrieval)])
```

Pass `builder=` to wrap a custom context builder. Retrieval inserts a reference
message ahead of the current exchange. Results are limited by record count and
character count, and oversized values are skipped. `ContextBudget` still
applies to the final model request. Retrieval leaves stored history intact.
Query or storage errors propagate before the model call. For authenticated
services, construct the store in the verified tenant scope and choose which
conversation data the query callback may send to the memory backend.

## Run Locally

```sh
uv run --locked --no-dev python examples/memory.py
```
