# agentic-python

- `src/agentic`: agent framework, imported as `agentic`.
- `src/api`: optional FastAPI service for JSON and SSE chat.
- `frontend`: React and TypeScript workspace for the local FastAPI service.

See the [documentation quickstart](docs/index.md) for runnable examples, or
build the site with `uv run --locked --no-dev --group docs mkdocs build --strict`.

## Run the HTTP Service

For authenticated conversations, plans, background tasks, and artifact previews,
see the [local web workspace](docs/http.md#local-web-workspace).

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
tenant mode below and terminate TLS and enforce request size and rate limits
at the gateway.

Set `AGENTIC_CONTEXT_MAX_TOKENS` to opt the default HTTP runtime into the
[model request context budget](#model-request-context-budget). Optionally set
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

## Tenant Access

Configure authentication explicitly in a server-owned app factory. For example:

```python
import os

from agentic.tenancy import TenantPrincipal
from api.auth import BearerTokens
from api.main import create_app

app = create_app(authenticate=BearerTokens({
    os.environ["CHAT_BEARER_TOKEN"]: TenantPrincipal("acme", "operator", {"chat": ()}),
}))
```

- Provision random tokens (for example, `secrets.token_urlsafe(32)`) separately
  from provider credentials. Pass them in `Authorization: Bearer <token>`.
  Replace `BearerTokens` with a trusted sync or async identity resolver for
  token expiry, rotation, revocation, or external identity integration. The
  resolver must validate credentials and return a server-owned principal or
  `None`; request fields and tenant headers are never credentials.
- Both chat routes return HTTP 401 for missing or invalid credentials, 403
  for a missing entry-agent grant, and 503 if the resolver fails. These checks
  precede SSE response headers. `/health` remains public. Tool denials during
  an established stream are terminal SSE `error` events.
- The `agents` map is an exact allowlist by agent and tool name. An empty
  tool list grants only model access. Root, handoff, and subagent execution all
  require grants; tool grants apply at schema exposure and invocation, in
  addition to ordinary tool authorization and approvals. Use unique names in
  each trusted agent catalog, and the standard Runner in protected deployments.
- A `tenant_runtime_factory(principal)` can choose server-owned resources. In
  Python integrations, bind verified identities with `tenant_scope(principal)`
  across the run and stream lifetime. For history, create a `TenantSession`
  inside that scope, for example `TenantSession(chat_id, lambda key:
  SQLiteSession(key, db_path))`. The factory must honor the supplied storage
  key. Sessions with the same logical ID in different tenants are separate.
- SQLite checkpoints are tenant-scoped by logical run ID. An authenticated
  tenant reviewer (`review_approvals=True`) may inspect and decide that
  tenant's approvals. Runner checks the reviewer's agent and tool grants
  against the restored run before approving execution; keep the database
  private. The HTTP approval endpoints are enabled with `checkpoint_store`.
  Approvals tied to a managed workspace session are scoped to its owning subject.
- For protected Temporal, expose only `TenantTemporalRuns` through your
  authenticated application. Configure its queue and revision server-side and
  a matching dedicated Worker with `resolve_principal(tenant_id, subject)`.
  Call `start`, `pending_approval`, `decide`, and `result` under a verified
  tenant scope. The Worker reloads the initiator's grants at every activity
  and checks the reviewer again at resume. Keep raw Temporal RPC access,
  history, task queues, and worker credentials private to trusted services.
- This is an application boundary, not isolation from Python code or remote
  services. Plugins, executors, tool implementations, databases, MCP and A2A
  clients are trusted deployment code; provision their credentials and storage
  separately where the service requires tenant-specific access.

Set `AGENTIC_LIVE_MODEL=1` and run `python -m pytest tests/test_api.py -k live_model`
with the API and development dependencies installed to verify authenticated JSON
and SSE against the model configured in `.env`. This sends a test prompt to the
real provider; the ordinary suite does not require provider credentials.

## Local Long-Term Memory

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

## Docker Workspaces

Install `.[docker]`, start a Linux Docker Engine (including Docker Desktop in
Linux container mode), and preload a trusted `python:3.12-alpine` image or
configure a preloaded equivalent with `/bin/sleep`, `/bin/sh`, and
`/usr/local/bin/python3`. The adapter never pulls an image implicitly.

```python
from agentic.sandbox import DockerSandbox, WorkspaceToolProvider

async with DockerSandbox() as sandbox:
    await sandbox.write_text("notes/task.txt", "Example input")
    result = await sandbox.execute("wc -c < notes/task.txt")
    if result.returncode:
        raise RuntimeError(result.output)
    tools = WorkspaceToolProvider(sandbox)  # Pass in Agent(..., tool_sets=[tools]).
```

- Each session has an independent ephemeral workspace. Containers run without
  networking, host mounts, added capabilities, or root privileges, with a
  read-only root filesystem and bounded CPU, memory, process count and workspace.
  File APIs accept relative POSIX paths, do not follow symlinks, and handle
  regular UTF-8 files up to 64 KiB. Workspace contents are lost on exit. When
  entering the context under `tenant_scope`, keep that scope active through
  cleanup; other tenants cannot use or close the same session object.
- Timeout, cancellation during execution, or command output overflow removes
  the entire container rather than attempting to reuse an uncertain session.
  The tool provider exposes file reads and optional approval-gated writes, not
  a shell tool. `LocalSandbox` remains a trusted host workspace, not isolation.
- Use trusted images and a private daemon. Docker daemon access is privileged;
  container isolation is not a fleet or multi-tenant hosting policy. If the
  daemon becomes unreachable, reconcile containers labeled
  `org.agentic-framework.sandbox=ephemeral` before retrying.
- Set `AGENTIC_TEST_DOCKER_IMAGE` to the local image name and run
  `python -m pytest integration_tests/test_live_docker_sandbox.py` for real Engine tests. The
  other declared sandbox extras are not enabled by this adapter.

## Stream an Agent Run

Use `Runner.run_streamed(agent, input)` or `runtime.run_streamed(input)`. The
run starts when you consume its events. Exhaust the iterator to read `.final`,
or exit the async context to stop early. Model and tool failures propagate from
the iterator. An early exit does not undo tools that already ran.

```python
from agentic import ModelTextDelta, RawResponsesStreamEvent, Runner

async with Runner.run_streamed(agent, 'Summarize the report') as run:
    async for event in run.stream_events():
        if isinstance(event, RawResponsesStreamEvent) and isinstance(event.data, ModelTextDelta):
            print(event.data.text, end='', flush=True)
    result = run.final
```

- `ChatCompletionsHTTPModel` reads vendor SSE without an SDK. It requires a
  complete `stop` or `tool_calls` finish and a `[DONE]` event. It assembles tool
  calls before execution and accounts for the endpoint's reported token usage.
  Both response modes expose `cached_input_tokens` and `reasoning_output_tokens`
  when the endpoint reports them. Run usage (including JSON and SSE results) sums
  each field only across requests that report it. A missing or null detail is not
  counted; an explicit zero is retained. These are subsets of `input_tokens`
  and `output_tokens`, respectively, and do not increase the token budget charge.
  Model spans record nonzero details as `gen_ai.usage.cache_read.input_tokens`
  and `gen_ai.usage.reasoning.output_tokens`; token metrics still record totals only.
  Set `extra_body={'stream_options': {'include_usage': False}}` if the endpoint
  does not support streaming usage. An in-flight blocking read can finish in
  the background after cancellation, subject to the socket timeout.
- Custom streaming models yield `ModelTextDelta` events and one terminal
  `ModelResponse`. `generate()`-only models still emit live semantic events
  such as tool calls, results, handoffs, and the final message; they do not
  synthesize text deltas. Native streaming requests are not automatically
  retried. Tool execution and approval retain the ordinary runner behavior.
- Deltas are provisional and identified by turn. The runner withholds them
  when output guardrails, run policies, or a structured output codec are set.
  Use `.final.final_output` for the accepted output, and `.final.state` to
  check for a pending approval. The same checkpoint options work when resuming.

## Tool Scheduling

For on-demand procedure loading through the tool registry, see [Local Agent Skills](docs/skills.md).

Tools run in model order by default. Set `max_parallel_tools=3` on `run()` or
`run_streamed()` only when tools, the executor, and their shared context are
safe to use concurrently. The runner authorizes the whole eligible batch
before invoking tools, overlaps async calls up to the limit, and records
outputs in model order. Batches with approvals, unknown tools, custom tool
access, and approval resumes stay sequential. An unhandled failure cancels
in-flight siblings; effects of tools that already ran cannot be rolled back.

`max_identical_tool_batches` defaults to three. A fourth consecutive batch
with the same tool names and arguments raises `ToolLoopError` before execution,
regardless of call IDs or order. Set it to `None` for intentional polling.

## Isolated Subagents

Use `Agent.as_tool()` when the parent should delegate a task and continue the
same conversation. Use a handoff when the other agent should take over the
conversation instead.

```python
from agentic import Agent, Runner, TokenBudget

reviewer = Agent('reviewer', instructions='Review only the supplied text.', model=model)
supervisor = Agent('supervisor', model=model, tools=[reviewer.as_tool(
    'review_text', 'Delegate a focused text review', max_turns=3,
    token_budget=TokenBudget(max_total=4_000),
)])
result = await Runner.run(supervisor, 'Have the reviewer check this draft: ...')
```

- A child receives an explicit `task` argument and starts with a new run ID,
  empty history and shared state, and no inherited session, context, or
  permissions. Use `context_factory` for a fresh, explicitly scoped child
  context. Configure the child's own model, tools, and guardrails. This is
  runtime isolation, not a sandbox for trusted Python components or models.
- Only the child's final JSON-compatible output goes back into parent
  history. Child model usage counts against both child and ancestor token
  budgets, including usage incurred before a child fails. Parent tool-call
  counts remain local. Set `max_depth` to limit nested delegation; a child
  cannot increase a limit inherited from its parent branch.
- The delegation tool can require parent approval or permissions. An
  internal child approval fails closed with `SubagentApprovalRequired`; it is
  not resumable through the parent. The runner does not retry an entire
  child run, and cancelling it cannot undo completed tool effects.

## Conversation History Compaction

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

## Model Request Context Budget

Set an opt-in context limit on `Runner.run`, `Runner.run_streamed`, or an
`AgentRuntime` via `RuntimeComponents`. Set a separate limit for an isolated
child with `Agent.as_tool(context_budget=...)`.

```python
from agentic import ContextBudget, Runner

budget = ContextBudget(max_tokens=16_000, reserve_output_tokens=2_000)
result = await Runner.run(agent, "Review the latest findings", context_budget=budget)
```

The budget counts the final model input, including instructions, visible tool
schemas, tool calls, and output-repair messages. When it overflows, the runner
tries replacing large tool outputs with JSON omission markers and removing older
exchanges. It keeps the latest exchange, system and injected memory messages,
and the IDs of retained tool calls and replies. Only the model-facing request is
trimmed; stored messages and emitted tool results remain intact. A request that
still cannot fit raises `ContextBudgetExceeded` without calling the model.

The default counter estimates one token per UTF-8 byte of a JSON projection;
it is deliberately coarse and not a provider limit guarantee. For model-specific
counting, pass a synchronous `count_tokens(model, messages, tools, *, system)`
callable returning a non-negative integer. It may be called repeatedly and should
not mutate its inputs. `reserve_output_tokens` reduces the input allowance; set
the provider's output cap separately. `TokenBudget` remains the separate limit
on reported usage across the run.

## Native Structured Output

Use `JsonOutput(Answer, native=True)` on an agent, a run, or an `OutputPlugin`
when the model endpoint supports strict Chat Completions JSON Schema:

```python
from pydantic import BaseModel

from agentic import Agent, ChatCompletionsHTTPModel, JsonOutput, Runner

class Answer(BaseModel):
    total: int
    note: str | None  # Required field; null is allowed.

model = ChatCompletionsHTTPModel.from_env()
agent = Agent("calculator", model=model, output_codec=JsonOutput(Answer, native=True))
result = await Runner.run(agent, "What is 2 + 2?")
assert result.final_output.total == 4
```

Both normal and streamed requests send `response_format`. Tool turns still
work on endpoints that support tools with JSON Schema, and final answers are
validated locally before release. Invalid answers follow the existing repair
limit; explicit model refusals are not treated as malformed JSON. Root outputs
must be objects with required fields; open maps, defaulted fields, and tuples
are not supported in native mode. Endpoints may impose further restrictions.
Use the default `JsonOutput(Answer)` for models without native support; the
framework does not silently retry in prompt-only mode. Custom model adapters
can implement `agentic.models.StructuredOutputModel`.

## GenAI Telemetry

Install `.[otel]` for the OpenTelemetry SDK. Attach `OTelProcessor` to a
`Tracer` and opt in with `TracingPlugin` (or pass `tracer` and `tracing_config`
directly to the runner). Configure SDK providers and exporters in your application.

```python
from opentelemetry import metrics, trace
from agentic import AgentRuntime, OTelProcessor, Tracer, TracingPlugin

processor = OTelProcessor(trace.get_tracer("my-agent"), meter=metrics.get_meter("my-agent"))
plugin = TracingPlugin(Tracer([processor]), {"include_model_spans": True})
async with AgentRuntime(agent, plugins=[plugin]) as runtime:
    result = await runtime.run("Summarize the findings")
```

Model spans cover ordinary and streaming calls, with one span per model attempt
in the retry policy. They include available request and response identifiers,
finish reasons, and reported token counts. A meter adds operation duration and
input/output token histograms; it does not infer billing costs. Set
`AGENT_MODEL_PROVIDER_NAME` when the provider is known: the Chat Completions
protocol alone does not identify the provider. Prompts, response text, tool
arguments and credentials are excluded. With model spans enabled, failed turn
and model spans record the exception type instead of its message.

## Local Regression Benchmark

```sh
python -m agentic.testing.benchmark
python -m agentic.testing.benchmark --provider --env-file .env
```

The first command uses scripted model responses and needs no credentials. The
second uses the Chat Completions endpoint configured by `AGENT_MODEL_*`, sends
only synthetic fixture data, and needs `.[api]` for `--env-file`. Credentials
already present in the process environment take precedence. Do not use the
scripted run to compare model quality.

The versioned suite checks one-document retrieval, ordered multi-document
retrieval, and an approval-gated write to a temporary file. Each task needs
the right answer, observable tool evidence, and the expected tool trajectory.
Writing the wrong bytes fails even when the trajectory score passes. The suite
exposes no shell or network tools and can only access its disposable artifact
directory.
This is a project-specific regression suite, not a public benchmark score.

The command prints a JSON report with per-case scores and token usage reported
by the model. It exits nonzero for any execution error or when the pass rate
falls below `--min-pass-rate` (default `1.0`). Prompts, answers, provider errors,
and credentials are omitted. The offline run is also covered by pytest.

## Deterministic Trajectory Evaluation

Use `ResultPlugin` to collect execution events and `TrajectoryEvaluator` to
score required steps in order and reject forbidden steps.

```python
from agentic import (
    AgentRuntime, EvaluationCase, EvaluationRunner, ExactMatchEvaluator,
    ResultPlugin, TrajectoryEvaluator, TrajectoryStep,
)

trajectory = TrajectoryEvaluator(
    required=(TrajectoryStep("tool", "lookup"), TrajectoryStep("handoff", "reviewer")),
    forbidden=(TrajectoryStep("tool", "publish"),),
)
suite = EvaluationRunner([ExactMatchEvaluator(), trajectory])
async with AgentRuntime(agent, plugins=[ResultPlugin()]) as runtime:
    report = await suite.run(runtime, [EvaluationCase("review", "Review the record", "approved")])
report.require()
```

Extra steps are allowed unless forbidden. Repeated requirements need separate
events. Tool steps measure call attempts in dispatch order, including parallel
batches, and handoff steps measure completed transfers. Use a separate evaluator
for tool outputs or side effects. Missing event collection produces an
evaluation error. When using `EvaluationPlugin`, place it before `ResultPlugin`.
For an approval flow, concatenate each invocation's events in run order and
score the final result, as the local benchmark does.

## Model-Judged Evaluation

Use a separate model and a trusted, task-specific rubric. A model judge returns
a score between 0 and 1 and a rationale. Mix it with deterministic evaluators
when exact checks are available.

```python
from agentic import EvaluationCase, EvaluationRunner, LLMJudgeEvaluator

judge = LLMJudgeEvaluator(judge_model, "Award 1 only if the answer states the correct total.")
suite = EvaluationRunner([judge], threshold=0.8)
report = await suite.run(agent, [EvaluationCase("total", "What is 2 + 2?", "4")])
report.require(min_pass_rate=0.95)  # Raises on errors, an empty suite, or a low pass rate.
```

Read scores in `report.metrics` and rationales in `result.judgments[judge.name]`
for each result in `report.results`. Malformed verdicts, timeouts, and judge
errors fail the case without discarding scores from other evaluators. To grade
inside `AgentRuntime`, add `EvaluationPlugin(suite)` and pass `evaluation_case`.

By default the judge receives only the task, candidate answer, and optional
reference. For trajectory grading, enable `ResultPlugin()` and pass an `evidence`
callback to the judge, for example
`lambda result: [e.item.data.name for e in result.events if e.name == "tool_called"]`.
When using both plugins, put `EvaluationPlugin` first so it can see the collected
events. Send only evidence approved for the judge provider. Set the provider's
output cap, and calibrate the rubric on known passing and failing cases before
making the gate mandatory. Model judgments are not a security boundary.

## Remote MCP Tools

Install the optional SDK with `pip install -e ".[mcp]"`. Connect to a trusted
Streamable HTTP endpoint from server-side configuration and scope the tools
the agent can use:

```python
from agentic import AgentRuntime, MCPToolProvider, ToolPlugin, streamable_http_mcp_client

async with streamable_http_mcp_client(
    mcp_url,
    headers={'Authorization': f'Bearer {mcp_token}'},
    allowed_tools={'lookup_order'},
) as client:
    async with AgentRuntime(agent, plugins=[ToolPlugin(MCPToolProvider(client))]) as runtime:
        result = await runtime.run('Look up order 123')
```

- Keep agent runs inside the connection context. The SDK negotiates the
  protocol, handles JSON/SSE responses, and manages the HTTP session. The
  adapter follows tool-list cursors up to `max_pages` and validates model
  arguments against each advertised schema before dispatch.
- Successful results preserve JSON `content` and `structuredContent` when
  present. Remote tool error results raise `MCPRemoteToolError`; the runner's
  `tool_error_handler` can replace them with model-visible text. The adapter
  does not retry tool calls. Configure HTTPS and credentials outside prompts;
  the headers example uses a pre-issued token, not an interactive OAuth flow.
- An allowlist limits discovery and execution, not the remote tool's side
  effects. Do not let model or user input choose the endpoint or credentials.
  Treat tool descriptions and outputs from the endpoint as untrusted data.

## A2A 1.0 Delegation

Install `pip install -e ".[a2a]"`. Use an application-configured RPC URL and
keep the connection open while calling the peer or running an agent:

```python
from agentic import A2ARegistry, A2AToolProvider, AgentRuntime, ToolPlugin, connect_a2a

async with connect_a2a(
    rpc_url, headers={'Authorization': f'Bearer {peer_token}'}, verify_card=verify_peer_card
) as peer:
    provider = A2AToolProvider(
        A2ARegistry().register(peer.as_agent('delegate')), needs_approval=True
    )
    async with AgentRuntime(agent, plugins=[ToolPlugin(provider)]) as runtime:
        result = await runtime.run('Delegate this task')
```

- The client discovers `/.well-known/agent-card.json` without sending RPC
  credentials. It requires the card to advertise the configured 1.0 JSON-RPC
  URL, does not follow redirects, and requires HTTPS except on loopback.
  For JWS verification, pass the SDK's `create_signature_verifier` configured
  with pinned keys and algorithms; do not fetch keys from a peer-supplied `jku`.
  Without a verifier, discovery does not authenticate card signatures.
- Direct callers can send or continue text messages, read/list/cancel tasks,
  send and subscribe over SSE, fetch the extended card, and manage push
  configurations for allowlisted HTTPS callback URLs. Use SDK request types
  for pagination, and close a partially consumed stream with `contextlib.aclosing`.
  Only text delegation is exposed to the model through `A2AToolProvider`.
- Persist the peer's returned task and context IDs for continuations. The
  client does not retry mutations, receive push callbacks, or interpret peer
  auth challenges. A transport error or local cancellation does not imply
  remote work stopped. Existing `A2AAgent` transports retain their legacy wire format.

## Durable Tool Approvals

Pass a file-backed `SQLiteRunCheckpointStore` and a unique, server-generated `run_id`
to `Runner.run` (or `AgentRuntime.run`). The store commits a paused run before the
runner returns it. After a restart, rebuild the original agent and runtime options,
and reopen the same database:

```python
from agentic import ApprovalDecision, Runner, SQLiteRunCheckpointStore

store = SQLiteRunCheckpointStore('runs.sqlite3', revision='support-v1')
await Runner.run(agent, 'Start the task', run_id=run_id, checkpoint_store=store)

# In a later process, look up the server-owned checkpoint before accepting a decision.
checkpoint = await store.get(run_id)
if checkpoint is not None and checkpoint.pending_approval is not None:
    request = checkpoint.pending_approval
    # After authenticating and authorizing the reviewer and displaying the request:
    result = await Runner.run(
        agent, ApprovalDecision(request.id, approved=True),
        run_id=run_id, checkpoint_store=store,
    )
```

- Bump `revision` when agent, model, tool, or policy definitions become incompatible. If
  an approval paused after a handoff, supply server-owned target agents by unique name
  through `checkpoint_agents`, and still pass the original root agent. Reattach any
  external context, session, and runtime options on each call.
- A checkpoint stores the conversation, remaining tools, approval IDs, usage, and shared
  state. Message payloads and shared state must be JSON-compatible. Live context, plugin
  objects, trace events, and terminal output are not stored. Keep the database private:
  snapshots can contain prompts, tool arguments, and tool outputs. Authorize access per
  run; a run ID is not an authentication token.
- Duplicate decisions cannot consume the same checkpoint twice. Recovery is at saved
  approval boundaries: tools whose replies are in that snapshot are not replayed. A
  `running` row can mean active execution or interruption mid-step; it is never reclaimed
  automatically. Reconcile external side effects before retrying in a new run. Failures
  or rejections after a claim are terminal (`failed`). Keep terminal rows while old
  requests may still arrive, and never reuse a run ID.
- For server-managed approval timers and a worker that can restart while waiting,
  use the optional Temporal workflow below instead of SQLite checkpoints.

## Temporal Approval Workflows

Install `.[temporal]` and connect to a Temporal server. Register both the workflow
and its activity on a task queue owned by your application. `make_runtime(name)`
must return a fresh `AgentRuntime` for a configured agent; workflow callers supply
the name and JSON input, not executable code or tool configuration.

```python
from temporalio.client import Client
from agentic.temporal import TemporalRunActivities, create_worker

client = await Client.connect("localhost:7233")
activities = TemporalRunActivities(make_runtime, revision="v1")
worker = create_worker(client, task_queue="agents", activities=activities)
await worker.run()  # Run this on the worker process.
```

From an authorized client, start with
`await start_run(client, TemporalRunInput("support", "v1", "Resolve ticket 42"), run_id=run_id, task_queue="agents")`.
Query `await handle.query(TemporalAgentWorkflow.pending_approval)`, then submit
`await handle.execute_update(TemporalAgentWorkflow.decide, ApprovalDecision(request.id, True))`.
Use the same Temporal update ID only when retrying the same decision. Await
`handle.result()` for the output, usage, or `approval_timed_out` status. Configure
the timeout per approval and per activity on `TemporalRunInput`. Supply saved
handoff agents via the worker's `checkpoint_agents` and use revision-specific
task queues for incompatible deployments. A rejected tool approval fails the
workflow, as it does for a local Runner invocation.

Temporal records approval checkpoints and decisions in workflow history. Treat
that history as sensitive: it contains JSON conversation state and tool data;
restrict Temporal API access and configure a data converter with encryption when
required. Authenticate reviewers in the calling application. Activities are not
retried because an interrupted segment may already have executed external work.
Only completed activity results and approval waits are replayed. An interrupted
activity fails the workflow; reconcile any side effects before starting a new run.

Run the Temporal integration tests with `AGENTIC_TEST_TEMPORAL_ADDRESS` set to
a local development server, or `AGENTIC_TEST_TEMPORAL_SERVER` set to the path of
the Temporal test-server executable.
