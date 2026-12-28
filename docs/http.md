# Run the HTTP Service

Install with `pip install -e ".[api]"`. Configure the Chat Completions endpoint,
model and key in `.env` using `.env.example` as a reference, then run:

```sh
python -m uvicorn api.main:create_app --factory --env-file .env --host 127.0.0.1 --port 8000
```

This starts the API only. For the bundled browser client and local persistence,
use `api.server:create_server` below. Both launchers use the same FastAPI app
factory and environment-backed defaults; the browser launcher adds local stores,
authentication, and static assets.

`GET /health` checks service liveness, not provider readiness. `POST /v1/chat`
accepts `{"input":"Hello"}` and returns `run_id`, `output`, and `usage`. Send the
same JSON to `POST /v1/chat/stream` (for example, with a streaming `fetch` or
`curl -N`) to receive SSE `delta` events followed by exactly one `completed`
or `error` event while connected. Text deltas are provisional and include
their model turn; only `completed.output` is the final answer. Invalid
requests return HTTP 422 before streaming. After streaming starts, errors
are reported in the SSE body, not by changing the HTTP status.

Each request owns its runtime and server-generated run ID. There is no chat
history across requests or stream replay. The default
runtime registers no tools. Embedded deployments can supply a factory that
creates a fresh `AgentRuntime` per request. Disconnecting a stream cancels
its run but cannot reverse completed side effects. The default service is
unauthenticated; keep it on loopback. For shared deployments, configure the
[tenant mode](tenancy.md) and terminate TLS and enforce request size and rate limits
at the gateway.

### Durable Tool Approvals

Enable approvals in an embedded deployment by passing `authenticate=` and a
`SQLiteRunCheckpointStore` to `create_app(checkpoint_store=...)`. Keep the
database path and runtime revision consistent across processes. Provide
`checkpoint_agents` for saved handoff targets and create a fresh runtime per
request, with consistent agent and tool definitions.

- A paused JSON chat returns HTTP 409 with `code: approval_required` and the
  run ID. A paused SSE chat emits `approval_required` as its terminal event.
- `GET /v1/runs/{run_id}/approval` returns the pending request ID, tool name,
  arguments, and reason. Approval details and decision results use
  `Cache-Control: no-store`.
- `POST /v1/runs/{run_id}/approval` accepts `request_id`, a JSON boolean
  `approved`, and an optional `reason`. The authenticated identity supplies
  the reviewer. Approval returns the chat result or a new `approval_required`
  response. Rejection returns `approval_rejected` with HTTP 409.

The reviewer needs `review_approvals=True` and grants for the entry agent and
the pending tool on its agent. Unknown or cross-tenant run IDs return HTTP 404.
An already consumed checkpoint, stale decision, or mismatched runtime revision
returns HTTP 409. Approval requests share the chat admission limits.

Recovery starts from a saved approval boundary. Once a decision claims that
checkpoint, retrying the request cannot execute it again. If a timeout or
disconnect cancels execution after the claim, the runner settles the checkpoint
before returning. Investigate any side effects before starting new work.
See [Durable Approvals](approvals.md#cancellation).

Set `AGENTIC_CONTEXT_MAX_TOKENS` to opt the default HTTP runtime into the
[model request context budget](budget.md). Optionally set
`AGENTIC_CONTEXT_RESERVE_OUTPUT_TOKENS` (default `0`) to reduce the input
allowance. Invalid settings fail at app creation. The default counter estimates
tokens from UTF-8 bytes; the reservation is not a provider output cap. An input
that cannot fit is rejected before the affected model call: `/v1/chat` returns
HTTP 422 with `code: context_budget_exceeded`, and `/v1/chat/stream` ends with an
SSE `error` event carrying the same code. Custom runtime factories configure their
own budgets and do not read these environment variables.

### HTTP Capacity and Deadlines

Chat and the enabled knowledge and schedule routes share HTTP admission slots
per application instance. The health endpoint stays available while slots are
occupied. Knowledge and schedule routes require an authenticator.

| Environment variable | Default | Behavior |
| --- | ---: | --- |
| `AGENTIC_HTTP_MAX_BODY_BYTES` | 131072 | Reject a larger request body with `413 body_too_large`. |
| `AGENTIC_HTTP_MAX_KNOWLEDGE_BODY_BYTES` | 2700000 | Override the body limit for knowledge uploads and text creation or replacement; accommodates a 2,000,000-byte file encoded as base64 JSON. |
| `AGENTIC_HTTP_MAX_IN_FLIGHT` | 64 | Reject excess concurrent requests with `503 overloaded` and `Retry-After: 1`. |
| `AGENTIC_HTTP_BODY_TIMEOUT` | 15 | Return `408 body_timeout` if upload exceeds this many seconds. |
| `AGENTIC_HTTP_RUN_TIMEOUT` | 120 | Apply this many seconds independently to async authentication and each run. |

Run timeouts return `504 run_timeout` for JSON and one terminal `error` event
for SSE. SSE uses one deadline across all model events. The runtime is closed
before the slot is released. Timeout cancellation requires cooperative async
handlers. Configure proxy write timeouts for slow consumers and set separate
capacity limits for each worker process. Embedded deployments can inject
`ChatLimits` from `api.limits` into `create_app(limits=...)`.

The default Chat Completions adapter limits upstream response bodies to
`AGENT_MODEL_MAX_RESPONSE_BYTES` (8 MiB by default). For SSE, the limit covers
all bytes read through the terminal frame, including comments. Set
`AGENT_MODEL_TIMEOUT` to bound individual upstream socket operations.
When a run is canceled, a pending blocking socket read may continue until its
socket timeout. Size the run and socket timeouts together for the deployment.

## Run Locally

```sh
uv run --locked --no-dev --extra api python examples/chat.py
```
## Activity Stream and Run Status

Add `?events=activity` to `POST /v1/chat/stream` to receive activity events
alongside text deltas. Every event carries `run_id`.

| Event | Additional fields |
| --- | --- |
| `agent_updated`, `handoff_requested`, `handoff_completed` | `agent` |
| `tool_called` | `call_id`, `tool_name` |
| `tool_output` | `call_id` |
| `message_output_created` | None |
| `delta` | `turn`, `text` |
| `approval_requested` | `code: approval_required` |
| `completed` | `output`, `usage`, optional `context` and `estimated_cost_usd` |
| `error` | `code` |

Activity carries tool metadata only. A checkpoint-backed pause emits
`approval_requested` as the terminal event after the checkpoint is saved.
With authenticated checkpoints enabled, `GET /v1/runs/{run_id}` returns
`status` and `approval_required` within the caller's tenant and entry agent.
An authorized reviewer can fetch details at `/v1/runs/{run_id}/approval` and
post the same approval body to `/v1/runs/{run_id}/approval/stream` to resume
with activity events. Preflight errors return HTTP errors. Errors after the
stream starts arrive as `error` frames.

`context` describes the last model request, including the estimated input and
configured input limit when a context budget is installed. Use those values
for a budget indicator. JSON chat and approval responses support the same
`?events=activity` opt-in for context. To expose cost estimates, pass
`token_rates` to `create_app`, keyed by `(provider_name, model)` with `TokenRates`
values. The estimate covers observed model turns in the current HTTP invocation.
If an observed turn lacks a matching price or usage, the field is omitted.
Separate summary calls, nested subagent calls, and failed provider attempts
are outside this estimate.

New chat streams return `X-Run-ID` in the HTTP headers. Activity streams also
emit `run_started` once the run can accept control requests. Use that event's
`run_id` for steering or stopping the stream.

## Local API Server

`api.server:create_server` enables authenticated projects, sessions, approval
checkpoints, and artifact storage. Start it from the repository root with the
same model settings as the chat API. Set `AGENTIC_API_TOKEN` to a random secret
of at least 32 characters. `AGENTIC_API_HOME` defaults to `.agentic-data`.

```console
python -m uvicorn api.server:create_server --factory --env-file .env --host 127.0.0.1 --port 8000
```

Open `/docs` and authorize with the API token. The server provisions one local
operator. Custom factories can supply their own authenticator, runtime, and
storage services. JSON request and response contracts appear in `/openapi.json`.

| Workflow | HTTP contract |
| --- | --- |
| Projects and sessions | `GET/POST /v1/projects` and `GET/POST /v1/projects/{project_id}/sessions`. Pass `session_id` to either chat endpoint. Session listing accepts `archived=active\|archived\|all` (default `active`) and sorts by `updated_at`, newest first. |
| History and branching | `GET/DELETE /v1/sessions/{id}`, `GET /v1/sessions/{id}/versions`, and `POST /v1/sessions/{id}/branch` with `title` and `version`. |
| Rename or archive a conversation | `PATCH /v1/sessions/{id}` with `title` (1–200 characters after trimming) and/or `archived`. Send at least one field. Only the owner can patch it. Existing messages, runs, and versions are unchanged. |
| Rename or delete a project | `PATCH /v1/projects/{id}` with `title`, and `DELETE /v1/projects/{id}`. Deleting a project also removes its sessions, versions, and run links. |
| Conversation search | `POST /v1/sessions/search` with `query` and optional `limit` (1–50, default 20) and `offset` (default 0). |
| Step checkpoints | `GET /v1/sessions/{id}/runs/{run_id}/steps` and `POST .../steps/{turn}/branch` with `title`. Submit `mode: "continue"` and the new `session_id` to either chat endpoint to continue from that step. |
| Plan and execute | Submit `mode: "plan_only"` to receive `output.steps`. Edit the steps and submit them as `plan.steps` in execute mode. Planning skips tool discovery and does not commit session history. |
| Steering and stop | `POST /v1/runs/{id}/steer` with `input`, or `POST /v1/runs/{id}/stop`. Steering and stop take effect at safe execution boundaries. |
| Background tasks | `POST /v1/tasks` accepts a chat request. `GET /v1/tasks/{id}?after={revision}` waits for a change. Use `GET /v1/tasks` to list tasks and `POST /v1/tasks/{id}/cancel` to cancel a queued, running, or paused task. Resolve paused tasks through the run approval endpoints. |
| Scheduled tasks | `GET/POST /v1/schedules`, `PATCH/DELETE /v1/schedules/{id}`, `POST /v1/schedules/{id}/run` and `GET /v1/schedules/{id}/runs`. Each schedule stores a prompt, an optional model and a trigger (`once`, `interval`, `daily`, `weekly` or `monthly`). See [schedule time zones and polling](app-capabilities.md#scheduled-tasks). |
| Artifacts | A completed response includes artifact metadata when an `ArtifactStore` is configured. List via `GET /v1/runs/{run_id}/artifacts` and preview via `GET /v1/runs/{run_id}/artifacts/{artifact_id}`. |

Conversation search matches titles and plain-text user or assistant messages in
the latest saved version, across projects owned by the authenticated tenant
and subject. Matching is case-insensitive and literal; `%` and `_` are not
wildcards. Each hit carries session metadata, `project_title`, and the location
of the first matching message: `message_index` (the position in the saved
history) plus a short `excerpt` with surrounding context. Both are `null` when
only the title matched. Use `next_offset` from the response to request another
page, or stop when it is `null`. Results are newest-created first; concurrent
inserts or deletions can shift offsets.

Managed sessions and artifacts are scoped to a tenant and subject. For a managed
run, the same subject needs the approval grant to resume and commit the turn. If
the session version changed while approval was pending, resume returns `409
session_conflict`. A step branch copies model-turn history and records the active
agent. Direct continuation starts a new run from that history before the branch
has a completed turn. Register handoff agents in `checkpoint_agents` so they can
resume. External tool effects and ephemeral runtime state remain outside the
branch operation.

The bundled server configures `SQLiteTaskStore` and runs with one worker. It restores
task revisions, terminal results, and tasks with a live approval checkpoint on
startup. Interrupted work without a resumable approval shows `task_interrupted`
and requires a new submission. Active steering handles live in the process.

## Local Web Workspace

With Node.js 22.12 or later, build the workspace from the repository root.

```console
npm --prefix ./frontend ci
npm --prefix ./frontend run build
```

Start the server above, then visit `/` on port `8000`. On loopback the server
exposes `GET /v1/local-session` so the browser connects automatically with the
configured API token, shows every screen immediately, and persists the token in
`localStorage` across reloads. Other clients still need
`Authorization: Bearer <AGENTIC_API_TOKEN>`, and the token can be cleared with
the lock control. The server serves the compiled client and API from the same
origin. Model credentials stay on the server. Locking the workspace disables
automatic sign-in in that tab until you reconnect, including across reloads.

Workspace settings supply the model and working-directory hint for new chats.
An explicit model preference takes precedence over the chosen profile's model,
and unavailable models fall back to an available choice. The directory is
included in the message and does not change the server process's working
directory. Automatic approval from settings applies only to the first
foreground execution of a new chat; it does not apply to background tasks or
subsequent runs. Importing settings always resets the default to manual approval.
Use the conversation menu beside the title to rename the current conversation.
The new title is saved on the server and appears in history and search. The menu
is split into three blocks — a new chat action, the current conversation's
actions, and recent conversations that show the owning project and mark the open
one with a check. It behaves like a popover: Escape or a click outside closes it
and returns focus to the trigger, and the arrow keys move between items. Sidebar
rows also archive and restore conversations; archived chats leave the project
groups and collect in a dedicated 已归档 group, and the list can be regrouped by
project or by time bucket (今天 / 昨天 / 近 7 天 / 近 30 天 / 更早). The sidebar
footer renames or deletes the selected project, which removes its sessions,
versions and run links. Search hits carry the matching message index, so opening
one lands on that message with the keyword highlighted in the find bar.

Once an open chat holds five or more questions, the sidebar lists them under a
collapsible 本对话 block; picking one scrolls that message to the top and marks
it briefly. The block is folded away for short chats, and its open/closed state
persists in `agentic.sidebar.outline`.

The web client is a three-column workspace: a sidebar with search, projects,
chat history, scheduled tasks and capability screens (`#/schedules`,
`#/knowledge`, `#/artifacts`, `#/memory`, `#/skills`, `#/agents`); a
conversation column; and a collapsible run-details panel with usage, artifacts
and checkpoints. Model management is opened from Settings (`模型`), with `#/models`
kept as a direct route. The background task board (`#/tasks`) stays reachable
from the status bar, background submissions and schedule run history.

In the conversation column the client supports editable plans (`Plan`), queued
background runs, streaming output, steering and stopping, approval decisions,
and checkpoint branching. Persisted tool calls from the session history render
as expandable cards with arguments and results; during a live run the activity
stream only carries tool names and call identifiers, so arguments and outputs
appear once the run completes and the history is reloaded. The background task
board filters by status and can cancel queued, running or paused runs. Session
titles can be filtered locally, and artifacts preview text, JSON and images.
The branch endpoint takes an optional `before_message` index that must point to a
user message in the selected history version; the chat composer does not yet
expose message-level branching or file attachments.
Context limits and estimated costs appear when the runtime returns those fields.
The example has no tools by default. To enable server-owned skills, install
`.[api,skills]` and set `AGENTIC_SKILLS_DIR` to a local catalog directory and
`AGENTIC_SKILLS` to a comma-separated allowlist of names. For example, use
`examples/skills` and `release-notes`. Each name resolves to `<name>/SKILL.md`.
Restart the example after changing the catalog. The authenticated agent can load
registered instructions through `load_skill` when relevant to the conversation.

The workspace scans plugins from `AGENTIC_PLUGINS_DIR` (default: `plugins`
inside `AGENTIC_API_HOME`). Rescanning makes newly discovered, enabled skills
available to subsequent default-runtime chats without restarting the server.
Reading skill details requires the `load_skill` grant. Skill toggles, plugin
management, and MCP server management, probing, and tool calls require the
workspace operator. Built-in tool calls also honor their direct-call allowlist
and the caller's tool grants. When changing an authenticated MCP server URL,
send fresh `headers` or explicitly send `{}` to remove the old headers.

The composer exposes model, permission, working-directory, file and voice
controls. The local workspace seeds its model catalog from `AGENT_MODEL_MODEL`
and the optional comma-separated `AGENT_MODEL_ALTERNATIVES`. `GET /v1/models`
lists enabled models. A chat request's `model` uses that model's configured
endpoint, credentials, and parameters; unknown or disabled names return
`422 model_unavailable`. Changing a model's endpoint requires supplying an API
key again. Custom runtime factories retain control over their own transport.

The shared configuration and model management endpoints are restricted to the
workspace operator. When embedding these stores in `create_app`, designate an
operator using `workspace_operator=(tenant_id, subject)`. The authenticated
model-name list remains available to chat users. For the `files` configuration,
`default_backend` accepts `local` or `server`; absent or invalid legacy settings
use the default backend.

Permission mode selects between per-call approval
cards and automatic approval of pending tool requests. The working directory
and text attachments (up to 64 KB per file and 12000 characters in total) are
serialized into the message input sent to the agent. Voice input uses the
browser Web Speech API when available.

For frontend development run `npm --prefix ./frontend run dev` alongside the
example API on port `8000` and open the Vite URL (`http://127.0.0.1:5173/`). Run
`npm test` from `frontend/` after building and installing Playwright Chromium.

## Model Provider Configuration

`ModelStore` persists one row per route and stores the credential encrypted at
rest. `name` is the route used by clients; `model` is sent to the provider. On
creation, `model` defaults to `name` and `provider` defaults to `chat_completions`.
On the first connection, older databases get the missing columns and existing
routes keep their original names and provider model identifiers.

```http
POST /v1/models
Content-Type: application/json

{
  "name": "claude",
  "model": "claude-sonnet-4-5",
  "base_url": "https://api.anthropic.test/v1",
  "api_key": "...",
  "provider": "anthropic",
  "params": {"max_tokens": 4096},
  "is_default": false
}
```

`GET /v1/models` keeps returning `{name, default}`. `GET /v1/models/details` adds
`model`, `provider`, and `capabilities` for the management screen. On update,
omitted `model` and `provider` values are preserved. Change `model` without
changing `name` to keep existing client selections working. Environment seeding
initially sets both names to the same value.

The service validates parameters against the selected protocol and rejects
invalid configurations with `422` without updating the saved model.

## Workspace Files and Git

`WorkspaceFiles` exposes a read-only view of one server directory so the
inspector can browse files and inspect pending Git changes. The root is
`AGENTIC_WORKSPACE_ROOT`, or `<server state>/workspace_files` when unset. It is
not the per-run `workdir`; runs keep writing wherever their tools point.
Only the configured workspace operator can use these endpoints. Custom app
factories must set both `authenticate` and `workspace_operator` when enabling
`workspace_files`.

```http
GET /v1/workspace/tree?path=notes
GET /v1/workspace/file?path=notes/todo.txt
GET /v1/workspace/git/status
GET /v1/workspace/git/diff?path=README.md&scope=unstaged
```

`tree` lists one directory level, directories first, hides `.git`, and stops at
400 entries with `truncated=true`. `file` returns `media: "text"` plus the
decoded body, or `media: "binary"`; reads clip at 200 KB. `scope` is `all`
(`git diff HEAD`), `staged` (`--cached`), or `unstaged` (worktree); a single
untracked file renders as an all-additions diff and diffs clip at 200 KB.

Every path goes through the same guard: no `..` or backslash segments, and the
resolved target must stay under the root, so `invalid_path`, `not_a_file`, and
`not_a_directory` return `400`, while missing paths return `404`. Errors use
`{"code": ...}`. `is_repo` is only true when the root itself is the repository
toplevel, so a root nested inside another checkout does not leak its history.
