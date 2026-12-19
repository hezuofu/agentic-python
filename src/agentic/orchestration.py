"""Bounded, local orchestration across isolated agents."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from typing import Any, Literal

from .agent import Agent
from .context_budget import ContextBudget
from .governance import TokenBudget
from .memory import await_session_mutation
from .tenancy import _check_agent

# Optional observer invoked as tasks start and reach a terminal state. It is
# intentionally synchronous so callers can bridge it to a queue for streaming.
OrchestrationEventSink = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True, slots=True)
class AgentTask:
    """One named task with explicit input and per-branch limits."""

    key: str
    agent: Agent
    task: str
    max_turns: int = 4
    max_depth: int = 3
    token_budget: TokenBudget | None = None
    context_budget: ContextBudget | None = None
    depends_on: tuple[str, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or not self.key.strip():
            raise ValueError("Task key must be nonblank text")
        if not isinstance(self.agent, Agent):
            raise TypeError("Task agent must be an Agent")
        if not isinstance(self.task, str) or not self.task.strip():
            raise ValueError("Task input must be nonblank text")
        for name, value in (("max_turns", self.max_turns), ("max_depth", self.max_depth)):
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if not isinstance(self.depends_on, (tuple, list)):
            raise TypeError("depends_on must be a sequence of task keys")
        dependencies = tuple(self.depends_on)
        if any(not isinstance(key, str) or not key.strip() for key in dependencies):
            raise ValueError("Dependency keys must be nonblank text")
        if len(set(dependencies)) != len(dependencies):
            raise ValueError("Duplicate dependency key")
        object.__setattr__(self, "depends_on", dependencies)


@dataclass(frozen=True, slots=True)
class AgentTaskOutcome:
    """A terminal task result with content-free failure details."""

    status: Literal["succeeded", "failed", "blocked"]
    output: Any = None
    error_type: str | None = None
    blocked_by: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParallelAgents:
    """Run independent or dependent tasks and return outputs in submission order."""

    max_concurrency: int = 4

    def __post_init__(self) -> None:
        if type(self.max_concurrency) is not int or self.max_concurrency < 1:
            raise ValueError("max_concurrency must be a positive integer")

    async def run(
        self, tasks: Sequence[AgentTask], *, on_event: OrchestrationEventSink | None = None
    ) -> dict[str, Any]:
        """Return outputs or propagate the first observed branch failure."""
        outcomes = await self._run(tasks, collect_failures=False, on_event=on_event)
        return {key: outcome.output for key, outcome in outcomes.items()}

    async def run_with_outcomes(
        self, tasks: Sequence[AgentTask], *, on_event: OrchestrationEventSink | None = None
    ) -> dict[str, AgentTaskOutcome]:
        """Continue independent branches and report each task's terminal outcome."""
        return await self._run(tasks, collect_failures=True, on_event=on_event)

    async def _run(
        self,
        tasks: Sequence[AgentTask],
        *,
        collect_failures: bool,
        on_event: OrchestrationEventSink | None = None,
    ) -> dict[str, AgentTaskOutcome]:
        batch: dict[str, AgentTask] = {}
        for task in tasks:
            if not isinstance(task, AgentTask):
                raise TypeError("Expected AgentTask entries")
            if task.key in batch:
                raise ValueError(f"Duplicate task key: {task.key}")
            batch[task.key] = task
            _check_agent(task.agent.name)

        graph: TopologicalSorter[str] = TopologicalSorter()
        for task in batch.values():
            for key in task.depends_on:
                if key not in batch:
                    raise ValueError(f"Unknown dependency {key!r} for task {task.key!r}")
            graph.add(task.key, *task.depends_on)
        try:
            graph.prepare()
        except CycleError as exc:
            cycle = " -> ".join(exc.args[1])
            raise ValueError(f"Task dependency cycle: {cycle}") from exc

        outcomes: dict[str, AgentTaskOutcome] = {}
        active: dict[asyncio.Task[Any], str] = {}
        ready = deque(graph.get_ready())

        def emit(event: str, payload: dict[str, Any]) -> None:
            if on_event is not None:
                on_event(event, {"type": event, **payload})

        for ordered in list(batch):
            emit("task_pending", {"key": ordered, "agent": batch[ordered].agent.name})

        async def execute(task: AgentTask) -> Any:
            text = task.task
            if task.depends_on:
                text = json.dumps(
                    {
                        "task": text,
                        "dependencies": {key: outcomes[key].output for key in task.depends_on},
                    },
                    ensure_ascii=False,
                    allow_nan=False,
                )
            delegate = task.agent.as_tool(
                max_turns=task.max_turns,
                max_depth=task.max_depth,
                token_budget=task.token_budget,
                context_budget=task.context_budget,
            )
            return await delegate.invoke({"task": text})

        try:
            while ready or active:
                while ready and len(active) < self.max_concurrency:
                    key = ready.popleft()
                    task = batch[key]
                    blocked_by = tuple(
                        dependency
                        for dependency in task.depends_on
                        if outcomes[dependency].status != "succeeded"
                    )
                    if blocked_by:
                        outcomes[key] = AgentTaskOutcome("blocked", blocked_by=blocked_by)
                        emit("task_blocked", {"key": key, "blocked_by": list(blocked_by)})
                        graph.done(key)
                        ready.extend(graph.get_ready())
                    else:
                        emit("task_started", {"key": key, "agent": task.agent.name})
                        active[asyncio.create_task(execute(task))] = key
                if not active:
                    break
                await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
                # Collect every task finished in this tick before starting more work.
                for execution, key in tuple(active.items()):
                    if execution.done():
                        try:
                            outcome = AgentTaskOutcome("succeeded", output=execution.result())
                        except Exception as exc:
                            if not collect_failures:
                                raise
                            outcome = AgentTaskOutcome("failed", error_type=type(exc).__name__)
                        outcomes[key] = outcome
                        if outcome.status == "succeeded":
                            emit("task_succeeded", {"key": key, "output": outcome.output})
                        else:
                            emit(
                                "task_failed",
                                {"key": key, "error_type": outcome.error_type},
                            )
                        del active[execution]
                        graph.done(key)
                ready.extend(graph.get_ready())
        except BaseException:
            for execution in active:
                if not execution.done():
                    execution.cancel()
            await await_session_mutation(asyncio.gather(*active, return_exceptions=True))
            raise
        emit(
            "run_complete",
            {"outcomes": {key: {"status": outcome.status} for key, outcome in outcomes.items()}},
        )
        return {key: outcomes[key] for key in batch}
