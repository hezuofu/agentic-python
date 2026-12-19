"""Estimate token charges using application-supplied USD rates."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING

from ..tenancy import current_principal

if TYPE_CHECKING:
    from . import Span

COST_ATTRIBUTE = "agentic.usage.estimated_cost_usd"
COST_METRIC = "agentic.client.estimated_cost"


@dataclass(frozen=True, slots=True)
class TokenRates:
    """USD per million tokens. An omitted cache rate uses the input rate."""

    input: float
    output: float
    cached_input: float | None = None

    def __post_init__(self) -> None:
        cache_rate = self.input if self.cached_input is None else self.cached_input
        for rate in (self.input, self.output, cache_rate):
            try:
                valid = type(rate) in (int, float) and rate >= 0 and isfinite(rate)
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError("Token rates must be finite nonnegative numbers")


class CostProcessor:
    """Enrich completed model spans using exact (provider, model) price keys."""

    def __init__(
        self, rates: Mapping[tuple[str, str], TokenRates], *, include_tenant: bool = False
    ) -> None:
        self._rates = dict(rates)
        self._include_tenant = include_tenant

    def on_span_start(self, span: Span) -> None:
        pass

    def on_span_end(self, span: Span) -> None:
        attributes = span.attributes
        if span.error or attributes.get("gen_ai.operation.name") != "chat":
            return
        provider = attributes.get("gen_ai.provider.name")
        model = attributes.get("gen_ai.response.model") or attributes.get("gen_ai.request.model")
        if not isinstance(provider, str) or not isinstance(model, str):
            return
        rates = self._rates.get((provider, model))
        if rates is None:
            return
        cost = estimate_token_cost(
            rates,
            attributes.get("gen_ai.usage.input_tokens"),
            attributes.get("gen_ai.usage.output_tokens"),
            attributes.get("gen_ai.usage.cache_read.input_tokens", 0),
        )
        if cost is None:
            return
        attributes[COST_ATTRIBUTE] = cost
        if self._include_tenant and (principal := current_principal()) is not None:
            attributes["agentic.tenant.id"] = principal.tenant_id


def estimate_token_cost(
    rates: TokenRates, inputs: object, outputs: object, cached: object = 0
) -> float | None:
    if (
        type(inputs) is not int
        or type(outputs) is not int
        or type(cached) is not int
        or not 0 <= cached <= inputs
        or outputs < 0
    ):
        return None
    cache_rate = rates.input if rates.cached_input is None else rates.cached_input
    try:
        cost = (
            (inputs - cached) / 1_000_000 * rates.input
            + cached / 1_000_000 * cache_rate
            + outputs / 1_000_000 * rates.output
        )
    except OverflowError:
        return None
    return cost if isfinite(cost) else None
