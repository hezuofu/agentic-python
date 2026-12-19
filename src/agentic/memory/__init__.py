from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..util import _alias_modules

if TYPE_CHECKING:
    from ..runner import RunResult
    from ..runtime import RunInvocation, RunNext

from . import session as util
from .embedding import MemoryEmbedding
from .long_term import (
    CompactionEvent,
    ContextCompressor,
    InMemoryLongTermMemory,
    LongTermMemory,
    MemoryPlugin,
)
from .session import (
    InMemorySession,
    Session,
    SessionABC,
    SessionInputCallback,
    SessionSettings,
    await_session_mutation,
    coerce_session_settings,
    resolve_session_limit,
)
from .sqlite_memory import SQLiteLongTermMemory
from .sqlite_session import SQLiteSession
from .summarizer import ModelHistorySummarizer

_alias_modules(__name__, util=util, session_settings=util)
__all__ = [
    "InMemorySession",
    "MemoryEmbedding",
    "Session",
    "SessionPlugin",
    "SessionABC",
    "SessionSettings",
    "SessionInputCallback",
    "SQLiteSession",
    "SQLiteLongTermMemory",
    "await_session_mutation",
    "coerce_session_settings",
    "resolve_session_limit",
]


__all__ += [
    "CompactionEvent",
    "MemoryPlugin",
    "InMemoryLongTermMemory",
    "ContextCompressor",
    "ModelHistorySummarizer",
    "LongTermMemory",
]


@dataclass(frozen=True, slots=True)
class SessionPlugin:
    """Open a session for one invocation unless the caller provided one."""

    open_session: Callable[[RunInvocation], AbstractAsyncContextManager[Session]]
    name = "session"

    def __post_init__(self) -> None:
        if not callable(self.open_session):
            raise TypeError("open_session must be callable")

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        if request.options.get("session") is not None:
            return await call_next(request)
        async with self.open_session(request) as session:
            if not isinstance(session, Session):
                raise TypeError("open_session must yield a Session")
            request.options["session"] = session
            try:
                return await call_next(request)
            finally:
                request.options.pop("session", None)

    @classmethod
    def sqlite(
        cls,
        path: str | Path,
        session_id: Callable[[RunInvocation], str],
        *,
        settings: SessionSettings | None = None,
    ) -> SessionPlugin:
        if str(path) in ("", ":memory:"):
            raise ValueError("Per-request SQLite sessions require a persistent file")

        @asynccontextmanager
        async def open_session(request: RunInvocation) -> AsyncIterator[Session]:
            key = session_id(request)
            if not isinstance(key, str) or not key.strip():
                raise ValueError("session_id must return a non-empty string")
            session = SQLiteSession(key, path, session_settings=settings)
            try:
                yield session
            finally:
                session.close()

        return cls(open_session)
