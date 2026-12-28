"""OpenAI Responses API adapter with native tool calls and streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ..agent import Message, ModelResponse, ModelTextDelta, ModelUsage, ToolCall
from ..exceptions import ModelRefusalError
from .anthropic import _text
from .fallback import ModelEndpointError
from .wire import astream, event_stream, post_json, validate_base_url

_DEFAULT_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class ResponsesModel:
    """Provider adapter for ``POST {base_url}/responses``."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com/v1",
        api_key: str,
        model: str,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        timeout: float = 120.0,
        max_response_bytes: int = _DEFAULT_MAX_RESPONSE_BYTES,
        instructions: str | None = None,
        extra_headers: dict[str, str] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not model.strip():
            raise ValueError("model must not be empty")
        if max_output_tokens is not None and max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        if timeout <= 0:
            raise ValueError("timeout must be a positive number")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be a positive integer")
        self.base_url = validate_base_url(base_url)
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.max_output_tokens = max_output_tokens
        self.temperature = temperature
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.instructions = instructions
        self.extra_headers = {
            key: value
            for key, value in (extra_headers or {}).items()
            if key.lower() not in {"authorization", "content-type"}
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
        return {"Authorization": f"Bearer {self.api_key}", **self.extra_headers}

    def _payload(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]],
        system: str | None,
        *,
        stream: bool,
    ) -> dict[str, Any]:
        instructions = [part for part in (self.instructions, system) if part]
        items: list[dict[str, Any]] = []
        for message in messages:
            if message.role == "system":
                text = _text(message.content)
                if text:
                    instructions.append(text)
                continue
            if message.role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.tool_call_id or "",
                        "output": _text(message.content),
                    }
                )
                continue
            if message.role == "assistant":
                text = _text(message.content)
                if text:
                    items.append(
                        {
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": text}],
                        }
                    )
                for index, call in enumerate(message.metadata.get("tool_calls") or []):
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": getattr(call, "id", "") or f"call_{index}",
                            "name": getattr(call, "name", ""),
                            "arguments": json.dumps(
                                getattr(call, "arguments", {}) or {}, ensure_ascii=False
                            ),
                        }
                    )
                continue
            items.append(
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": _text(message.content)}],
                }
            )

        payload: dict[str, Any] = {"model": self.model, "input": items}
        if instructions:
            payload["instructions"] = "\n\n".join(instructions)
        if self.max_output_tokens is not None:
            payload["max_output_tokens"] = self.max_output_tokens
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if tools:
            payload["tools"] = [_tool(tool) for tool in tools]
        if stream:
            payload["stream"] = True
        reserved = {
            "model",
            "input",
            "instructions",
            "tools",
            "stream",
            "max_output_tokens",
            "temperature",
        }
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
            url=f"{self.base_url}/responses",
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
            url=f"{self.base_url}/responses",
            payload=payload,
            headers=self._headers,
            timeout=self.timeout,
            max_response_bytes=self.max_response_bytes,
        )
        terminal: dict[str, Any] | None = None
        refusal: list[str] = []
        async for event, data in astream(events):
            if data == "[DONE]":
                continue
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                raise ValueError("invalid responses stream payload") from None
            kind = chunk.get("type") or event or ""
            if kind == "response.output_text.delta":
                delta = chunk.get("delta")
                if not isinstance(delta, str):
                    raise ValueError("invalid responses text delta")
                if delta:
                    yield ModelTextDelta(delta)
            elif kind == "response.refusal.delta":
                refusal.append(str(chunk.get("delta") or ""))
            elif kind in {"response.completed", "response.incomplete", "response.failed"}:
                response = chunk.get("response")
                if not isinstance(response, dict):
                    raise ValueError("responses terminal event carried no response object")
                status = kind.removeprefix("response.")
                if terminal is not None or response.get("status", status) != status:
                    raise ValueError("inconsistent responses terminal event")
                terminal = {**response, "status": status}
            elif kind == "error":
                raise ModelEndpointError("responses stream error")
            elif kind.startswith("response.") or kind == "":
                continue
            else:
                raise ValueError(f"unexpected responses stream event: {kind}")
        if terminal is None:
            raise ValueError("responses stream disconnected before completion")
        if refusal:
            raise ModelRefusalError("".join(refusal))
        return_response = self._parse(terminal)
        yield return_response

    def with_output_schema(self, schema: dict[str, Any]) -> ResponsesModel:
        from copy import copy

        clone = copy(self)
        body = dict(self.extra_body)
        body["text"] = {"format": {"type": "json_schema", "name": "final_output", "schema": schema}}
        clone.extra_body = body
        return clone

    @staticmethod
    def _parse(raw: dict[str, Any]) -> ModelResponse:
        status = raw.get("status")
        if raw.get("error") is not None or status == "failed":
            raise ModelEndpointError("responses request failed")
        output = raw.get("output")
        if not isinstance(output, list):
            raise ValueError("invalid responses payload: missing output")
        text_parts: list[str] = []
        refusals: list[str] = []
        calls: list[ToolCall] = []
        for item in output:
            if not isinstance(item, dict):
                raise ValueError("invalid responses payload: output item must be an object")
            kind = item.get("type")
            if kind == "message":
                for part in item.get("content") or []:
                    if not isinstance(part, dict):
                        raise ValueError(
                            "invalid responses payload: content part must be an object"
                        )
                    if part.get("type") == "output_text":
                        value = part.get("text")
                        if not isinstance(value, str):
                            raise ValueError(
                                "invalid responses payload: output text must be a string"
                            )
                        text_parts.append(value)
                    elif part.get("type") == "refusal":
                        refusals.append(str(part.get("refusal") or ""))
                    else:
                        raise ValueError("invalid responses payload: unsupported content part")
            elif kind == "function_call":
                if status != "completed" or item.get("status", "completed") != "completed":
                    raise ValueError("responses tool calls require a complete response and item")
                arguments = item.get("arguments") or "{}"
                if isinstance(arguments, str):
                    arguments = json.loads(arguments or "{}")
                if not isinstance(arguments, dict):
                    raise ValueError("tool-call arguments must decode to a JSON object")
                calls.append(
                    ToolCall(str(item.get("name", "")), arguments, str(item.get("call_id", "")))
                )
            elif kind in {
                "reasoning",
                "web_search_call",
                "file_search_call",
                "image_generation_call",
            }:
                continue
            else:
                raise ValueError(f"invalid responses payload: unsupported item {kind!r}")
        if refusals:
            raise ModelRefusalError("".join(refusals))
        finish = "tool_calls" if calls else ("length" if status == "incomplete" else "stop")
        return ModelResponse(
            text="".join(text_parts),
            tool_calls=calls,
            usage=_usage(raw.get("usage")),
            raw=raw,
            finish_reason=finish,
            response_id=raw["id"] if isinstance(raw.get("id"), str) else None,
            response_model=raw["model"] if isinstance(raw.get("model"), str) else None,
        )


ResponsesHTTPModel = ResponsesModel


def _tool(tool: dict[str, Any]) -> dict[str, Any]:
    if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
        tool = tool["function"]
    entry: dict[str, Any] = {
        "type": "function",
        "name": tool["name"],
        "description": tool.get("description", "") or "",
        "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
    }
    if "strict" in tool:
        entry["strict"] = bool(tool["strict"])
    return entry


def _usage(raw: Any) -> ModelUsage:
    if raw is None:
        return ModelUsage(requests=1)
    if not isinstance(raw, dict):
        raise ValueError("invalid responses payload: usage must be an object")

    def count(value: Any, label: str) -> int | None:
        if value is None:
            return None
        if type(value) is not int or value < 0:
            raise ValueError(f"invalid responses usage: {label}")
        return value

    def detail(group: str, field: str) -> int | None:
        nested = raw.get(group)
        if nested is None:
            return None
        if not isinstance(nested, dict):
            raise ValueError(f"invalid responses usage: {group}")
        return count(nested.get(field), field)

    return ModelUsage(
        requests=1,
        input_tokens=count(raw.get("input_tokens"), "input_tokens") or 0,
        output_tokens=count(raw.get("output_tokens"), "output_tokens") or 0,
        reported_tokens=frozenset(
            name for name in ("input_tokens", "output_tokens") if raw.get(name) is not None
        ),
        cached_input_tokens=detail("input_tokens_details", "cached_tokens"),
        reasoning_output_tokens=detail("output_tokens_details", "reasoning_tokens"),
    )
