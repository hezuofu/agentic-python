# Tool Scheduling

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

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_tool_scheduling.py
```
