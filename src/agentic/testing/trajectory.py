from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from ..agent import ToolCall
from ..result import RunItemStreamEvent

if TYPE_CHECKING:
    from ..result import RunResult
    from . import EvaluationCase


@dataclass(frozen=True, slots=True)
class TrajectoryStep:
    kind: Literal["tool", "handoff"]
    name: str

    def __post_init__(self) -> None:
        if self.kind not in ("tool", "handoff"):
            raise ValueError("Trajectory step kind must be tool or handoff")
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("Trajectory step requires a name")


@dataclass(frozen=True, slots=True)
class TrajectoryEvaluator:
    """Grade an ordered subsequence and forbidden steps in collected runtime events."""

    required: tuple[TrajectoryStep, ...] = ()
    forbidden: tuple[TrajectoryStep, ...] = ()
    name: str = "trajectory"

    def __post_init__(self) -> None:
        required, forbidden = tuple(self.required), tuple(self.forbidden)
        if not all(isinstance(step, TrajectoryStep) for step in (*required, *forbidden)):
            raise TypeError("Trajectory rules require TrajectoryStep entries")
        if not (required or forbidden):
            raise ValueError("Specify at least one trajectory rule")
        if set(required).intersection(forbidden):
            raise ValueError("A trajectory step cannot be both required and forbidden")
        object.__setattr__(self, "required", required)
        object.__setattr__(self, "forbidden", forbidden)

    def evaluate(self, case: EvaluationCase, actual: Any, run_result: RunResult) -> bool:
        events = getattr(run_result, "events", ())
        if not any(isinstance(event, RunItemStreamEvent) for event in events):
            raise ValueError("Trajectory evaluation requires runtime events from ResultPlugin")
        matched = 0
        forbidden = set(self.forbidden)
        for event in events:
            if not isinstance(event, RunItemStreamEvent):
                continue
            data = event.item.data
            if event.name == "tool_called" and isinstance(data, ToolCall):
                step = TrajectoryStep("tool", data.name)
            elif event.name == "handoff_occured" and isinstance(data, str):
                step = TrajectoryStep("handoff", data)
            elif event.name in ("tool_called", "handoff_occured"):
                raise ValueError("Invalid trajectory event data")
            else:
                continue
            if step in forbidden:
                return False
            if matched < len(self.required) and self.required[matched] == step:
                matched += 1
        return matched == len(self.required)
