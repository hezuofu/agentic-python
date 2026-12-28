"""Shared stdlib transport used by protocol-specific model adapters.

The adapters speak their vendor wire format directly; no vendor SDK is imported.
Every helper here is bounded by a byte budget and reports transport failures as
``ModelEndpointError`` so ``FallbackModel`` can classify them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Generator, Mapping
from typing import Any
from urllib.parse import urlsplit

from .fallback import ModelEndpointError

logger = logging.getLogger("agentic_framework.models.wire")


def validate_base_url(base_url: str) -> str:
    """Return the normalized base URL or raise ``ValueError``."""
    if not isinstance(base_url, str) or not base_url.startswith(("https://", "http://")):
        raise ValueError("base_url must be an http(s) URL")
    if not urlsplit(base_url).netloc:
        raise ValueError("base_url must include a host")
    return base_url.rstrip("/")


def _open(*, url: str, payload: Mapping[str, Any], headers: Mapping[str, str], timeout: float):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        return urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        exc.close()
        logger.error("Model endpoint returned HTTP %s", exc.code)
        raise ModelEndpointError(f"model HTTP {exc.code}", status_code=exc.code) from exc
    except urllib.error.URLError as exc:
        raise ModelEndpointError(
            f"model connection failed: {exc.reason}",
            transient=isinstance(exc.reason, (TimeoutError, ConnectionError)),
        ) from exc


def post_json(
    *,
    url: str,
    payload: Mapping[str, Any],
    headers: Mapping[str, str],
    timeout: float,
    max_response_bytes: int,
) -> dict[str, Any]:
    """POST a JSON body and return the decoded object."""
    with _open(url=url, payload=payload, headers=headers, timeout=timeout) as response:
        raw = response.read(max_response_bytes + 1)
    if len(raw) > max_response_bytes:
        raise ValueError("model response exceeded max_response_bytes")
    body = json.loads(raw.decode("utf-8"))
    if not isinstance(body, dict):
        raise ValueError("model response must be a JSON object")
    return body


def event_stream(
    *,
    url: str,
    payload: Mapping[str, Any],
    headers: Mapping[str, str],
    timeout: float,
    max_response_bytes: int,
) -> Generator[tuple[str, str], None, None]:
    """Yield ``(event, data)`` pairs from an SSE response."""
    with _open(url=url, payload=payload, headers=headers, timeout=timeout) as response:
        if response.headers.get_content_type() != "text/event-stream":
            raise ValueError("expected text/event-stream from model endpoint")
        event = ""
        data: list[str] = []
        remaining = max_response_bytes
        while raw_line := response.readline(remaining + 1):
            remaining -= len(raw_line)
            if remaining < 0:
                raise ValueError("model response exceeded max_response_bytes")
            line = raw_line.decode("utf-8").rstrip("\r\n")
            if not line:
                if data:
                    yield event, "\n".join(data)
                    event, data = "", []
                continue
            field, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if field == "event":
                event = value
            elif field == "data":
                data.append(value)
        if data:
            yield event, "\n".join(data)


async def astream(events: Generator[tuple[str, str], None, None]) -> AsyncIterator[tuple[str, str]]:
    """Iterate a blocking SSE generator without blocking the event loop.

    A blocking read already in flight finishes in the background after
    cancellation, bounded by the socket timeout, then closes the iterator.
    """
    loop = asyncio.get_running_loop()
    pending: asyncio.Future[tuple[str, str] | None] | None = None
    try:
        while True:
            pending = loop.run_in_executor(None, next, events, None)
            item = await asyncio.shield(pending)
            if item is None:
                return
            yield item
    finally:
        if pending is not None and not pending.done():

            def close_after_read(read: asyncio.Future[tuple[str, str] | None]) -> None:
                if not read.cancelled():
                    read.exception()
                events.close()

            pending.add_done_callback(close_after_read)
        else:
            if pending is not None and not pending.cancelled():
                pending.exception()
            events.close()
