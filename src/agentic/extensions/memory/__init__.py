"""Compatibility adapter over the core SQLite storage engine."""

import asyncio

from ...memory import SQLiteSession, await_session_mutation
from ...util import _alias_modules


class AsyncSQLiteSession(SQLiteSession):
    async def close(self) -> None:
        await await_session_mutation(asyncio.to_thread(super().close))


_alias_modules(__name__, "async_sqlite_session")
__all__ = ["AsyncSQLiteSession"]
