# Isolated Subagents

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

## Parallel Tasks

Use `ParallelAgents` when the application knows which independent tasks to
dispatch. Each `AgentTask` has a unique key, explicit input, and optional
token and context budgets. Results are keyed by task in submission order.
The concurrency limit applies per batch. Use separate agent instances if
their models or tools maintain mutable state that cannot be shared safely.

```python
results = await ParallelAgents(max_concurrency=2).run([
    AgentTask("clarity", clarity_reviewer, draft),
    AgentTask("accuracy", accuracy_reviewer, draft),
])
```

The runner checks tenant agent grants before dispatch. If a branch fails,
pauses for approval, or is cancelled, the batch cancels and joins active
siblings before propagating the error. Completed side effects remain in place.

Declare `depends_on=("clarity", "accuracy")` on a task to run it after both
reviews succeed. Dependencies can appear anywhere in the batch. Each dependent
agent receives one JSON input with `task` and `dependencies` fields. The latter
contains the final outputs of its direct dependencies keyed by task name.
Independent tasks receive their original text. Unknown keys and cycles are
rejected before execution. A failed dependency prevents its downstream tasks
from starting.

### Collect Task Outcomes

Use `await ParallelAgents(2).run_with_outcomes(tasks)` to let independent
branches finish after a branch fails. The result maps task keys to
`AgentTaskOutcome` objects in submission order.

- `succeeded` carries the task's final `output`.
- `failed` carries the exception class name as `error_type`. A child pause
  reports `SubagentApprovalRequired` and leaves the pending tool unexecuted.
- `blocked` lists the direct dependencies that did not succeed in `blocked_by`.

Graph validation and tenant preflight errors still abort the batch. Caller
cancellation cancels active tasks and propagates after their cleanup.

## Background Task Graphs

Own a `BackgroundAgentRuns` instance with `async with` on the application's
event loop. Call `start(tasks)` to submit a task graph and receive a handle.
The application can continue other work and later collect the same structured
outcomes as `ParallelAgents.run_with_outcomes()` with `await handle.wait()`.

```python
async with BackgroundAgentRuns(max_batches=2, max_concurrency=3) as executor:
    review = executor.start([AgentTask("review", reviewer, draft)])
    outcomes = await review.wait()
```

`max_batches` limits unfinished graphs. A full executor raises
`BackgroundCapacityError` immediately. `max_concurrency` limits parallel
branches per graph. Cancelling a waiter leaves the graph running. Use
`handle.cancel()` to request graph cancellation. Exiting the executor cancels
and joins unfinished graphs. Completed tool effects remain in place.

The graph inherits the submitting task's tenant context and runs the existing
tenant checks. Keep handles scoped to the authorized application caller and
submit from application code outside tool calls. Handles and outcomes are
process-local and require the owning event loop while work is in progress.

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_subagents.py
uv run --locked --no-dev python examples/parallel_agents.py
uv run --locked --no-dev python examples/background_agents.py
```
