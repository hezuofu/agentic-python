from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ..realtime import BufferedSession, SessionSink
from ..util import _alias_modules

if TYPE_CHECKING:
    from ..runtime import RunInvocation, RunNext, RunResult

__all__ = ["AudioFrame", "VoiceSession", "VoicePlugin"]


@dataclass(slots=True)
class AudioFrame:
    data: bytes
    sample_rate: int = 16000
    channels: int = 1
    format: str = "pcm16"


class VoiceSession(BufferedSession[AudioFrame]):
    kind = "voice"

    @property
    def frames(self) -> list[AudioFrame]:
        return self._items

    async def send(self, frame: AudioFrame) -> None:
        await super().send(frame)


@dataclass(frozen=True, slots=True)
class VoicePlugin:
    """Transcribe audio before running the agent; optionally speak completed answers."""

    transcribe: Callable[[AudioFrame], str | Awaitable[str]]
    synthesize: Callable[[str], AudioFrame | Awaitable[AudioFrame]] | None = None
    sink: SessionSink[AudioFrame] | None = None
    name = "voice"

    def __post_init__(self):
        if not callable(self.transcribe):
            raise TypeError("transcribe must be callable")
        if self.synthesize is not None or self.sink is not None:
            if not callable(self.synthesize) or not callable(getattr(self.sink, "send", None)):
                raise TypeError("Voice output requires synthesize and a sink with send()")

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        if isinstance(request.input, AudioFrame):
            text = self.transcribe(request.input)
            if inspect.isawaitable(text):
                text = await text
            if not isinstance(text, str):
                raise TypeError("transcribe must return str")
            request = replace(request, input=text)
        result = await call_next(request)
        if not result.state.paused and self.synthesize is not None and self.sink is not None:
            frame = self.synthesize(result.final_output)
            if inspect.isawaitable(frame):
                frame = await frame
            if not isinstance(frame, AudioFrame):
                raise TypeError("synthesize must return AudioFrame")
            await self.sink.send(frame)
        return result


_alias_modules(__name__, "core")
