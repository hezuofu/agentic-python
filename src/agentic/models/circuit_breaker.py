from __future__ import annotations

import math
from collections.abc import AsyncIterator, Callable, Sequence
from copy import copy
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..agent import Message, ModelResponse, ModelTextDelta
from ..exceptions import ModelRefusalError
from ..model import Model
from .concurrency import ModelCapacityExceeded
from .fallback import ModelEndpointError, _transient_failure
from .output_schema import StructuredOutputModel


class ModelCircuitOpen(ModelEndpointError):
    """The endpoint is cooling down or a recovery probe is already running."""

    def __init__(self) -> None:
        super().__init__("Model circuit is open", transient=True)


@dataclass(slots=True)
class _Circuit:
    failures: int = 0
    opened_until: float | None = None
    probing: bool = False
    generation: int = 0


class CircuitBreakerModel:
    """Share endpoint health across calls on one application event loop."""

    def __init__(
        self,
        model: Model,
        *,
        failure_threshold: int = 3,
        cooldown: float = 30.0,
        trip_on: Callable[[Exception], bool] = _transient_failure,
    ) -> None:
        if type(failure_threshold) is not int or failure_threshold < 1:
            raise ValueError("failure_threshold must be a positive integer")
        if not math.isfinite(cooldown) or cooldown <= 0:
            raise ValueError("cooldown must be finite and positive")
        if not callable(trip_on):
            raise TypeError("trip_on must be callable")
        self._model = model
        self._failure_threshold = failure_threshold
        self._cooldown = cooldown
        self._trip_on = trip_on
        self._circuit = _Circuit()

    def with_output_schema(self, schema: dict[str, Any]) -> CircuitBreakerModel:
        if not isinstance(self._model, StructuredOutputModel):
            raise TypeError("Native JSON output requires a model supporting with_output_schema")
        bound = copy(self)
        bound._model = self._model.with_output_schema(schema)
        return bound

    def _admit(self) -> int:
        state = self._circuit
        if state.opened_until is not None:
            if state.probing or monotonic() < state.opened_until:
                raise ModelCircuitOpen()
            state.probing = True
        return state.generation

    def _finish(self, generation: int, *, succeeded: bool, error: BaseException | None) -> None:
        state = self._circuit
        # A request admitted before the circuit opened cannot change its new state.
        if generation != state.generation:
            return
        probe = state.probing
        state.probing = False
        if isinstance(error, ModelCapacityExceeded):
            return
        transient = (
            isinstance(error, Exception)
            and not isinstance(error, (ModelRefusalError, ModelCircuitOpen))
            and self._trip_on(error)
        )
        if transient:
            state.failures += 1
            if probe or state.failures >= self._failure_threshold:
                state.opened_until = monotonic() + self._cooldown
                state.generation += 1
        elif succeeded or isinstance(error, ModelRefusalError):
            state.failures = 0
            state.opened_until = None
        elif probe and isinstance(error, Exception) and not isinstance(error, ModelCircuitOpen):
            # A permanent error is not evidence that the endpoint recovered.
            state.opened_until = monotonic() + self._cooldown

    async def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> ModelResponse:
        generation = self._admit()
        try:
            response = await self._model.generate(messages, tools, system=system)
        except BaseException as error:
            self._finish(generation, succeeded=False, error=error)
            raise
        self._finish(generation, succeeded=True, error=None)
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
        generation = self._admit()
        try:
            events = stream(messages, tools, system=system)
            try:
                complete = False
                async for event in events:
                    if complete:
                        raise ValueError(
                            "Model stream yielded an event after its complete response"
                        )
                    if not isinstance(event, (ModelTextDelta, ModelResponse)):
                        raise TypeError("Model stream must yield ModelTextDelta or ModelResponse")
                    complete = isinstance(event, ModelResponse)
                    yield event
                if not complete:
                    raise ValueError("Model stream ended without a complete response")
            finally:
                close = getattr(events, "aclose", None)
                if close is not None:
                    await close()
        except BaseException as error:
            self._finish(generation, succeeded=False, error=error)
            raise
        self._finish(generation, succeeded=True, error=None)
