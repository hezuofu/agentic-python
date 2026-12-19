import os
from typing import Literal

import pytest
from pydantic import BaseModel

from agentic import (
    Agent,
    ChatCompletionsHTTPModel,
    JsonOutput,
    Runner,
)


class Line(BaseModel):
    amount: int


class Answer(BaseModel):
    lines: list[Line]
    note: str | None


class OtherAnswer(BaseModel):
    total: int


pytestmark = pytest.mark.integration


@pytest.mark.skipif(not os.getenv("AGENTIC_LIVE_MODEL"), reason="Opt-in live provider smoke test")
@pytest.mark.parametrize("streamed", [False, True])
async def test_live_native_schema(monkeypatch, streamed):
    from dotenv import dotenv_values

    class Probe(BaseModel):
        marker: Literal["native-schema-sentinel"]
        total: int

    for name, value in dotenv_values(".env").items():
        if name.startswith("AGENT_MODEL_") and value is not None:
            monkeypatch.setenv(name, value)
    agent = Agent(
        "native",
        model=ChatCompletionsHTTPModel.from_env(),
        output_codec=JsonOutput(Probe, native=True),
    )
    prompt = "Return the sum of 19 and 23 in total, and set marker to 'prompt-only'."
    if streamed:
        stream_result = Runner.run_streamed(agent, prompt, max_output_repairs=0)
        async for _ in stream_result.stream_events():
            pass
        assert stream_result.final is not None
        result = stream_result.final
    else:
        result = await Runner.run(agent, prompt, max_output_repairs=0)
    assert result.final_output == Probe(marker="native-schema-sentinel", total=42)
