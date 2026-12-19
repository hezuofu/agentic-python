# Run the HTTP Service

Install with `pip install -e ".[api]"`. Configure the Chat Completions endpoint,
model and key in `.env` using `.env.example` as a reference, then run:

```sh
python -m uvicorn api.main:create_app --factory --env-file .env --host 127.0.0.1 --port 8000
```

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

Both chat routes share the following limits per application instance. The
health endpoint stays available while all chat slots are occupied.

| Environment variable | Default | Behavior |
| --- | ---: | --- |
| `AGENTIC_HTTP_MAX_BODY_BYTES` | 131072 | Reject a larger request body with `413 body_too_large`. |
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

## Local Workspace API

The example factory enables authenticated projects, sessions, approval checkpoints,
and artifact storage. Start it from the repository root with the same model settings
as the chat API. Set `AGENTIC_WORKSPACE_TOKEN` to a random secret of at least 32
characters. `AGENTIC_WORKSPACE_HOME` defaults to `.agentic-workspace`.

```console
python -m uvicorn examples.workspace_app:create_workspace --factory --env-file .env --host 127.0.0.1 --port 8000
```

Open `/docs` and authorize with the workspace token. The example provisions one
local operator. Custom factories can supply their own authenticator, runtime, and
storage services. JSON request and response contracts appear in `/openapi.json`.

| Workflow | HTTP contract |
| --- | --- |
| Projects and sessions | `GET/POST /v1/projects` and `GET/POST /v1/projects/{project_id}/sessions`. Pass `session_id` to either chat endpoint. |
| History and branching | `GET/DELETE /v1/sessions/{id}`, `GET /v1/sessions/{id}/versions`, and `POST /v1/sessions/{id}/branch` with `title` and `version`. |
| Step checkpoints | `GET /v1/sessions/{id}/runs/{run_id}/steps` and `POST .../steps/{turn}/branch` with `title`. Submit `mode: "continue"` and the new `session_id` to either chat endpoint to continue from that step. |
| Plan and execute | Submit `mode: "plan_only"` to receive `output.steps`. Edit the steps and submit them as `plan.steps` in execute mode. Planning skips tool discovery and does not commit session history. |
| Steering and stop | `POST /v1/runs/{id}/steer` with `input`, or `POST /v1/runs/{id}/stop`. Steering and stop take effect at safe execution boundaries. |
| Background tasks | `POST /v1/tasks` accepts a chat request. `GET /v1/tasks/{id}?after={revision}` waits for a change. Use `GET /v1/tasks` to list tasks and `POST /v1/tasks/{id}/cancel` to cancel a queued, running, or paused task. Resolve paused tasks through the run approval endpoints. |
| Artifacts | A completed response includes artifact metadata when an `ArtifactStore` is configured. List via `GET /v1/runs/{run_id}/artifacts` and preview via `GET /v1/runs/{run_id}/artifacts/{artifact_id}`. |

Managed sessions and artifacts are scoped to a tenant and subject. For a managed
run, the same subject needs the approval grant to resume and commit the turn. If
the session version changed while approval was pending, resume returns `409
session_conflict`. A step branch copies model-turn history and records the active
agent. Direct continuation starts a new run from that history before the branch
has a completed turn. Register handoff agents in `checkpoint_agents` so they can
resume. External tool effects and ephemeral runtime state remain outside the
branch operation.

The example configures `SQLiteTaskStore` and runs with one worker. It restores
task revisions, terminal results, and tasks with a live approval checkpoint on
startup. Interrupted work without a resumable approval shows `task_interrupted`
and requires a new submission. Active steering handles live in the process.

## Local Web Workspace

With Node.js 22.12 or later, build the workspace from the repository root.

```console
npm --prefix ./frontend ci
npm --prefix ./frontend run build
```

Start the authenticated example factory above, then visit `/` on port `8000`.
Start a chat from the input field and enter `AGENTIC_WORKSPACE_TOKEN` when prompted.
The factory serves the compiled
client and API from the same origin. The browser keeps the workspace token in
memory and requests it again after a reload. Model credentials stay on the server.

The client supports project and session navigation, editable plans, live tool
activity, approval decisions, task status and cancellation, checkpoint branching,
and authenticated artifact previews. Session titles can be filtered locally.
Context limits and estimated costs appear when the runtime returns those fields.
The default factory has no tools. Inject an approved runtime to use tool review.

For frontend development run `npm --prefix ./frontend run dev` alongside the
example API on port `8000` and open the Vite `/workspace/` URL. Run
`npm test` from `frontend/` after building and installing Playwright Chromium.
