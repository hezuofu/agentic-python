"""Compatibility constructors for the original message-based model API."""

from __future__ import annotations

from typing import Any, Literal

from .agent import Message, ModelResponse as _Response, ModelUsage, ToolCall as _Call
from .model import Model

__all__ = ["Message", "Model", "ModelResponse", "ModelUsage", "Role", "ToolCall"]
Role = Literal["system", "user", "assistant", "tool"]


class ToolCall(_Call):
    __slots__ = ()

    def __init__(self, id: str, name: str, arguments: dict[str, Any]):
        super().__init__(name=name, arguments=arguments, id=id)


class ModelResponse(_Response):
    __slots__ = ("message",)

    def __init__(
        self,
        message: Message | None = None,
        tool_calls: list[ToolCall] | None = None,
        raw: Any = None,
    ):
        super().__init__(
            text=message.content if message is not None else "",
            tool_calls=[] if tool_calls is None else list(tool_calls),
            raw=raw,
        )
        self.message = message
