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

## Knowledge base

`KnowledgeService` keeps folder and document metadata in its own SQLite file and
stores document bytes through the shared `StorageRegistry` under the `knowledge`
category, so the active storage backend serves knowledge-base content. Wire it
through `create_app(authenticate=..., knowledge_service=...)`; `create_server` enables it by
default and also links stored task artifacts.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET/POST` | `/v1/knowledge/folders` | List or create folders (`name`, optional `parent_id`) |
| `PATCH/DELETE` | `/v1/knowledge/folders/{id}` | Rename, move or delete an empty folder |
| `GET/POST` | `/v1/knowledge/documents` | List (`folder_id`, `q`, `filter`, `media_type`) or create a text document |
| `POST` | `/v1/knowledge/documents/upload` | Upload a supported file as `content_base64` |
| `POST` | `/v1/knowledge/documents/link` | Save an `http` or `https` web link |
| `GET/PATCH/DELETE` | `/v1/knowledge/documents/{id}` | Read, rename, move, favorite or delete a document |
| `GET/PUT` | `/v1/knowledge/documents/{id}/content` | Fetch raw bytes or replace editable text |
| `GET` | `/v1/knowledge/tasks` | Group stored task artifacts by run and conversation |
| `POST` | `/v1/knowledge/tasks/{file_id}/save` | Copy a task artifact into the knowledge base |

Supported suffixes are `.md`, `.markdown`, `.txt`, `.csv`, `.json`, `.html`,
`.htm`, `.png`, `.jpg` and `.jpeg`, each limited to 2 MB. Listing `filter=recent`
orders by last opened time and `filter=favorite` returns favorites. Saving an
artifact creates an independent object and is idempotent per owner and source file
ID. Editing replaces the knowledge object's URI; deleting removes only its owned
object. Existing shared artifact entries detach when edited or saved again, and
deleting a shared entry leaves the original artifact intact.

## Scheduled tasks

`ScheduleService` persists scheduled tasks and their run history in its own
SQLite file and submits due triggers through `RunService.submit_task`, so every
execution is an ordinary background task that appears in `GET /v1/tasks`.
Wire it through `create_app(authenticate=..., schedule_service=...)`; `create_server` enables it by
default and runs its poller in the application lifespan. The service needs a
principal resolver so stored owners fire with their original grants.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET/POST` | `/v1/schedules` | List or create a schedule (`name`, `prompt`, optional `model`, `trigger`, `enabled`) |
| `GET/PATCH/DELETE` | `/v1/schedules/{id}` | Read with recent runs, edit fields or trigger, enable/pause, delete |
| `POST` | `/v1/schedules/{id}/run` | Run immediately without changing `next_run_at` |
| `GET` | `/v1/schedules/{id}/runs` | List recent executions with live task status |

Triggers are `once` (`run_at`), `interval` (`interval_minutes`, up to one week),
`daily` (`time_of_day`), `weekly` (`time_of_day`, `weekdays` 0–6 with 0 Monday)
and `monthly` (`time_of_day`, `day_of_month` clamped to the month's last day).
Wall-clock values use the host's IANA time zone by default. Set
`AGENTIC_SCHEDULE_TIMEZONE` (for example, `America/New_York`) to override it and
use the same setting in all processes that share a schedule database. The override
does not rewrite `next_run_at` values already stored; edit the trigger to recalculate
one immediately. Recurring wall-clock schedules skip a nonexistent local time during
a clock advance and use the earlier occurrence when clocks repeat an hour. A naive
one-time timestamp uses the same overlap rule but rejects a nonexistent time with
`invalid_schedule`; an explicit UTC offset preserves the requested instant. A
one-time schedule in the past returns `schedule_in_past`.

The poller runs every 15 seconds and coalesces missed occurrences into one catch-up
execution. It commits the claim in SQLite before submitting the background task,
so other pollers using that database cannot dispatch the same occurrence. A crash
between those steps can lose that occurrence; dispatch is not exactly-once. The
poller records `last_run_at`/`last_status` and disables `once` schedules when claimed.
Owners are capped at 100 schedules and 200 run records each.

## Web UI

The workspace sidebar adds Memory, Skills, Connectors, Scheduled tasks,
Knowledge base and Agents pages; model management lives in Settings (模型).
They load independently on unlock so an unconfigured capability never blocks
chat. The Scheduled tasks page lists each
schedule with its plan, next and last run, an enable/pause switch, edit and
delete actions, an immediate run button and expandable run history that links
into the background task detail (`#/tasks`). The Knowledge base page offers
Recent, My files, From tasks and External sources sections: folders and document
lists, search by name or content, type filters, upload and link entry points,
inline text editing, an artifact inbox that saves task output, and a preview
pane that adds a document to the current chat as an attachment. External
sources are not bundled; they are reached through MCP connectors.
The Agents page is a command center: an **agent fleet** (stage a task per agent),
a **mission plan** builder (key, agent, instruction, dependency checkboxes and
a concurrency slider), a live **execution graph** whose nodes change color with
task state, and a **live trace** timeline fed by the streaming endpoint. The
final result board shows each task's output, error type and blockers.
