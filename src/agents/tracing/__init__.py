from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, TypedDict

from ..contracts import TurnTracer
from ..util import _alias_modules
from . import setup as util

if TYPE_CHECKING:
    from ..runner import RunResult
    from ..runtime import RunInvocation, RunNext

__all__ = [
    "Span",
    "TraceProcessor",
    "Tracer",
    "OTelProcessor",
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
        span = Span(name, attributes)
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
    span = tracer.start("agent.turn", **attributes)
    error = None
    try:
        yield
    except BaseException as exc:
        error = str(exc) or type(exc).__name__
        raise
    finally:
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
    def __init__(self, tracer=None):
        if tracer is None:
            try:
                from opentelemetry import trace as otel_trace
            except ImportError as exc:
                raise RuntimeError("Install opentelemetry-api to enable OTel") from exc
            tracer = otel_trace.get_tracer("agentic_framework")
        self.tracer = tracer
        self._active = {}

    def on_span_start(self, span):
        otel = self.tracer.start_span(
            span.name, attributes={k: str(v) for k, v in span.attributes.items()}
        )
        self._active[id(span)] = otel

    def on_span_end(self, span):
        otel = self._active.pop(id(span), None)
        if otel is not None:
            try:
                if span.error:
                    from opentelemetry.trace import Status, StatusCode

                    otel.set_status(Status(StatusCode.ERROR, span.error))
            finally:
                otel.end()


_alias_modules(__name__, "core", "config", util=util)
