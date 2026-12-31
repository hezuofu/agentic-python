"""Deterministic test doubles for model-facing tests."""

from __future__ import annotations


class ScriptedModel:
    def __init__(self, responses):
        self._responses = list(responses)
        self._index = 0

    async def generate(self, messages, tools=(), *, system=None):
        if self._index >= len(self._responses):
            raise RuntimeError("ScriptedModel exhausted")
        item = self._responses[self._index]
        self._index += 1
        return item

    def assert_complete(self):
        if self._index != len(self._responses):
            raise AssertionError("unused scripted responses")
