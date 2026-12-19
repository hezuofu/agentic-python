import pytest

from agentic import (
    Agent,
    AgentRuntime,
    EvaluationCase,
    EvaluationGateError,
    EvaluationPlugin,
    EvaluationRunner,
    ModelResponse,
    ResultPlugin,
    ScriptedModel,
    ToolCall,
    TrajectoryEvaluator,
    TrajectoryStep,
    function_tool,
    handoff,
)


@function_tool
def lookup():
    return "found"


@function_tool
def publish():
    return "published"


LOOKUP = TrajectoryStep("tool", "lookup")
PUBLISH = TrajectoryStep("tool", "publish")
REVIEW = TrajectoryStep("handoff", "review")


@pytest.mark.parametrize(
    ("required", "forbidden", "score"),
    [
        ((LOOKUP, REVIEW), (), 1),
        ((REVIEW, LOOKUP), (), 0),
        ((LOOKUP, LOOKUP), (), 1),
        ((LOOKUP, LOOKUP, LOOKUP), (), 0),
        ((LOOKUP,), (PUBLISH,), 0),
        ((), (REVIEW,), 0),
    ],
)
async def test_trajectory_scores_real_tool_and_handoff_events(required, forbidden, score):
    reviewer = Agent("review", model=ScriptedModel([ModelResponse(text="done")]))
    agent = Agent(
        "entry",
        tools=[lookup, publish],
        handoffs=[handoff(reviewer)],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("lookup", {}, "first")]),
                ModelResponse(tool_calls=[ToolCall("publish", {}, "intermediate")]),
                ModelResponse(tool_calls=[ToolCall("lookup", {}, "second")]),
                ModelResponse(handoff="review"),
            ]
        ),
    )
    suite = EvaluationRunner([TrajectoryEvaluator(required, forbidden)])
    case = EvaluationCase("ordered", "do it")
    async with AgentRuntime(agent, plugins=[EvaluationPlugin(suite), ResultPlugin()]) as runtime:
        result = await runtime.run(case.input, evaluation_case=case)
    assert result.evaluation.scores == {"trajectory": score}
    assert result.evaluation.passed is bool(score)
    assert result.evaluation.error is None


@pytest.mark.parametrize("collect", [False, True])
async def test_forbidden_only_rule_requires_event_collection(collect):
    agent = Agent("entry", model=ScriptedModel([ModelResponse(text="done")]))
    suite = EvaluationRunner([TrajectoryEvaluator(forbidden=(PUBLISH,))])
    async with AgentRuntime(agent, plugins=[ResultPlugin()] if collect else []) as runtime:
        report = await suite.run(runtime, [EvaluationCase("no publish", "do it")])
    if collect:
        report.require()
        assert report.results[0].scores == {"trajectory": 1}
    else:
        assert "requires runtime events" in report.results[0].error
        with pytest.raises(EvaluationGateError, match="had errors"):
            report.require()


def test_rejects_invalid_rules():
    with pytest.raises(ValueError, match="kind"):
        TrajectoryStep("output", "lookup")
    with pytest.raises(ValueError, match="name"):
        TrajectoryStep("tool", " ")
    with pytest.raises(ValueError, match="at least one"):
        TrajectoryEvaluator()
    with pytest.raises(ValueError, match="both"):
        TrajectoryEvaluator(required=(LOOKUP,), forbidden=(LOOKUP,))
    with pytest.raises(TypeError, match="TrajectoryStep"):
        TrajectoryEvaluator(required=("lookup",))
