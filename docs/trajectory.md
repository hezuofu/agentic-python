# Deterministic Trajectory Evaluation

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

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_trajectory.py
```
