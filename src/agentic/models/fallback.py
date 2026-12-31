from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from copy import deepcopy
from typing import Any

from ..agent import Message, ModelResponse, ModelTextDelta
from ..exceptions import ModelRefusalError
from ..model import Model
from .output_schema import StructuredOutputModel


class ModelEndpointError(RuntimeError):
    """An HTTP model endpoint failed to serve a request."""

    def __init__(
        self, message: str, *, status_code: int | None = None, transient: bool = False
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.transient = transient


def _transient_failure(error: Exception) -> bool:
    if isinstance(error, ModelEndpointError):
        return error.transient or error.status_code in (408, 429, 500, 502, 503, 504)
    return isinstance(error, (TimeoutError, asyncio.TimeoutError, ConnectionError))


class FallbackModel:
    """Try models in order on eligible failures before a turn emits output."""

    def __init__(
        self,
        primary: Model,
        *backups: Model,
        retry_on: Callable[[Exception], bool] = _transient_failure,
    ) -> None:
        self._models = (primary, *backups)
        if not all(callable(getattr(model, "generate", None)) for model in self._models):
            raise TypeError("Fallback candidates must implement generate()")
        self._retry_on = retry_on

    def with_output_schema(self, schema: dict[str, Any]) -> FallbackModel:
        bound: list[Model] = []
        for model in self._models:
            if not isinstance(model, StructuredOutputModel):
                raise TypeError("Every fallback candidate must support native JSON output")
            bound.append(model.with_output_schema(deepcopy(schema)))
        return FallbackModel(bound[0], *bound[1:], retry_on=self._retry_on)

    def _can_switch(self, index: int, error: Exception) -> bool:
        return (
            index + 1 < len(self._models)
            and not isinstance(error, (asyncio.CancelledError, ModelRefusalError))
            and self._retry_on(error)
        )

    async def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> ModelResponse:
        for index, model in enumerate(self._models):
            try:
                return await model.generate(messages, tools, system=system)
            except Exception as error:
                if not self._can_switch(index, error):
                    raise
        raise AssertionError("Fallback chain must contain a primary model")

    async def stream(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> AsyncIterator[ModelTextDelta | ModelResponse]:
        for index, model in enumerate(self._models):
            emitted = False
            try:
                stream = getattr(model, "stream", None)
                if not callable(stream):
                    yield await model.generate(messages, tools, system=system)
                    return
                events = stream(messages, tools, system=system)
                try:
                    async for event in events:
                        emitted = True
                        yield event
                finally:
                    close = getattr(events, "aclose", None)
                    if close is not None:
                        await close()
                return
            except Exception as error:
                if emitted or not self._can_switch(index, error):
                    raise
