# Model Request Context Budget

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

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_context_budget.py
```
