"""Internal resource ownership and deterministic cleanup helpers."""

from __future__ import annotations

import inspect
from collections.abc import Iterable
from typing import Any


class _ResourceScope:
    """Close a resource graph once, excluding caller-owned objects."""

    def __init__(self, borrowed: Iterable[Any] = ()) -> None:
        self._borrowed = {id(resource) for resource in borrowed if resource is not None}
        self._seen: set[int] = set()
        self._error: Exception | None = None

    async def close(self, resource: Any) -> None:
        if resource is None or isinstance(resource, type):
            return
        identity = id(resource)
        if identity in self._borrowed or identity in self._seen:
            return
        self._seen.add(identity)
        try:
            close_with = getattr(resource, "_close_with", None)
            if callable(close_with):
                result = close_with(self)
            else:
                close = getattr(resource, "aclose", None) or getattr(resource, "close", None)
                if close is None:
                    return
                result = close()
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            if self._error is None:
                self._error = exc

    async def aclose(self, *resources: Any) -> None:
        for resource in resources:
            await self.close(resource)
        if self._error is not None:
            raise self._error
