from __future__ import annotations

from collections import deque


class RunStopped(RuntimeError):
    """A stop request was observed at a safe runtime boundary."""


class RunControl:
    """Bounded, single-event-loop steering and cooperative stop requests."""

    def __init__(self) -> None:
        self._messages: deque[str] = deque()
        self.stopped = False

    def steer(self, text: str) -> bool:
        if self.stopped or len(self._messages) >= 8:
            return False
        self._messages.append(text)
        return True

    def stop(self) -> None:
        self.stopped = True

    @property
    def pending(self) -> bool:
        return bool(self._messages)

    def check(self) -> None:
        if self.stopped:
            raise RunStopped("Run stopped")

    def drain(self) -> list[str]:
        self.check()
        messages = list(self._messages)
        self._messages.clear()
        return messages
