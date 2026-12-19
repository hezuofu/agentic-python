# Application-layer capabilities

The web workspace exposes four engine subsystems that previously had no HTTP
surface: long-term memory, skills, MCP connectors and bounded agent
orchestration. All routes are authenticated with the same bearer token as the
chat service and are tenant-scoped.

Wire them through `create_app` with optional keyword arguments:

```python
from agentic import Agent
from agentic.mcp import MCPRegistry
from api.main import create_app

app = create_app(
    authenticate=...,
    capability_memory_db=".agentic-data/memory.db",
    capability_agents={"researcher": researcher_agent},
    capability_mcp=registry,
)
```

Each argument is optional. A capability is only registered when its backing
store is configured. `api.server:create_server` enables the memory browser by
default and loads specialist agents listed in `AGENTIC_AGENTS` (comma-separated)
when model credentials are present.

## Memory

Long-term memories are readable, searchable and deletable. The browser writes
through `SQLiteLongTermMemory` so records stay compatible with the runtime's
`MemoryPlugin` (same tenant, `default` namespace).

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/v1/memory?limit=100` | List non-expired records for the tenant |
| `POST` | `/v1/memory` | Upsert `{key, value, metadata?}` |
| `POST` | `/v1/memory/search` | Ranked search using `{key, value: "query"}` |
| `DELETE` | `/v1/memory/{key}` | Remove one record |

Expired records are hidden from listing and search; the runtime's `prune()`
reclaims them.

## Skills

`GET /v1/skills` lists the registered `LocalSkillCatalog` as
`{name, description}` pairs only for principals granted `load_skill` on the
entry agent. Skills remain server-owned: the agent reads the
`SKILL.md` body through the `load_skill` tool, so the catalog never leaks file
contents to the browser.

## Connectors

`GET /v1/connectors` lists registered MCP tools granted to the principal on the
entry agent. Each tool includes its input schema, annotations and a `callable`
flag. `POST /v1/connectors/{name}/call` takes a JSON object with an `arguments`
object and requires the tool in the server's `direct_connector_tools` allowlist.
The allowlist defaults to empty. Direct calls validate inputs and have a timeout
but do not enter Runner approval; only opt in tools that do not require it.

## Agents and orchestration

`GET /v1/agents` lists only configured agents and tools granted to the caller,
without exposing agent instructions. `POST /v1/agents/orchestrate` runs a
bounded, isolated fan-out:

```json
{
  "tasks": [
    {"key": "find", "agent": "researcher", "task": "Find three facts"},
    {"key": "write", "agent": "writer", "task": "Summarize", "depends_on": ["find"]}
  ],
  "max_concurrency": 4
}
```

Each task is delegated through `Agent.as_tool()`, giving it an isolated
context. Dependencies form a DAG; a cycle or unknown dependency is rejected.
`max_concurrency` is capped at 32. Outcomes report `succeeded`, `failed` or
`blocked`, with content-free error types. An agent absent from the principal's
grants returns `403`.

`POST /v1/agents/orchestrate/stream` accepts the same body and streams the run
as `text/event-stream`. `ParallelAgents` accepts an optional `on_event` observer
(`run_with_outcomes(..., on_event=sink)`) that fires synchronously at each
lifecycle point; the service bridges it through an `asyncio.Queue`. Event names:

| Event | Data |
| --- | --- |
| `task_pending` | `{key, agent}` for every staged task |
| `task_started` | `{key, agent}` when a branch is dispatched |
| `task_succeeded` | `{key, output}` |
| `task_failed` | `{key, error_type}` (no failure content) |
| `task_blocked` | `{key, blocked_by}` |
| `run_complete` | `{outcomes: {key: {status}}}` summary |
| `result` | `{outcomes: {key: full outcome}}` terminal result |
| `error` / `complete` | error details / stream terminator |

The observer is optional, so existing `run()` / `run_with_outcomes()` callers are
unchanged. Failure details stay content-free on the wire.

## Web UI

The workspace sidebar adds Memory, Skills, Connectors and Agents pages. They
load independently on unlock so an unconfigured capability never blocks chat.
The Agents page is a command center: an **agent fleet** (stage a task per agent),
a **mission plan** builder (key, agent, instruction, dependency checkboxes and
a concurrency slider), a live **execution graph** whose nodes change color with
task state, and a **live trace** timeline fed by the streaming endpoint. The
final result board shows each task's output, error type and blockers.
