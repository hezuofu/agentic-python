from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import urllib.error
import urllib.request
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from ..agent import Message, ModelResponse, ModelUsage, ToolCall

logger = logging.getLogger("agentic_framework.models.http")


class ChatCompletionsHTTPModel:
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
        extra_headers: dict[str, str] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        extra_body: dict[str, Any] | None = None,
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
        if temperature is not None and not math.isfinite(temperature):
            raise ValueError("temperature must be finite")
        if max_tokens is not None and max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model.strip()
        self.timeout = timeout
        self.extra_headers = {
            key: value
            for key, value in (extra_headers or {}).items()
            if key.lower() not in {"authorization", "content-type"}
        }
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.extra_body = dict(extra_body or {})

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(base_url={self.base_url!r}, model={self.model!r}, "
            "api_key=<redacted>)"
        )

    @classmethod
    def from_env(
        cls, *, prefix: str = "AGENT_MODEL_", model: str | None = None
    ) -> ChatCompletionsHTTPModel:
        base_url = os.environ[f"{prefix}BASE_URL"]
        api_key = os.environ[f"{prefix}API_KEY"]
        selected_model = model or os.environ[f"{prefix}MODEL"]
        temperature = os.getenv(f"{prefix}TEMPERATURE")
        max_tokens = os.getenv(f"{prefix}MAX_TOKENS")
        return cls(
            base_url=base_url,
            api_key=api_key,
            model=selected_model,
            timeout=float(os.getenv(f"{prefix}TIMEOUT", "120")),
            temperature=float(temperature) if temperature is not None else None,
            max_tokens=int(max_tokens) if max_tokens is not None else None,
        )

    async def close(self) -> None:
        """Release adapter resources; the stdlib transport has no persistent client."""
        return None

    async def generate(
        self, messages: Sequence[Message], tools=(), *, system: str | None = None
    ) -> ModelResponse:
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
        reserved = {"model", "messages", "tools"}
        overlap = reserved.intersection(self.extra_body)
        if overlap:
            raise ValueError(
                f"extra_body cannot override reserved fields: {', '.join(sorted(overlap))}"
            )
        payload.update(self.extra_body)
        raw = await asyncio.to_thread(self._post, payload)
        return self._parse(raw)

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

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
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
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            exc.close()
            logger.error("Model endpoint returned HTTP %s", exc.code)
            raise RuntimeError(f"model HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"model connection failed: {exc.reason}") from exc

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
        usage = raw.get("usage") or {}
        if not isinstance(usage, dict):
            raise ValueError("invalid chat-completions response: usage must be an object")
        content = message.get("content")
        if content is not None and not isinstance(content, str | list):
            raise ValueError(
                "invalid chat-completions response: message content must be text or content parts"
            )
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
                requests=1, input_tokens=prompt_tokens, output_tokens=completion_tokens
            ),
            raw=raw,
            finish_reason=choice.get("finish_reason"),
        )
