from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from ..runtime import RunEngine
from .doubles import ScriptedModel as ScriptedModel
from .judge import JudgeEvaluationError, JudgeVerdict, LLMJudgeEvaluator
from .trajectory import TrajectoryEvaluator, TrajectoryStep

if TYPE_CHECKING:
    from ..result import RunResult
    from ..runtime import RunInvocation, RunNext

__all__ = [
    "ScriptedModel",
    "EvaluationCase",
    "EvaluationResult",
    "Evaluator",
    "ExactMatchEvaluator",
    "CallableEvaluator",
    "EvaluationReport",
    "EvaluationRunner",
    "EvaluationScorer",
    "EvaluationPlugin",
    "EvaluationGateError",
    "JudgeEvaluationError",
    "JudgeVerdict",
    "LLMJudgeEvaluator",
    "TrajectoryEvaluator",
    "TrajectoryStep",
]


@dataclass(slots=True)
class EvaluationCase:
    name: str
    input: Any
    expected: Any = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class EvaluationResult:
    case_name: str
    actual: Any
    expected: Any
    scores: dict[str, float]
    passed: bool
    error: str | None = None
    judgments: dict[str, JudgeVerdict] = field(default_factory=dict)


class Evaluator(Protocol):
    name: str

    def evaluate(
        self, case: EvaluationCase, actual: Any, run_result: Any
    ) -> float | bool | JudgeVerdict | Awaitable[float | bool | JudgeVerdict]: ...


class ExactMatchEvaluator:
    name = "exact_match"

    def evaluate(self, case: EvaluationCase, actual: Any, run_result: Any) -> float:
        del run_result
        return float(actual == case.expected)


class CallableEvaluator:
    def __init__(self, name: str, function: Any):
        self.name = name
        self.function = function

    async def evaluate(self, case: EvaluationCase, actual: Any, run_result: Any) -> float:
        value = self.function(case, actual, run_result)
        if inspect.isawaitable(value):
            value = await value
        return float(value)


class EvaluationGateError(RuntimeError):
    """The evaluation report did not meet a required quality gate."""


@dataclass(slots=True)
class EvaluationReport:
    results: list[EvaluationResult]

    @property
    def metrics(self) -> dict[str, float]:
        if not self.results:
            return {"cases": 0.0, "pass_rate": 0.0}
        names = {name for result in self.results for name in result.scores}
        metrics = {
            name: sum(r.scores.get(name, 0.0) for r in self.results) / len(self.results)
            for name in names
        }
        metrics["cases"] = float(len(self.results))
        metrics["pass_rate"] = sum(r.passed for r in self.results) / len(self.results)
        return metrics

    def require(self, *, min_pass_rate: float = 1.0) -> None:
        """Fail CI on empty reports, execution errors, or a low pass rate."""
        if type(min_pass_rate) not in (int, float) or not 0.0 <= min_pass_rate <= 1.0:
            raise ValueError("min_pass_rate must be between 0 and 1")
        if not self.results:
            raise EvaluationGateError("No evaluation cases ran")
        errors = sum(result.error is not None for result in self.results)
        if errors:
            raise EvaluationGateError(f"{errors}/{len(self.results)} evaluation cases had errors")
        rate = sum(result.passed for result in self.results) / len(self.results)
        if rate < min_pass_rate:
            raise EvaluationGateError(
                f"Evaluation pass rate {rate:.2%} is below {min_pass_rate:.2%}"
            )


class EvaluationScorer(Protocol):
    async def score(self, case: EvaluationCase, result: RunResult) -> EvaluationResult: ...


class EvaluationRunner:
    def __init__(self, evaluators: Sequence[Evaluator] | None = None, *, threshold: float = 1.0):
        self.evaluators = tuple(evaluators or [ExactMatchEvaluator()])
        names = set()
        for evaluator in self.evaluators:
            name = getattr(evaluator, "name", None)
            if (
                not isinstance(name, str)
                or not name.strip()
                or not callable(getattr(evaluator, "evaluate", None))
            ):
                raise TypeError("Evaluators require a name and evaluate method")
            if name in names or name in {"cases", "pass_rate"}:
                raise ValueError(f"Duplicate or reserved evaluator name: {name}")
            names.add(name)
        if not 0.0 <= threshold <= 1.0:
            raise ValueError("threshold must be between 0 and 1")
        self.threshold = threshold

    async def score(self, case: EvaluationCase, result: RunResult) -> EvaluationResult:
        if getattr(getattr(result, "state", None), "paused", False):
            return EvaluationResult(case.name, None, case.expected, {}, False, "Awaiting approval")
        actual = result.final_output
        scores = {}
        judgments = {}
        errors = []
        for evaluator in self.evaluators:
            try:
                score = evaluator.evaluate(case, actual, result)
                if inspect.isawaitable(score):
                    score = await score
                numeric = score.score if isinstance(score, JudgeVerdict) else float(score)
                if not 0.0 <= numeric <= 1.0:
                    raise ValueError("score outside [0, 1]")
                scores[evaluator.name] = numeric
                if isinstance(score, JudgeVerdict):
                    judgments[evaluator.name] = score
            except Exception as exc:
                errors.append(f"{evaluator.name}: {type(exc).__name__}: {exc}")
        passed = not errors and all(score >= self.threshold for score in scores.values())
        return EvaluationResult(
            case.name, actual, case.expected, scores, passed, "; ".join(errors) or None, judgments
        )

    async def run(
        self,
        agent: Any,
        cases: Sequence[EvaluationCase],
        *,
        runner: RunEngine | Callable[..., Awaitable[RunResult]] | None = None,
        run_kwargs: dict[str, Any] | None = None,
    ) -> EvaluationReport:
        from ..runner import Runner

        results = []
        options = run_kwargs or {}
        for case in cases:
            try:
                if runner is None and callable(getattr(agent, "run", None)):
                    result = await agent.run(case.input, **options)
                else:
                    invoke = Runner.run if runner is None else getattr(runner, "run", runner)
                    result = await invoke(agent, case.input, **options)
                results.append(await self.score(case, result))
            except Exception as exc:
                results.append(
                    EvaluationResult(
                        case.name, None, case.expected, {}, False, f"{type(exc).__name__}: {exc}"
                    )
                )
        return EvaluationReport(results)


@dataclass(frozen=True, slots=True)
class EvaluationPlugin:
    runner: EvaluationScorer = field(default_factory=EvaluationRunner)
    name = "evaluation"

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        case = request.options.pop("evaluation_case", None)
        if case is None and request.state is not None and request.state.pending_approvals:
            case = request.state.pending_approvals[0].get("evaluation_case")
        if case is not None and not isinstance(case, EvaluationCase):
            raise TypeError("evaluation_case must be an EvaluationCase")
        result = await call_next(request)
        if case is not None:
            if result.state.paused:
                result.state.pending_approvals[0]["evaluation_case"] = case
            else:
                result.evaluation = await self.runner.score(case, result)
        return result
