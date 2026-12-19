# Model-Judged Evaluation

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

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_llm_judge.py
```
