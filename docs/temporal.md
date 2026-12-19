# Temporal Approval Workflows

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

## Run Locally

```sh
uv run --locked --no-dev --group test --extra temporal pytest integration_tests/test_live_temporal_runs.py
```
