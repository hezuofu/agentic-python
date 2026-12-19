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

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_subagents.py
```
