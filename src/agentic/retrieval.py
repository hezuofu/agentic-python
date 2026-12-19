"""Just-in-time memory retrieval for model-facing context."""

from __future__ import annotations

import inspect
import json
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Any

from .agent import Message
from .contracts import MemoryStore
from .runner import ContextBuilder, ContextWindow, ModelInput
from .tools import RunContext

RetrievalQuery = Callable[[RunContext[Any], Sequence[Message]], str | None | Awaitable[str | None]]
_PREFIX = "Reference data: "


@dataclass(frozen=True, slots=True)
class MemoryRetrieval:
    """Add bounded reference data to the request produced by a context builder."""

    memory: MemoryStore
    query: RetrievalQuery
    builder: ContextBuilder = field(default_factory=ContextWindow)
    limit: int = 5
    max_chars: int = 2_000

    def __post_init__(self) -> None:
        if not callable(self.query):
            raise TypeError("query must be callable")
        if type(self.limit) is not int or self.limit < 1:
            raise ValueError("limit must be a positive integer")
        if type(self.max_chars) is not int or self.max_chars <= len(_PREFIX) + 2:
            raise ValueError("max_chars must leave room for reference data")

    async def build(self, scope: RunContext[Any], messages: list[Message]) -> ModelInput:
        built = self.builder.build(scope, messages)
        prompt = await built if inspect.isawaitable(built) else built
        if not isinstance(prompt, ModelInput):
            raise TypeError("Context builder must return ModelInput")

        pending = self.query(scope, tuple(prompt.messages))
        query = await pending if inspect.isawaitable(pending) else pending
        if query is None:
            return prompt
        if not isinstance(query, str):
            raise TypeError("query must return text or None")
        query = query.strip()
        if not query:
            return prompt

        records = await self.memory.search(query, limit=self.limit)
        remaining = self.max_chars - len(_PREFIX) - 2
        values: list[str] = []
        for record in islice(records, self.limit):
            value = json.dumps(record.value, ensure_ascii=False, default=str)
            cost = len(value) + (2 if values else 0)
            if cost <= remaining:
                values.append(value)
                remaining -= cost
        if not values:
            return prompt

        reference = Message(
            "user", _PREFIX + "[" + ", ".join(values) + "]", metadata={"context_memory": True}
        )
        # Put references ahead of the current exchange, keeping the tool sequence intact.
        projected = list(prompt.messages)
        position = next(
            (
                i
                for i in range(len(projected) - 1, -1, -1)
                if projected[i].role == "user" and not projected[i].metadata.get("context_memory")
            ),
            len(projected),
        )
        projected.insert(position, reference)
        return ModelInput(projected, prompt.system)
