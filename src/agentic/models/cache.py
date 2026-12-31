from __future__ import annotations

import math
from collections import OrderedDict
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..agent import Message, ModelResponse, ModelTextDelta
from ..model import Model
from ..tenancy import current_principal
from .output_schema import StructuredOutputModel

_Key = tuple[tuple[str, str, bool] | None, str | None, tuple[tuple[str, str], ...]]


@dataclass(frozen=True, slots=True)
class _Entry:
    expires_at: float
    text: str
    model: str | None
    finish_reason: str | None


class CachedModel:
    """Opt-in, event-loop-local cache for complete, tool-free text responses."""

    def __init__(
        self,
        model: Model,
        *,
        max_entries: int = 128,
        ttl: float = 60.0,
        max_entry_chars: int = 16_384,
    ) -> None:
        if type(max_entries) is not int or max_entries < 1:
            raise ValueError("max_entries must be a positive integer")
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("ttl must be finite and positive")
        if type(max_entry_chars) is not int or max_entry_chars < 1:
            raise ValueError("max_entry_chars must be a positive integer")
        self._model = model
        self._max_entries = max_entries
        self._ttl = ttl
        self._max_entry_chars = max_entry_chars
        self._entries: OrderedDict[_Key, _Entry] = OrderedDict()
        self._generation = 0

    def clear(self) -> None:
        """Discard entries, including results from misses already in progress."""
        self._entries.clear()
        self._generation += 1

    def with_output_schema(self, schema: dict[str, Any]) -> Model:
        if not isinstance(self._model, StructuredOutputModel):
            raise TypeError("Native JSON output requires a model supporting with_output_schema")
        return self._model.with_output_schema(schema)

    def _key(self, messages: Sequence[Message], system: str | None) -> tuple[_Key, int] | None:
        size = len(system or "")
        parts: list[tuple[str, str]] = []
        for message in messages:
            if (
                message.role not in ("system", "user", "assistant")
                or type(message.content) is not str
                or message.metadata
                or message.name is not None
                or message.tool_call_id is not None
            ):
                return None
            size += len(message.content) + len(message.role)
            if size > self._max_entry_chars:
                return None
            parts.append((message.role, message.content))
        principal = current_principal()
        scope = (
            (principal.tenant_id, principal.subject, principal.review_approvals)
            if principal is not None
            else None
        )
        return (scope, system, tuple(parts)), size

    async def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> ModelResponse:
        candidate = None if tools else self._key(messages, system)
        if candidate is None:
            return await self._model.generate(messages, tools, system=system)
        key, size = candidate
        entry = self._entries.pop(key, None)
        if entry is not None and monotonic() < entry.expires_at:
            self._entries[key] = entry
            return ModelResponse(
                text=entry.text, finish_reason=entry.finish_reason, response_model=entry.model
            )
        generation = self._generation
        response = await self._model.generate(messages, tools, system=system)
        if (
            generation == self._generation
            and response.finish_reason in (None, "stop")
            and not response.tool_calls
            and not response.handoff
            and type(response.text) is str
            and size + len(response.text) + len(response.response_model or "")
            <= self._max_entry_chars
            and response.text.strip()
        ):
            self._entries[key] = _Entry(
                monotonic() + self._ttl,
                response.text,
                response.response_model,
                response.finish_reason,
            )
            self._entries.move_to_end(key)
            if len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        return response

    async def stream(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> AsyncIterator[ModelTextDelta | ModelResponse]:
        stream = getattr(self._model, "stream", None)
        if not callable(stream):
            yield await self.generate(messages, tools, system=system)
            return
        events = stream(messages, tools, system=system)
        try:
            async for event in events:
                yield event
        finally:
            close = getattr(events, "aclose", None)
            if close is not None:
                await close()
