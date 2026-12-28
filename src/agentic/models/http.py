from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import sys
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Generator, Sequence
from copy import copy, deepcopy
from typing import Any
from urllib.parse import urlsplit

from ..agent import Message, ModelResponse, ModelTextDelta, ModelUsage, ToolCall
from ..exceptions import ModelRefusalError
from .fallback import ModelEndpointError

logger = logging.getLogger("agentic_framework.models.http")
_DEFAULT_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class ChatCompletionsModel:
    """Provider-neutral HTTP adapter for Chat Completions-compatible endpoints.

    It implements the wire format directly with the Python standard library; no
    vendor SDK is imported. The endpoint must expose ``/chat/completions``.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 120.0,
        max_response_bytes: int = _DEFAULT_MAX_RESPONSE_BYTES,
        extra_headers: dict[str, str] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
        provider_name: str | None = None,
    ):
        if not base_url.startswith(("https://", "http://")):
            raise ValueError("base_url must be an http(s) URL")
        parsed_url = urlsplit(base_url)
        if not parsed_url.netloc:
            raise ValueError("base_url must include a host")
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not model.strip():
            raise ValueError("model must not be empty")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a finite positive number")
        if type(max_response_bytes) is not int or not 1 <= max_response_bytes < sys.maxsize:
            raise ValueError("max_response_bytes must be a positive integer below sys.maxsize")
        if temperature is not None and not math.isfinite(temperature):
            raise ValueError("temperature must be finite")
        if max_tokens is not None and max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.provider_name = provider_name.strip() if provider_name else None
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.extra_headers = {
            key: value
            for key, value in (extra_headers or {}).items()
            if key.lower() not in {"authorization", "content-type"}
        }
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_body = dict(extra_body or {})
        self._response_format: dict[str, Any] | None = None

    @property
    def response_format(self) -> dict[str, Any] | None:
        return deepcopy(self._response_format)

    def with_output_schema(self, schema: dict[str, Any]) -> ChatCompletionsModel:
        if "response_format" in self.extra_body:
            raise ValueError("Native JSON output conflicts with extra_body response_format")
        bound = copy(self)
        bound._response_format = {
            "type": "json_schema",
            "json_schema": {"name": "final_output", "strict": True, "schema": deepcopy(schema)},
        }
        return bound

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(base_url={self.base_url!r}, model={self.model!r}, "
            "api_key=<redacted>)"
        )

    @classmethod
    def from_env(
        cls, *, prefix: str = "AGENT_MODEL_", model: str | None = None
    ) -> ChatCompletionsModel:
        base_url = os.environ[f"{prefix}BASE_URL"]
        api_key = os.environ[f"{prefix}API_KEY"]
        selected_model = model or os.environ[f"{prefix}MODEL"]
        temperature = os.getenv(f"{prefix}TEMPERATURE", "").strip()
        max_tokens = os.getenv(f"{prefix}MAX_TOKENS", "").strip()
        return cls(
            base_url=base_url,
            api_key=api_key,
            model=selected_model,
            timeout=float(os.getenv(f"{prefix}TIMEOUT", "").strip() or "120"),
            max_response_bytes=int(
                os.getenv(f"{prefix}MAX_RESPONSE_BYTES", "").strip() or _DEFAULT_MAX_RESPONSE_BYTES
            ),
            temperature=float(temperature) if temperature else None,
            max_tokens=int(max_tokens) if max_tokens else None,
            provider_name=os.getenv(f"{prefix}PROVIDER_NAME"),
        )

    async def close(self) -> None:
        """Release adapter resources; the stdlib transport has no persistent client."""
        return None

    async def generate(
        self, messages: Sequence[Message], tools=(), *, system: str | None = None
    ) -> ModelResponse:
        raw = await asyncio.to_thread(self._post, self._payload(messages, tools, system))
        response = self._parse(raw)
        if self._response_format is not None and response.finish_reason in {
            "length",
            "content_filter",
        }:
            raise ValueError("Native JSON output did not finish with a complete response")
        return response

    def _payload(self, messages, tools, system) -> dict[str, Any]:
        wire_messages = []
        if system:
            wire_messages.append({"role": "system", "content": system})
        for message in messages:
            content = message.content
            if message.role == "tool" and not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)
            item = {"role": message.role, "content": content}
            if message.name:
                item["name"] = message.name
            if message.tool_call_id:
                item["tool_call_id"] = message.tool_call_id
            tool_calls = message.metadata.get("tool_calls")
            if message.role == "assistant" and tool_calls:
                item["tool_calls"] = [self._tool_call_to_wire(call) for call in tool_calls]
            wire_messages.append(item)
        payload: dict[str, Any] = {"model": self.model, "messages": wire_messages}
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if tools:
            payload["tools"] = [self._normalize_tool_schema(tool) for tool in tools]
        reserved = {"model", "messages", "tools", "stream"}
        if self._response_format is not None:
            reserved.add("response_format")
            payload["response_format"] = self.response_format
        overlap = reserved.intersection(self.extra_body)
        if overlap:
            raise ValueError(
                f"extra_body cannot override reserved fields: {', '.join(sorted(overlap))}"
            )
        payload.update(self.extra_body)
        return payload

    async def stream(
        self, messages: Sequence[Message], tools=(), *, system: str | None = None
    ) -> AsyncIterator[ModelTextDelta | ModelResponse]:
        payload = self._payload(messages, tools, system)
        payload["stream"] = True
        payload.setdefault("stream_options", {"include_usage": True})
        chunks = self._stream_data(payload)
        assembled = _ChatStream()
        loop = asyncio.get_running_loop()
        pending: asyncio.Future[str | None] | None = None
        try:
            while True:
                pending = loop.run_in_executor(None, next, chunks, None)
                data = await asyncio.shield(pending)
                if data is None:
                    raise ValueError("chat-completions stream disconnected before [DONE]")
                if data == "[DONE]":
                    break
                delta = assembled.add(json.loads(data))
                if delta:
                    yield ModelTextDelta(delta)
        finally:
            if pending is not None and not pending.done():
                # The blocking read still owns the iterator. Close once that read returns.
                def close_after_read(read: asyncio.Future[str | None]) -> None:
                    if not read.cancelled():
                        read.exception()
                    chunks.close()

                pending.add_done_callback(close_after_read)
            else:
                if pending is not None and not pending.cancelled():
                    pending.exception()
                chunks.close()
        yield self._parse(assembled.finish())

    @staticmethod
    def _normalize_tool_schema(tool: dict[str, Any]) -> dict[str, Any]:
        """Accept the framework's flat schema and emit standard chat-completions shape."""
        if tool.get("type") == "function" and "function" in tool:
            return tool
        function = {
            "name": tool["name"],
            "description": tool.get("description", ""),
            "parameters": tool.get("parameters", {"type": "object", "properties": {}}),
        }
        if "strict" in tool:
            function["strict"] = tool["strict"]
        return {"type": "function", "function": function}

    def _open(self, payload: dict[str, Any]):
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                **self.extra_headers,
            },
            method="POST",
        )
        try:
            return urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            exc.close()
            logger.error("Model endpoint returned HTTP %s", exc.code)
            raise ModelEndpointError(f"model HTTP {exc.code}", status_code=exc.code) from exc
        except urllib.error.URLError as exc:
            raise ModelEndpointError(
                f"model connection failed: {exc.reason}",
                transient=isinstance(exc.reason, (TimeoutError, ConnectionError)),
            ) from exc

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._open(payload) as response:
            raw = response.read(self.max_response_bytes + 1)
            if len(raw) > self.max_response_bytes:
                raise ValueError("Model response exceeded max_response_bytes")
            body: dict[str, Any] = json.loads(raw.decode("utf-8"))
            return body

    def _stream_data(self, payload: dict[str, Any]) -> Generator[str, None, None]:
        with self._open(payload) as response:
            if response.headers.get_content_type() != "text/event-stream":
                raise ValueError("expected text/event-stream from chat-completions endpoint")
            data: list[str] = []
            remaining = self.max_response_bytes
            while raw_line := response.readline(remaining + 1):
                remaining -= len(raw_line)
                if remaining < 0:
                    raise ValueError("Model response exceeded max_response_bytes")
                line = raw_line.decode("utf-8").rstrip("\r\n")
                if not line:
                    if data:
                        yield "\n".join(data)
                        data.clear()
                    continue
                field, _, value = line.partition(":")
                if field == "data":
                    data.append(value.removeprefix(" "))

    @staticmethod
    def _tool_call_to_wire(call: Any) -> dict[str, Any]:
        return {
            "id": getattr(call, "id", ""),
            "type": "function",
            "function": {
                "name": getattr(call, "name", ""),
                "arguments": json.dumps(getattr(call, "arguments", {}), ensure_ascii=False),
            },
        }

    @staticmethod
    def _parse(raw: dict[str, Any]) -> ModelResponse:
        choices = raw.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("invalid chat-completions response: missing choices")
        choice = choices[0]
        if not isinstance(choice, dict):
            raise ValueError("invalid chat-completions response: choice must be an object")
        message = choice.get("message")
        if not isinstance(message, dict):
            raise ValueError("invalid chat-completions response: choice message must be an object")
        refusal = message.get("refusal")
        if isinstance(refusal, str) and refusal:
            raise ModelRefusalError(refusal)
        calls = []
        raw_calls = message.get("tool_calls") or []
        if not isinstance(raw_calls, list):
            raise ValueError("invalid chat-completions response: tool_calls must be a list")
        for call in raw_calls:
            if not isinstance(call, dict):
                raise ValueError("invalid chat-completions response: tool call must be an object")
            fn = call.get("function") or {}
            if not isinstance(fn, dict):
                raise ValueError(
                    "invalid chat-completions response: tool function must be an object"
                )
            arguments = fn.get("arguments", {})
            if isinstance(arguments, str):
                arguments = json.loads(arguments or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("tool-call arguments must decode to a JSON object")
            calls.append(ToolCall(fn.get("name", ""), arguments, call.get("id", "")))
        usage = raw.get("usage")
        if usage is None:
            usage = {}
        if not isinstance(usage, dict):
            raise ValueError("invalid chat-completions response: usage must be an object")
        content = message.get("content")
        if content is not None and not isinstance(content, str | list):
            raise ValueError(
                "invalid chat-completions response: message content must be text or content parts"
            )
        if isinstance(content, list):
            text_parts: list[str] = []
            refusal_parts: list[str] = []
            for part in content:
                if isinstance(part, dict):
                    if part.get("type") == "text" and isinstance(part.get("text"), str):
                        text_parts.append(part["text"])
                        continue
                    if part.get("type") == "refusal" and isinstance(part.get("refusal"), str):
                        refusal_parts.append(part["refusal"])
                        continue
                raise ValueError("invalid chat-completions response: invalid content part")
            if refusal_text := "".join(refusal_parts):
                raise ModelRefusalError(refusal_text)
            content = "".join(text_parts)
        prompt_tokens = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)
        if (
            not isinstance(prompt_tokens, int)
            or isinstance(prompt_tokens, bool)
            or prompt_tokens < 0
            or not isinstance(completion_tokens, int)
            or isinstance(completion_tokens, bool)
            or completion_tokens < 0
        ):
            raise ValueError(
                "invalid chat-completions response: token counts must be non-negative integers"
            )
        return ModelResponse(
            text=content or "",
            tool_calls=calls,
            usage=ModelUsage(
                requests=1,
                input_tokens=prompt_tokens,
                output_tokens=completion_tokens,
                reported_tokens=frozenset(
                    key
                    for key, wire in (
                        ("input_tokens", "prompt_tokens"),
                        ("output_tokens", "completion_tokens"),
                    )
                    if wire in usage
                ),
                cached_input_tokens=_parse_token_detail(
                    usage, "prompt_tokens_details", "cached_tokens", prompt_tokens
                ),
                reasoning_output_tokens=_parse_token_detail(
                    usage, "completion_tokens_details", "reasoning_tokens", completion_tokens
                ),
            ),
            raw=raw,
            finish_reason=choice.get("finish_reason"),
            response_id=raw["id"] if isinstance(raw.get("id"), str) else None,
            response_model=raw["model"] if isinstance(raw.get("model"), str) else None,
        )


ChatCompletionsHTTPModel = ChatCompletionsModel


def _parse_token_detail(usage: dict[str, Any], group: str, field: str, total: int) -> int | None:
    details = usage.get(group)
    if details is None:
        return None
    if not isinstance(details, dict):
        raise ValueError(f"invalid chat-completions response: {group} must be an object")
    count = details.get(field)
    if count is None:
        return None
    if type(count) is not int or not 0 <= count <= total:
        raise ValueError(
            f"invalid chat-completions response: {group}.{field} must be a non-negative "
            "integer no greater than its token total"
        )
    return count


class _ChatStream:
    def __init__(self) -> None:
        self.text: list[str] = []
        self.refusal: list[str] = []
        self.calls: dict[int, dict[str, list[str]]] = {}
        self.usage: dict[str, Any] = {}
        self.reason: str | None = None
        self.metadata: dict[str, str] = {}

    def add(self, chunk: Any) -> str:
        if not isinstance(chunk, dict):
            raise ValueError("invalid chat-completions stream chunk")
        if chunk.get("error") is not None:
            raise RuntimeError("model reported a chat-completions stream error")
        for key in ("id", "model"):
            value = chunk.get(key)
            if isinstance(value, str) and value:
                self.metadata.setdefault(key, value)
        usage = chunk.get("usage")
        if usage is not None:
            if not isinstance(usage, dict):
                raise ValueError("invalid chat-completions stream usage")
            self.usage = usage
        choices = chunk.get("choices")
        if not isinstance(choices, list):
            raise ValueError("invalid chat-completions stream choices")
        text = ""
        for choice in choices:
            if not isinstance(choice, dict):
                raise ValueError("invalid chat-completions stream choice")
            if choice.get("index", 0) != 0:
                continue
            delta = choice.get("delta")
            if self.reason is not None:
                if usage is not None and delta == {} and choice.get("finish_reason") is None:
                    continue
                raise ValueError("unexpected chat-completions choice delta")
            if not isinstance(delta, dict):
                raise ValueError("unexpected chat-completions choice delta")
            refusal = delta.get("refusal")
            if refusal is not None:
                if not isinstance(refusal, str):
                    raise ValueError("chat-completions refusal delta must be a string")
                self.refusal.append(refusal)
            content = delta.get("content")
            if content is not None:
                if not isinstance(content, str):
                    raise ValueError("chat-completions text delta must be a string")
                self.text.append(content)
                text += content
            calls = delta.get("tool_calls")
            if calls is not None:
                if not isinstance(calls, list):
                    raise ValueError("invalid chat-completions tool deltas")
                for call in calls:
                    self._add_call(call)
            reason = choice.get("finish_reason")
            if reason is not None:
                if not isinstance(reason, str):
                    raise ValueError("invalid chat-completions finish reason")
                self.reason = reason
        return text

    def _add_call(self, call: Any) -> None:
        index = call.get("index") if isinstance(call, dict) else None
        if type(index) is not int or index < 0:
            raise ValueError("invalid chat-completions tool index")
        fn = call.get("function", {})
        if not isinstance(fn, dict) or call.get("type") not in (None, "function"):
            raise ValueError("invalid chat-completions function delta")
        target = self.calls.setdefault(index, {k: [] for k in ("id", "name", "arguments")})
        for key, source in (("id", call), ("name", fn), ("arguments", fn)):
            fragment = source.get(key)
            if fragment is not None:
                if not isinstance(fragment, str):
                    raise ValueError("chat-completions function fragments must be text")
                target[key].append(fragment)

    def finish(self) -> dict[str, Any]:
        refusal = "".join(self.refusal)
        if refusal:
            raise ModelRefusalError(refusal)
        if self.reason not in ("stop", "tool_calls") or bool(self.calls) != (
            self.reason == "tool_calls"
        ):
            raise ValueError("chat-completions stream did not finish with a complete response")
        calls = []
        for index in sorted(self.calls):
            fields = {key: "".join(values) for key, values in self.calls[index].items()}
            if not all(fields.values()):
                raise ValueError("incomplete chat-completions tool call")
            calls.append({"id": fields.pop("id"), "function": fields})
        message = {"content": "".join(self.text), "tool_calls": calls}
        return {
            **self.metadata,
            "choices": [{"message": message, "finish_reason": self.reason}],
            "usage": self.usage,
        }
