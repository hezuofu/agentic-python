# Durable Tool Approvals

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
  use the optional [Temporal workflow](temporal.md) instead of SQLite checkpoints.

## Cancellation

If a run is cancelled after it acquires its checkpoint, the runner records
`cancelled` before propagating cancellation. A terminal write already in
progress settles first, so a saved `paused` checkpoint remains available for
review. Cancelled runs have no pending approval. An abrupt process exit can
still leave a checkpoint marked `running`; reconcile side effects before
starting a new run.

## Execution Attempts

An approval authorizes one execution attempt. The runner bypasses automatic
tool retries after approval, including tool-specific retry policies. Tool
timeouts and configured error handling still apply. Any subsequent invocation
of the approval-gated tool requires a fresh approval.

## Run Locally

```sh
uv run --locked --no-dev python examples/approval.py
```
