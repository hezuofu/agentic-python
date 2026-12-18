from __future__ import annotations

import json
from dataclasses import dataclass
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


class ContextCompressor:
    def __init__(self, max_messages=80):
        if max_messages < 1:
            raise ValueError("max_messages must be positive")
        self.max_messages = max_messages

    async def compress(self, messages, *, summarizer=None):
        if len(messages) <= self.max_messages:
            return list(messages)
        cut = len(messages) - self.max_messages + 1
        while cut < len(messages) and messages[cut].role == "tool":
            cut += 1
        old = messages[:cut]
        if summarizer:
            summary = summarizer(old)
            import inspect

            summary = await summary if inspect.isawaitable(summary) else summary
        else:
            summary = "\n".join(f"{m.role}: {str(m.content)[:500]}" for m in old)
        return [
            Message(
                "user",
                f"Conversation summary ({cut} messages):\n{summary}",
                metadata={"context_memory": True},
            )
        ] + list(messages[cut:])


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
