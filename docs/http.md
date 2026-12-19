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
history across requests, stream replay, or approval endpoint. The default
runtime registers no tools. Embedded deployments can supply a factory that
creates a fresh `AgentRuntime` per request. Disconnecting a stream cancels
its run but cannot reverse completed side effects. The default service is
unauthenticated; keep it on loopback. For shared deployments, configure the
[tenant mode](tenancy.md) and terminate TLS and enforce request size and rate limits
at the gateway.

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
