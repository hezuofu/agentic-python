"""Local trace identity provider, replaceable by application integrations."""

from __future__ import annotations

import atexit
import threading
import uuid
from datetime import datetime, timezone
from typing import Protocol


class TraceProvider(Protocol):
    def time_iso(self) -> str: ...
    def gen_trace_id(self) -> str: ...
    def gen_span_id(self) -> str: ...
    def gen_group_id(self) -> str: ...


class LocalTraceProvider:
    def time_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def gen_trace_id(self) -> str:
        return "trace_" + uuid.uuid4().hex

    def gen_span_id(self) -> str:
        return "span_" + uuid.uuid4().hex[:24]

    def gen_group_id(self) -> str:
        return "group_" + uuid.uuid4().hex


GLOBAL_TRACE_PROVIDER: TraceProvider = LocalTraceProvider()
_lock = threading.Lock()


@atexit.register
def _shutdown_global_trace_provider() -> None:
    shutdown = getattr(GLOBAL_TRACE_PROVIDER, "shutdown", None)
    if callable(shutdown):
        shutdown()


def set_trace_provider(provider: TraceProvider) -> None:
    global GLOBAL_TRACE_PROVIDER
    with _lock:
        GLOBAL_TRACE_PROVIDER = provider


def get_trace_provider() -> TraceProvider:
    return GLOBAL_TRACE_PROVIDER


def time_iso() -> str:
    """Return the current time in ISO 8601 format."""
    return get_trace_provider().time_iso()


def gen_trace_id() -> str:
    """Generate a new trace ID."""
    return get_trace_provider().gen_trace_id()


def gen_span_id() -> str:
    """Generate a new span ID."""
    return get_trace_provider().gen_span_id()


def gen_group_id() -> str:
    """Generate a new group ID."""
    return get_trace_provider().gen_group_id()
