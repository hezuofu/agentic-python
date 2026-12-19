"""Application-owned background execution of local agent task graphs."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from types import TracebackType

from .memory import await_session_mutation
from .orchestration import AgentTask, AgentTaskOutcome, ParallelAgents
from .tools import current_tool_context


class BackgroundCapacityError(RuntimeError):
    """The background executor has reached its active batch limit."""


class BackgroundAgentRun:
    """Observe or cancel one batch submitted to the owning executor."""

    def __init__(self, task: asyncio.Task[dict[str, AgentTaskOutcome]]) -> None:
        self._task = task
        self._cancel_requested = False

    @property
    def done(self) -> bool:
        return self._task.done()

    def cancel(self) -> bool:
        """Request cancellation once and return whether the request was accepted."""
        if self._cancel_requested or self.done:
            return False
        self._cancel_requested = self._task.cancel()
        return self._cancel_requested

    async def wait(self) -> dict[str, AgentTaskOutcome]:
        """Wait for the batch without linking its cancellation to this waiter."""
        return dict(await asyncio.shield(self._task))


class BackgroundAgentRuns:
    """Own a bounded set of task graphs for the lifetime of an async context."""

    def __init__(self, *, max_batches: int = 4, max_concurrency: int = 4) -> None:
        if type(max_batches) is not int or max_batches < 1:
            raise ValueError("max_batches must be a positive integer")
        self._max_batches = max_batches
        self._runner = ParallelAgents(max_concurrency)
        self._active: dict[asyncio.Task[dict[str, AgentTaskOutcome]], BackgroundAgentRun] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closed = False

    async def __aenter__(self) -> BackgroundAgentRuns:
        if self._loop is not None or self._closed:
            raise RuntimeError("Background agent executor can only be entered once")
        self._loop = asyncio.get_running_loop()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._closed = True
        pending = tuple(self._active)
        for handle in self._active.values():
            handle.cancel()
        if pending:
            await await_session_mutation(asyncio.gather(*pending, return_exceptions=True))

    def start(self, tasks: Sequence[AgentTask]) -> BackgroundAgentRun:
        """Submit a graph under the caller's context or raise when at capacity."""
        if self._closed or self._loop is None or self._loop is not asyncio.get_running_loop():
            raise RuntimeError("Use the active background executor on its owning event loop")
        if current_tool_context() is not None:
            raise RuntimeError("Submit background graphs from application code outside tool calls")
        if sum(not task.done() for task in self._active) >= self._max_batches:
            raise BackgroundCapacityError("Background agent executor is at capacity")
        task = self._loop.create_task(self._runner.run_with_outcomes(tuple(tasks)))
        handle = BackgroundAgentRun(task)
        self._active[task] = handle
        task.add_done_callback(self._finished)
        return handle

    def _finished(self, task: asyncio.Task[dict[str, AgentTaskOutcome]]) -> None:
        self._active.pop(task, None)
        if not task.cancelled():
            task.exception()
