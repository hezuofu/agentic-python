"""Anthropic Messages API adapter with native tool use and streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ..agent import Message, ModelResponse, ModelTextDelta, ModelUsage, ToolCall
from ..exceptions import ModelRefusalError
from .fallback import ModelEndpointError
from .wire import astream, event_stream, post_json, validate_base_url

_DEFAULT_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_DEFAULT_VERSION = "2023-06-01"
_STOP_REASONS = {"end_turn": "stop", "stop_sequence": "stop", "pause_turn": "stop"}
_FINISH_REASONS = {"tool_use": "tool_calls", "max_tokens": "length", **_STOP_REASONS}


def _text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            else:
                raise ValueError("unsupported message content part")
        return "".join(parts)
    return json.dumps(content, ensure_ascii=False)


def tool_schema(tool: dict[str, Any]) -> dict[str, Any]:
    """Accept the framework's flat schema or chat-completions shape."""
    if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
        tool = tool["function"]
    parameters = tool.get("parameters")
    if parameters is None:
        parameters = {"type": "object", "properties": {}}
    return {
        "name": tool["name"],
        "description": tool.get("description", "") or "",
        "parameters": parameters,
    }


class AnthropicMessagesModel:
    """Provider adapter for ``POST {base_url}/messages``."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.anthropic.com/v1",
        api_key: str,
        model: str,
        max_tokens: int = 4096,
        temperature: float | None = None,
        timeout: float = 120.0,
        max_response_bytes: int = _DEFAULT_MAX_RESPONSE_BYTES,
        anthropic_version: str = _DEFAULT_VERSION,
        extra_headers: dict[str, str] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not model.strip():
            raise ValueError("model must not be empty")
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        if timeout <= 0:
            raise ValueError("timeout must be a positive number")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be a positive integer")
        self.base_url = validate_base_url(base_url)
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.anthropic_version = anthropic_version
        self.extra_headers = {
            key: value
            for key, value in (extra_headers or {}).items()
            if key.lower() not in {"x-api-key", "content-type", "anthropic-version"}
        }
        self.extra_body = dict(extra_body or {})

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(base_url={self.base_url!r}, model={self.model!r}, "
            "api_key=<redacted>)"
        )

    async def close(self) -> None:
        """Release adapter resources; the stdlib transport keeps no client."""
        return None

    @property
    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": self.anthropic_version,
            **self.extra_headers,
        }

    def _payload(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]],
        system: str | None,
        *,
        stream: bool,
    ) -> dict[str, Any]:
        system_parts = [system] if system else []
        wire: list[dict[str, Any]] = []

        def append(role: str, blocks: list[dict[str, Any]]) -> None:
            if wire and wire[-1]["role"] == role:
                wire[-1]["content"].extend(blocks)
            else:
                wire.append({"role": role, "content": blocks})

        for message in messages:
            if message.role == "system":
                text = _text(message.content)
                if text:
                    system_parts.append(text)
            elif message.role == "tool":
                append(
                    "user",
                    [
                        {
                            "type": "tool_result",
                            "tool_use_id": message.tool_call_id or "",
                            "content": _text(message.content),
                        }
                    ],
                )
            elif message.role == "assistant":
                blocks: list[dict[str, Any]] = []
                text = _text(message.content)
                if text:
                    blocks.append({"type": "text", "text": text})
                for index, call in enumerate(message.metadata.get("tool_calls") or []):
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": getattr(call, "id", "") or f"toolu_{index}",
                            "name": getattr(call, "name", ""),
                            "input": getattr(call, "arguments", {}) or {},
                        }
                    )
                if blocks:
                    append("assistant", blocks)
            else:
                append("user", [{"type": "text", "text": _text(message.content)}])

        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": wire,
        }
        if system_parts:
            payload["system"] = "\n\n".join(part for part in system_parts if part)
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if tools:
            payload["tools"] = [
                {
                    "name": schema["name"],
                    "description": schema["description"],
                    "input_schema": schema["parameters"],
                }
                for schema in (tool_schema(tool) for tool in tools)
            ]
        if stream:
            payload["stream"] = True
        reserved = {"model", "max_tokens", "messages", "system", "tools", "stream"}
        overlap = reserved.intersection(self.extra_body)
        if overlap:
            raise ValueError(
                f"extra_body cannot override reserved fields: {', '.join(sorted(overlap))}"
            )
        payload.update(self.extra_body)
        return payload

    async def generate(
        self, messages: Sequence[Message], tools=(), *, system: str | None = None
    ) -> ModelResponse:
        raw = await asyncio.to_thread(
            post_json,
            url=f"{self.base_url}/messages",
            payload=self._payload(messages, tools, system, stream=False),
            headers=self._headers,
            timeout=self.timeout,
            max_response_bytes=self.max_response_bytes,
        )
        return self._parse(raw)

    async def stream(
        self, messages: Sequence[Message], tools=(), *, system: str | None = None
    ) -> AsyncIterator[ModelTextDelta | ModelResponse]:
        payload = self._payload(messages, tools, system, stream=True)
        events = event_stream(
            url=f"{self.base_url}/messages",
            payload=payload,
            headers=self._headers,
            timeout=self.timeout,
            max_response_bytes=self.max_response_bytes,
        )
        assembled = _MessageStream()
        async for event, data in astream(events):
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                raise ValueError("invalid anthropic stream payload") from None
            delta = assembled.add(event, chunk)
            if delta:
                yield ModelTextDelta(delta)
        yield assembled.finish()

    def with_output_schema(self, schema: dict[str, Any]) -> AnthropicMessagesModel:
        raise TypeError("Anthropic Messages does not expose native JSON schema output")

    @staticmethod
    def _parse(raw: dict[str, Any]) -> ModelResponse:
        if raw.get("type") == "error":
            raise ModelEndpointError("anthropic request failed")
        blocks = raw.get("content")
        if not isinstance(blocks, list):
            raise ValueError("invalid anthropic response: missing content")
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for block in blocks:
            if not isinstance(block, dict):
                raise ValueError("invalid anthropic response: content block must be an object")
            kind = block.get("type")
            if kind == "text":
                value = block.get("text")
                if not isinstance(value, str):
                    raise ValueError("invalid anthropic response: text must be a string")
                text_parts.append(value)
            elif kind == "tool_use":
                arguments = block.get("input") or {}
                if not isinstance(arguments, dict):
                    raise ValueError("invalid anthropic response: tool input must be an object")
                calls.append(
                    ToolCall(str(block.get("name", "")), arguments, str(block.get("id", "")))
                )
            elif kind in {"thinking", "redacted_thinking"}:
                continue
            else:
                raise ValueError(f"invalid anthropic response: unsupported block {kind!r}")
        stop = raw.get("stop_reason")
        if stop == "refusal":
            raise ModelRefusalError("model refused the request")
        return ModelResponse(
            text="".join(text_parts),
            tool_calls=calls,
            usage=_usage(raw.get("usage")),
            raw=raw,
            finish_reason=_FINISH_REASONS.get(str(stop), "stop"),
            response_id=raw["id"] if isinstance(raw.get("id"), str) else None,
            response_model=raw["model"] if isinstance(raw.get("model"), str) else None,
        )


def _usage(raw: Any) -> ModelUsage:
    if raw is None:
        return ModelUsage(requests=1)
    if not isinstance(raw, dict):
        raise ValueError("invalid anthropic response: usage must be an object")

    def count(name: str) -> int | None:
        value = raw.get(name)
        if value is None:
            return None
        if type(value) is not int or value < 0:
            raise ValueError(f"invalid anthropic usage: {name}")
        return value

    return ModelUsage(
        requests=1,
        input_tokens=count("input_tokens") or 0,
        output_tokens=count("output_tokens") or 0,
        reported_tokens=frozenset(
            name for name in ("input_tokens", "output_tokens") if raw.get(name) is not None
        ),
        cached_input_tokens=count("cache_read_input_tokens"),
        reasoning_output_tokens=None,
    )


class _MessageStream:
    """Assemble Anthropic stream events into one terminal response."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.calls: dict[int, dict[str, Any]] = {}
        self.usage: dict[str, int] = {}
        self.stop: str | None = None
        self.meta: dict[str, Any] = {}

    def add(self, event: str, chunk: dict[str, Any]) -> str:
        kind = chunk.get("type") or event
        if kind == "message_start":
            message = chunk.get("message") or {}
            for key in ("id", "model"):
                value = message.get(key)
                if isinstance(value, str) and value:
                    self.meta.setdefault(key, value)
            for key, value in (message.get("usage") or {}).items():
                if type(value) is int and value >= 0:
                    self.usage[key] = value
            return ""
        if kind == "content_block_start":
            index = chunk.get("index")
            if type(index) is not int:
                raise ValueError("invalid anthropic stream block index")
            block = chunk.get("content_block") or {}
            if block.get("type") == "tool_use":
                self.calls[index] = {
                    "id": block.get("id", ""),
                    "name": block.get("name", ""),
                    "parts": [],
                }
            return ""
        if kind == "content_block_delta":
            delta = chunk.get("delta") or {}
            if delta.get("type") == "text_delta":
                text = delta.get("text")
                if not isinstance(text, str):
                    raise ValueError("invalid anthropic stream text delta")
                self.text.append(text)
                return text
            if delta.get("type") == "input_json_delta":
                index = chunk.get("index")
                if type(index) is not int:
                    raise ValueError("invalid anthropic stream block index")
                entry = self.calls.get(index)
                if entry is None:
                    raise ValueError("anthropic stream sent tool arguments without a tool block")
                entry["parts"].append(delta.get("partial_json") or "")
                return ""
            if delta.get("type") in {"thinking_delta", "signature_delta"}:
                return ""
            raise ValueError("unexpected anthropic stream delta")
        if kind == "content_block_stop":
            return ""
        if kind == "message_delta":
            stop = (chunk.get("delta") or {}).get("stop_reason")
            if stop is not None:
                self.stop = stop
            for key, value in (chunk.get("usage") or {}).items():
                if type(value) is int and value >= 0:
                    self.usage[key] = value
            return ""
        if kind in {"message_stop", "ping"}:
            return ""
        if kind == "error":
            raise ModelEndpointError("anthropic stream error")
        raise ValueError(f"unexpected anthropic stream event: {kind}")

    def finish(self) -> ModelResponse:
        if self.stop is None:
            raise ValueError("anthropic stream disconnected before a stop reason")
        if self.stop == "refusal":
            raise ModelRefusalError("model refused the request")
        calls = []
        for index in sorted(self.calls):
            entry = self.calls[index]
            raw = "".join(entry["parts"])
            arguments = json.loads(raw) if raw else {}
            if not isinstance(arguments, dict):
                raise ValueError("tool-call arguments must decode to a JSON object")
            calls.append(ToolCall(entry["name"], arguments, entry["id"]))
        finish = _FINISH_REASONS.get(str(self.stop), "stop")
        if bool(calls) != (finish == "tool_calls"):
            raise ValueError("anthropic stream did not finish with a complete response")
        return ModelResponse(
            text="".join(self.text),
            tool_calls=calls,
            usage=_usage(self.usage),
            raw=self.meta,
            finish_reason=finish,
            response_id=self.meta.get("id"),
            response_model=self.meta.get("model"),
        )
