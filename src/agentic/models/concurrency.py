from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass
from typing import Any

from ..agent import Message, ModelResponse, ModelTextDelta
from ..model import Model
from .fallback import ModelEndpointError
from .output_schema import StructuredOutputModel


class ModelCapacityExceeded(ModelEndpointError):
    """All slots in this model's local concurrency limit are occupied."""

    def __init__(self) -> None:
        super().__init__("Model concurrency limit reached", transient=True)


@dataclass(slots=True)
class _Capacity:
    limit: int
    active: int = 0

    @contextmanager
    def slot(self) -> Iterator[None]:
        if self.active >= self.limit:
            raise ModelCapacityExceeded()
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1


class ConcurrencyLimitedModel:
    """Bound concurrent calls within a shared wrapper on one event loop."""

    def __init__(self, model: Model, *, max_concurrency: int) -> None:
        if type(max_concurrency) is not int or max_concurrency < 1:
            raise ValueError("max_concurrency must be a positive integer")
        self._model = model
        self._capacity = _Capacity(max_concurrency)

    def with_output_schema(self, schema: dict[str, Any]) -> ConcurrencyLimitedModel:
        if not isinstance(self._model, StructuredOutputModel):
            raise TypeError("Native JSON output requires a model supporting with_output_schema")
        bound = copy(self)
        bound._model = self._model.with_output_schema(schema)
        return bound

    async def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> ModelResponse:
        with self._capacity.slot():
            return await self._model.generate(messages, tools, system=system)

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
        with self._capacity.slot():
            events = stream(messages, tools, system=system)
            try:
                async for event in events:
                    yield event
            finally:
                close = getattr(events, "aclose", None)
                if close is not None:
                    await close()
