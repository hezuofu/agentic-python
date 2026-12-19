from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from ..agent import Message
from ..contracts import HistoryCompressor, MemoryStore


@dataclass(slots=True)
class MemoryRecord:
    key: str
    value: Any
    metadata: dict[str, Any]


@dataclass(slots=True)
class MemorySummary:
    text: str
    covered_messages: int


class LongTermMemory:
    async def search(self, query: str, *, limit: int = 5) -> list[MemoryRecord]:
        raise NotImplementedError

    async def store(self, key: str, value: Any, **metadata):
        raise NotImplementedError


class InMemoryLongTermMemory(LongTermMemory):
    def __init__(self):
        self.records = {}

    async def store(self, key, value, **metadata):
        self.records[key] = MemoryRecord(key, value, metadata)

    async def search(self, query, *, limit=5):
        words = set(query.lower().split())
        ranked = sorted(
            self.records.values(),
            key=lambda r: len(words & set(str(r.value).lower().split())),
            reverse=True,
        )
        return [r for r in ranked if words & set(str(r.value).lower().split())][:limit]


@dataclass(frozen=True, slots=True)
class CompactionEvent:
    """Content-free compaction metadata. Summary length is set after compaction."""

    input_messages: int
    covered_messages: int
    projected_messages: int
    summary_chars: int | None = None


class ContextCompressor:
    """Replace older exchanges with a bounded, model-facing summary."""

    def __init__(
        self,
        max_messages: int = 80,
        *,
        max_summary_chars: int = 2_000,
        summarizer: Callable[[list[Message]], str | Awaitable[str]] | None = None,
        before_compaction: Callable[[CompactionEvent], bool | Awaitable[bool]] | None = None,
        after_compaction: Callable[[CompactionEvent], None | Awaitable[None]] | None = None,
    ):
        if type(max_messages) is not int or max_messages < 1:
            raise ValueError("max_messages must be a positive integer")
        if type(max_summary_chars) is not int or max_summary_chars < 1:
            raise ValueError("max_summary_chars must be a positive integer")
        if summarizer is not None and not callable(summarizer):
            raise TypeError("summarizer must be callable")
        if before_compaction is not None and not callable(before_compaction):
            raise TypeError("before_compaction must be callable")
        if after_compaction is not None and not callable(after_compaction):
            raise TypeError("after_compaction must be callable")
        self.max_messages = max_messages
        self.max_summary_chars = max_summary_chars
        self.summarizer = summarizer
        self.before_compaction = before_compaction
        self.after_compaction = after_compaction

    @staticmethod
    def _pinned(message: Message) -> bool:
        return message.role == "system" or (
            message.role == "user" and bool(message.metadata.get("context_memory"))
        )

    async def compress(
        self,
        messages: list[Message],
        *,
        summarizer: Callable[[list[Message]], str | Awaitable[str]] | None = None,
    ) -> list[Message]:
        if len(messages) <= self.max_messages:
            return list(messages)

        old: list[Message] = []
        pinned: list[Message] = []
        cut = 0
        # Only cut immediately before a real user message, never inside an exchange.
        for i, message in enumerate(messages):
            if message.role != "user" or self._pinned(message):
                continue
            for item in messages[cut:i]:
                (pinned if self._pinned(item) else old).append(item)
            cut = i
            if len(old) >= 2 and len(messages) - len(old) + 1 <= self.max_messages:
                break

        covered = len(old)
        if covered < 2:
            return list(messages)

        event = CompactionEvent(len(messages), covered, len(messages) - covered + 1)
        if self.before_compaction is not None:
            decision = self.before_compaction(event)
            approved = await decision if inspect.isawaitable(decision) else decision
            if type(approved) is not bool:
                raise TypeError("before_compaction must return a bool")
            if not approved:
                return list(messages)

        build_summary = self.summarizer if summarizer is None else summarizer
        if build_summary is None:
            summary = self._excerpt(old)
        else:
            if not callable(build_summary):
                raise TypeError("summarizer must be callable")
            value = build_summary(old)
            summary = await value if inspect.isawaitable(value) else value
            if not isinstance(summary, str):
                raise TypeError("summarizer must return text")
        body = summary[: self.max_summary_chars]
        result = [
            *pinned,
            Message(
                "user",
                f"Conversation summary ({covered} messages):\n{body}",
                metadata={"context_memory": True},
            ),
            *messages[cut:],
        ]
        if self.after_compaction is not None:
            notification = self.after_compaction(replace(event, summary_chars=len(body)))
            if inspect.isawaitable(notification):
                await notification
        return result

    def _excerpt(self, messages: list[Message]) -> str:
        lines: list[str] = []
        remaining = self.max_summary_chars
        for message in messages:
            if message.role == "tool":
                content = "[tool output omitted]"
            elif isinstance(message.content, str):
                content = message.content[:500]
            elif message.content is None:
                continue
            else:
                content = "[non-text content omitted]"
            line = f"{message.role}: {content}"[:remaining]
            lines.append(line)
            remaining -= len(line) + 1
            if remaining <= 0:
                break
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class MemoryPlugin:
    memory: MemoryStore
    compressor: HistoryCompressor | None = None
    limit: int = 5
    name = "memory"

    def __post_init__(self):
        if self.limit < 1:
            raise ValueError("limit must be positive")

    async def prepare(self, history: list[Message], query: Any) -> list[Message]:
        items = await self.compressor.compress(history) if self.compressor else list(history)
        if isinstance(query, str) and query.strip():
            records = await self.memory.search(query, limit=self.limit)
            if records:
                items.append(
                    Message(
                        "user",
                        "Reference data: "
                        + json.dumps([r.value for r in records], ensure_ascii=False, default=str),
                        metadata={"context_memory": True},
                    )
                )
        return items

    async def invoke(self, request, call_next):
        request.options.setdefault("prepare_history", self.prepare)
        return await call_next(request)
