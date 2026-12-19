from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import TYPE_CHECKING, Any, Protocol, TypedDict

from ..contracts import TurnTracer
from ..util import _alias_modules
from . import setup as util
from .cost import COST_ATTRIBUTE, COST_METRIC, CostProcessor, TokenRates

if TYPE_CHECKING:
    from ..runner import RunResult
    from ..runtime import RunInvocation, RunNext

__all__ = [
    "Span",
    "TraceProcessor",
    "Tracer",
    "OTelProcessor",
    "CostProcessor",
    "TokenRates",
    "TracingConfig",
    "TracingPlugin",
    "include_task_and_turn_spans",
]

_log = logging.getLogger(__name__)


class TracingConfig(TypedDict, total=False):
    """Configuration for tracing behavior and export."""

    api_key: str
    """Optional API key used to export traces."""

    include_task_and_turn_spans: bool
    """Whether the runner creates task and turn spans. Defaults to True when omitted."""

    include_model_spans: bool
    """Whether to trace model calls using GenAI attributes. Defaults to False."""

    include_context_manifest: bool
    """Whether model spans include content-free request accounting. Defaults to False."""


def include_task_and_turn_spans(config: TracingConfig | None) -> bool:
    """Resolve whether automatic runner task and turn spans are enabled."""
    return config is None or config.get("include_task_and_turn_spans", True)


@dataclass(slots=True)
class Span:
    name: str
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    ended: bool = False
    error: str | None = None
    parent: Span | None = field(default=None, repr=False, compare=False)

    def add_event(self, name, **data):
        self.events.append({"name": name, "attributes": data})

    def end(self, error=None):
        self.ended = True
        self.error = error

    def to_dict(self):
        return {
            "name": self.name,
            "attributes": self.attributes,
            "events": self.events,
            "error": self.error,
        }


class TraceProcessor(Protocol):
    def on_span_start(self, span: Span) -> None: ...
    def on_span_end(self, span: Span) -> None: ...


_current_span: ContextVar[Span | None] = ContextVar("agentic_current_span", default=None)


class Tracer:
    def __init__(self, processors: Iterable[TraceProcessor] = ()):
        self.spans: list[Span] = []
        self.processors = list(processors)
        for processor in self.processors:
            if not all(
                callable(getattr(processor, key, None)) for key in ("on_span_start", "on_span_end")
            ):
                raise TypeError("Trace processors require on_span_start and on_span_end")

    def _notify(self, hook: str, span: Span) -> None:
        for processor in tuple(self.processors):
            try:
                getattr(processor, hook)(span)
            except Exception:
                _log.exception("Trace processor failed in %s", hook)

    def start(self, name: str, **attributes: Any) -> Span:
        span = Span(name, attributes, parent=_current_span.get())
        self.spans.append(span)
        self._notify("on_span_start", span)
        return span

    def end(self, span: Span, error: str | None = None) -> None:
        if span.ended:
            return
        span.end(error)
        self._notify("on_span_end", span)

    def export(self) -> list[dict[str, Any]]:
        return [span.to_dict() for span in self.spans]


@contextmanager
def trace_turn(
    tracer: TurnTracer | None, config: TracingConfig | None, **attributes: Any
) -> Iterator[None]:
    if tracer is None or not include_task_and_turn_spans(config):
        yield
        return
    with _trace_span(
        tracer,
        "agent.turn",
        attributes,
        redact_errors=bool(config and config.get("include_model_spans")),
    ):
        yield


@contextmanager
def _trace_span(tracer, name, attributes, *, redact_errors):
    span = tracer.start(name, **attributes)
    token = _current_span.set(span) if isinstance(span, Span) else None
    error = None
    try:
        yield span
    except BaseException as exc:
        kind = type(exc).__name__
        error = kind if redact_errors else str(exc) or kind
        if redact_errors and isinstance(span, Span):
            span.attributes["error.type"] = kind
        raise
    finally:
        if token is not None:
            _current_span.reset(token)
        if span is not None and not getattr(span, "ended", False):
            if hasattr(tracer, "end"):
                if error is None:
                    tracer.end(span)
                else:
                    tracer.end(span, error=error)
            elif error is None:
                span.end()
            else:
                span.end(error=error)


async def _trace_model_call(tracer, config, model, call, *args, context_attributes=None, **kwargs):
    if tracer is None or not (config and config.get("include_model_spans")):
        return await call(*args, **kwargs)

    attributes: dict[str, Any] = {"gen_ai.operation.name": "chat", **(context_attributes or {})}
    for name, key, expected in (
        ("model", "gen_ai.request.model", str),
        ("provider_name", "gen_ai.provider.name", str),
        ("temperature", "gen_ai.request.temperature", (int, float)),
        ("max_tokens", "gen_ai.request.max_tokens", int),
    ):
        value = getattr(model, name, None)
        if isinstance(value, expected) and value != "" and not isinstance(value, bool):
            attributes[key] = value
    request_model = attributes.get("gen_ai.request.model")
    name = f"chat {request_model}" if request_model else "chat"
    with _trace_span(tracer, name, attributes, redact_errors=True) as span:
        response = await call(*args, **kwargs)
        if isinstance(span, Span):
            for attr, key in (
                ("response_id", "gen_ai.response.id"),
                ("response_model", "gen_ai.response.model"),
                ("finish_reason", "gen_ai.response.finish_reasons"),
            ):
                value = getattr(response, attr, None)
                if isinstance(value, str) and value:
                    span.attributes[key] = (value,) if attr == "finish_reason" else value
            usage = getattr(response, "usage", None)
            for key in ("input_tokens", "output_tokens"):
                count = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
                reported = isinstance(usage, dict) or key in getattr(usage, "reported_tokens", ())
                if type(count) is int and (count > 0 or (count == 0 and reported)):
                    span.attributes[f"gen_ai.usage.{key}"] = count
            for key, attribute in (
                ("cached_input_tokens", "gen_ai.usage.cache_read.input_tokens"),
                ("reasoning_output_tokens", "gen_ai.usage.reasoning.output_tokens"),
            ):
                count = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
                if type(count) is int and count > 0:
                    span.attributes[attribute] = count
        return response


@dataclass(frozen=True, slots=True)
class TracingPlugin:
    tracer: TurnTracer = field(default_factory=Tracer)
    config: TracingConfig | None = None
    name = "tracing"

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        if request.options.get("tracer") is None:
            request.options["tracer"] = self.tracer
        request.options.setdefault("tracing_config", self.config)
        return await call_next(request)


class OTelProcessor:
    def __init__(self, tracer=None, *, meter=None):
        if tracer is None:
            try:
                from opentelemetry import trace as otel_trace
            except ImportError as exc:
                raise RuntimeError("Install opentelemetry-api to enable OTel") from exc
            tracer = otel_trace.get_tracer("agentic_framework")
        self.tracer = tracer
        self._active = {}
        self._duration = self._tokens = self._cost = None
        if meter is not None:
            self._duration = meter.create_histogram("gen_ai.client.operation.duration", unit="s")
            self._tokens = meter.create_histogram("gen_ai.client.token.usage", unit="{token}")
            self._cost = meter.create_counter(COST_METRIC, unit="USD")

    def on_span_start(self, span):
        options = {}
        if "gen_ai.operation.name" in span.attributes:
            from opentelemetry.trace import SpanKind

            options["kind"] = SpanKind.CLIENT
        parent = self._active.get(id(span.parent))
        if parent is not None:
            from opentelemetry.trace import set_span_in_context

            options["context"] = set_span_in_context(parent[0])
        otel = self.tracer.start_span(span.name, attributes=span.attributes, **options)
        self._active[id(span)] = (otel, perf_counter())

    def on_span_end(self, span):
        active = self._active.pop(id(span), None)
        if active is not None:
            otel, started = active
            elapsed = perf_counter() - started
            try:
                otel.set_attributes(span.attributes)
                for event in span.events:
                    otel.add_event(event["name"], event["attributes"])
                if span.error:
                    from opentelemetry.trace import Status, StatusCode

                    otel.set_status(Status(StatusCode.ERROR, span.error))
            finally:
                otel.end()
            if self._duration is not None and "gen_ai.operation.name" in span.attributes:
                labels = {
                    k: span.attributes[k]
                    for k in (
                        "gen_ai.operation.name",
                        "gen_ai.provider.name",
                        "gen_ai.request.model",
                        "gen_ai.response.model",
                        "error.type",
                    )
                    if k in span.attributes
                }
                self._duration.record(elapsed, labels)
                cost = span.attributes.get(COST_ATTRIBUTE)
                if self._cost is not None and cost is not None:
                    self._cost.add(cost, labels)
                for side in ("input", "output"):
                    value = span.attributes.get(f"gen_ai.usage.{side}_tokens")
                    if value is not None:
                        self._tokens.record(value, {**labels, "gen_ai.token.type": side})


_alias_modules(__name__, "core", "config", util=util)
