from __future__ import annotations

from collections.abc import Mapping
from math import isfinite

from agentic.agent import ModelResponse, ModelTextDelta, ToolCall
from agentic.model import Model
from agentic.result import (
    AgentUpdatedStreamEvent,
    RawResponsesStreamEvent,
    RunItemStreamEvent,
    StreamEvent,
)
from agentic.tracing.cost import TokenRates, estimate_token_cost
from api.schemas.events import AgentEvent, RunEvent, TextDeltaEvent, ToolCallEvent, ToolOutputEvent


class ActivityMetrics:
    def __init__(self, rates: Mapping[tuple[str, str], TokenRates]) -> None:
        self.rates = rates
        self.context: dict[str, int | bool] | None = None
        self.cost: float | None = 0.0 if rates else None

    def observe(
        self, model: Model, response: ModelResponse, context: dict[str, int | bool]
    ) -> None:
        self.context = context
        if self.cost is None:
            return
        provider = getattr(model, "provider_name", None)
        name = response.response_model or getattr(model, "model", None)
        rates = (
            self.rates.get((provider, name))
            if isinstance(provider, str) and isinstance(name, str)
            else None
        )
        usage = response.usage
        if isinstance(usage, dict):
            inputs, outputs = usage.get("input_tokens"), usage.get("output_tokens")
            cached = usage.get("cached_input_tokens", 0)
        else:
            inputs = usage.input_tokens or (0 if "input_tokens" in usage.reported_tokens else None)
            outputs = usage.output_tokens or (
                0 if "output_tokens" in usage.reported_tokens else None
            )
            cached = 0 if usage.cached_input_tokens is None else usage.cached_input_tokens
        amount = estimate_token_cost(rates, inputs, outputs, cached) if rates else None
        total = self.cost + amount if amount is not None else None
        self.cost = total if total is not None and isfinite(total) else None


def project_event(
    event: StreamEvent, run_id: str, *, activity: bool
) -> tuple[str, RunEvent] | None:
    if isinstance(event, RawResponsesStreamEvent) and isinstance(event.data, ModelTextDelta):
        return "delta", TextDeltaEvent(run_id=run_id, turn=event.turn, text=event.data.text)
    if not activity:
        return None
    if isinstance(event, AgentUpdatedStreamEvent):
        return "agent_updated", AgentEvent(run_id=run_id, agent=event.new_agent.name)
    if not isinstance(event, RunItemStreamEvent):
        return None
    data = event.item.data
    if event.name == "tool_called" and isinstance(data, ToolCall):
        return "tool_called", ToolCallEvent(run_id=run_id, call_id=data.id, tool_name=data.name)
    if event.name == "tool_output" and isinstance(data, dict):
        call_id = data.get("call_id")
        if isinstance(call_id, str):
            return "tool_output", ToolOutputEvent(run_id=run_id, call_id=call_id)
    if event.name in ("handoff_requested", "handoff_occured") and isinstance(data, str):
        name = "handoff_completed" if event.name == "handoff_occured" else event.name
        return name, AgentEvent(run_id=run_id, agent=data)
    if event.name == "message_output_created":
        return event.name, RunEvent(run_id=run_id)
    return None
