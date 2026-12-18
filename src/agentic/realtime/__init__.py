from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar

from ..util import _alias_modules

if TYPE_CHECKING:
    from ..runtime import RunInvocation, RunNext, RunResult

__all__ = ["RealtimeEvent", "RealtimeSession", "RealtimePlugin", "BufferedSession", "SessionSink"]
T = TypeVar("T")
T_in = TypeVar("T_in", contravariant=True)
_log = logging.getLogger(__name__)


class SessionSink(Protocol[T_in]):
    async def send(self, item: T_in, /) -> None: ...


class BufferedSession(Generic[T]):
    """Nonblocking FIFO. Closing stops writes but leaves queued items readable."""

    kind = "buffered"

    def __init__(self):
        self._items: list[T] = []
        self.closed = False

    async def send(self, item: T, /) -> None:
        if self.closed:
            raise RuntimeError(f"{self.kind} session closed")
        self._items.append(item)

    async def receive(self) -> T | None:
        return self._items.pop(0) if self._items else None

    async def close(self) -> None:
        self.closed = True

    async def __aenter__(self):
        if self.closed:
            raise RuntimeError(f"{self.kind} session closed")
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()


@dataclass(slots=True)
class RealtimeEvent:
    type: str
    data: Any = None


class RealtimeSession(BufferedSession[RealtimeEvent]):
    kind = "realtime"

    @property
    def events(self) -> list[RealtimeEvent]:
        return self._items

    async def send(self, event: RealtimeEvent) -> None:
        await super().send(event)


@dataclass(frozen=True, slots=True)
class RealtimePlugin:
    sink: SessionSink[RealtimeEvent]
    name = "realtime"

    def __post_init__(self):
        if not callable(getattr(self.sink, "send", None)):
            raise TypeError("Realtime sink requires send()")

    async def _emit(self, event: str, run_id: str, agent: str, **details: Any) -> None:
        try:
            await self.sink.send(RealtimeEvent(event, dict(run_id=run_id, agent=agent, **details)))
        except Exception:
            _log.exception("Failed to deliver %s", event)

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        run_id = request.options.get("run_id", "run")
        resumed = request.state is not None and request.state.paused
        agent = request.state.agent_name if resumed else request.agent.name
        await self._emit("run.resumed" if resumed else "run.started", run_id, agent)
        try:
            result = await call_next(request)
        except asyncio.CancelledError:
            await self._emit("run.cancelled", run_id, agent)
            raise
        except Exception as exc:
            await self._emit("run.error", run_id, agent, error=type(exc).__name__)
            raise
        await self._emit(
            "run.paused" if result.state.paused else "run.completed",
            run_id,
            result.last_agent.name,
            usage=dict(result.usage),
        )
        return result


_alias_modules(__name__, "core")
