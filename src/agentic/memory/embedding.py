from __future__ import annotations

import inspect
import math
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from numbers import Real


@dataclass(frozen=True, slots=True)
class MemoryEmbedding:
    """Identify a vector space and inject a local or remote embedding callable."""

    model_id: str
    dimensions: int
    encode: Callable[[str], Sequence[float] | Awaitable[Sequence[float]]]
    min_similarity: float = 0.1

    def __post_init__(self) -> None:
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise ValueError("A non-empty embedding model ID is required")
        if type(self.dimensions) is not int or not 1 <= self.dimensions <= 2**63 - 1:
            raise ValueError("dimensions must be a positive SQLite integer")
        if not callable(self.encode):
            raise TypeError("encode must be callable")
        if (
            not isinstance(self.min_similarity, Real)
            or isinstance(self.min_similarity, bool)
            or not -1 <= self.min_similarity <= 1
        ):
            raise ValueError("min_similarity must be between -1 and 1")

    async def vector(self, text: str) -> list[float]:
        result = self.encode(text)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Sequence) or isinstance(result, str | bytes | bytearray):
            raise ValueError("Embedding must be a sequence of real numbers")
        if len(result) != self.dimensions or any(
            isinstance(value, bool) or not isinstance(value, Real) for value in result
        ):
            raise ValueError("Embedding must contain the configured number of real numbers")
        try:
            values = [float(value) for value in result]
        except OverflowError as exc:
            raise ValueError("Embedding values must be finite") from exc
        if not all(map(math.isfinite, values)):
            raise ValueError("Embedding values must be finite")
        scale = max(map(abs, values))
        if scale == 0:
            raise ValueError("Embedding must have nonzero magnitude")
        scaled = [value / scale for value in values]
        norm = math.sqrt(math.fsum(value * value for value in scaled))
        return [value / norm for value in scaled]
