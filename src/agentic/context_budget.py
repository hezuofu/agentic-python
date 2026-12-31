from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, is_dataclass, replace
from typing import Any, Protocol

from .agent import Message
from .model import Model


class RequestTokenCounter(Protocol):
    def __call__(
        self,
        model: Model,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]],
        *,
        system: str | None,
    ) -> int: ...


class ContextBudgetExceeded(RuntimeError):
    def __init__(self, input_tokens: int, input_limit: int):
        self.input_tokens = input_tokens
        self.input_limit = input_limit
        super().__init__(
            f"Required model input uses {input_tokens} tokens by the configured counter "
            f"(limit: {input_limit})"
        )


def _json_size(value: Any) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            default=lambda item: asdict(item) if is_dataclass(item) else str(item),
        ).encode("utf-8", errors="surrogatepass")
    )


def _byte_estimate(model, messages, tools, *, system):
    # Count a provider-neutral projection, not application-only message metadata.
    return _json_size(
        {
            "system": system,
            "messages": [
                {
                    "role": message.role,
                    "content": message.content,
                    "name": message.name,
                    "tool_call_id": message.tool_call_id,
                    "tool_calls": message.metadata.get("tool_calls"),
                }
                for message in messages
            ],
            "tools": tools,
            **(
                {"response_format": response_format}
                if (response_format := getattr(model, "response_format", None)) is not None
                else {}
            ),
        }
    )


@dataclass(frozen=True, slots=True)
class ContextBudget:
    """Fit a model request without changing the conversation's stored messages."""

    max_tokens: int
    reserve_output_tokens: int = 0
    count_tokens: RequestTokenCounter = _byte_estimate

    def __post_init__(self):
        if type(self.max_tokens) is not int or self.max_tokens < 1:
            raise ValueError("max_tokens must be a positive integer")
        if (
            type(self.reserve_output_tokens) is not int
            or not 0 <= self.reserve_output_tokens < self.max_tokens
        ):
            raise ValueError("reserve_output_tokens must be non-negative and less than max_tokens")
        if not callable(self.count_tokens):
            raise TypeError("count_tokens must be callable")

    @property
    def input_limit(self) -> int:
        return self.max_tokens - self.reserve_output_tokens

    def fit(
        self,
        model: Model,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]],
        *,
        system: str | None,
        repair: Sequence[Message] = (),
    ) -> list[Message]:
        limit = self.input_limit

        def count(request):
            tokens = self.count_tokens(model, request, tools, system=system)
            if type(tokens) is not int or tokens < 0:
                raise ValueError("count_tokens must return a non-negative integer")
            return tokens

        candidate = list(messages) + list(repair)
        tokens = count(candidate)
        if tokens <= limit:
            return candidate

        # Repair messages are not history boundaries. Keep pinned messages in their
        # original positions even if an exchange around them is removed.
        latest = 0
        pinned = set()
        boundaries = [0]
        for index, message in enumerate(messages):
            if message.role == "system" or (
                message.role == "user" and message.metadata.get("context_memory")
            ):
                pinned.add(index)
            elif message.role == "user":
                latest = index
                if index:
                    boundaries.append(index)

        removed = set()

        def project():
            return [message for i, message in enumerate(candidate) if i not in removed]

        def trim(indices, tokens):
            results = [i for i in indices if candidate[i].role == "tool"]
            for i in sorted(results, key=lambda i: -_json_size(candidate[i].content)):
                original = candidate[i]
                marker = {"_context_budget": "tool result omitted"}
                content = json.dumps(marker) if isinstance(original.content, str) else marker
                candidate[i] = replace(original, content=content)
                reduced = count(project())
                if reduced >= tokens:
                    candidate[i] = original
                    continue
                tokens = reduced
                if tokens <= limit:
                    break
            return tokens

        for start, end in zip(boundaries, boundaries[1:], strict=False):
            tokens = trim(range(start, end), tokens)
            if tokens <= limit:
                return project()
            removed.update(i for i in range(start, end) if i not in pinned)
            tokens = count(project())
            if tokens <= limit:
                return project()

        tokens = trim(range(latest, len(messages)), tokens)
        if tokens <= limit:
            return project()
        raise ContextBudgetExceeded(tokens, limit)
