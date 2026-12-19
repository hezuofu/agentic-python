import asyncio
import json
import os
from typing import Literal

import pytest
from pydantic import BaseModel

from agentic import (
    Agent,
    ChatCompletionsHTTPModel,
    ContextBudget,
    ContextBudgetExceeded,
    JsonOutput,
    Runner,
    ScriptedModel,
    function_tool,
)
from agentic.exceptions import ModelRefusalError


class Line(BaseModel):
    amount: int


class Answer(BaseModel):
    lines: list[Line]
    note: str | None


class OtherAnswer(BaseModel):
    total: int


def model(**options):
    return ChatCompletionsHTTPModel(
        base_url="http://localhost", api_key="unused", model="fixture", **options
    )


@pytest.mark.parametrize("streamed", [False, True])
async def test_native_output_tool_and_repair_turns(monkeypatch, streamed):
    requests = []
    tool_call = {
        "id": "call-1",
        "type": "function",
        "function": {"name": "lookup", "arguments": "{}"},
    }
    replies = iter(
        [
            ({"tool_calls": [tool_call]}, "tool_calls"),
            ({"content": '{"lines":[{"amount":4,"extra":1}],"note":null}'}, "stop"),
            ({"content": '{"lines":[{"amount":4}],"note":null}'}, "stop"),
        ]
    )

    def generate(self, payload):
        requests.append(payload)
        message, finish = next(replies)
        return {"choices": [{"message": message, "finish_reason": finish}]}

    def stream(self, payload):
        choice = generate(self, payload)["choices"][0]
        delta = choice["message"]
        if "tool_calls" in delta:
            delta = {"tool_calls": [{"index": 0, **tool_call}]}
        yield json.dumps({"choices": [{"delta": delta, "finish_reason": choice["finish_reason"]}]})
        yield "[DONE]"

    monkeypatch.setattr(ChatCompletionsHTTPModel, "_post", generate)
    monkeypatch.setattr(ChatCompletionsHTTPModel, "_stream_data", stream)

    @function_tool
    def lookup() -> int:
        return 4

    adapter = model()
    agent = Agent(
        "native", model=adapter, tools=[lookup], output_codec=JsonOutput(Answer, native=True)
    )
    if streamed:
        stream_result = Runner.run_streamed(agent, "look up the amount")
        events = [event async for event in stream_result.stream_events()]
        assert not any(event.type == "raw_response_event" for event in events)
        assert stream_result.final is not None
        result = stream_result.final
    else:
        result = await Runner.run(agent, "look up the amount")
    assert result.final_output == Answer(lines=[Line(amount=4)], note=None)
    assert result.usage["output_repairs"] == 1
    assert len(requests) == 3
    fmt = requests[0]["response_format"]
    assert fmt["type"] == "json_schema" and fmt["json_schema"]["strict"] is True
    schema = fmt["json_schema"]["schema"]
    assert schema["required"] == ["lines", "note"]
    assert schema["$defs"]["Line"]["additionalProperties"] is False
    assert all(req["response_format"] == fmt for req in requests)
    assert requests[1]["messages"][-1]["role"] == "tool"
    assert "tools" not in requests[2]
    assert adapter.response_format is None


async def test_shared_model_keeps_schema_per_run(monkeypatch):
    def generate(self, payload):
        schema = payload.get("response_format", {}).get("json_schema", {}).get("schema", {})
        text = {
            "Answer": '{"lines":[],"note":null}',
            "OtherAnswer": '{"total":4}',
            None: "plain",
        }[schema.get("title")]
        return {"choices": [{"message": {"content": text}}]}

    monkeypatch.setattr(ChatCompletionsHTTPModel, "_post", generate)
    agent = Agent("shared", model=model())
    first, second, plain = await asyncio.gather(
        Runner.run(agent, "first", output_codec=JsonOutput(Answer, native=True)),
        Runner.run(agent, "second", output_codec=JsonOutput(OtherAnswer, native=True)),
        Runner.run(agent, "plain"),
    )
    assert first.final_output == Answer(lines=[], note=None)
    assert second.final_output == OtherAnswer(total=4)
    assert plain.final_output == "plain"


async def test_native_output_accepts_nonstreamed_text_parts(monkeypatch):
    def generate(self, payload):
        parts = [
            {"type": "text", "text": '{"total":'},
            {"type": "text", "text": "4}"},
        ]
        return {"choices": [{"message": {"content": parts}, "finish_reason": "stop"}]}

    monkeypatch.setattr(ChatCompletionsHTTPModel, "_post", generate)
    codec = JsonOutput(OtherAnswer, native=True)
    result = await Runner.run(Agent("native", model=model(), output_codec=codec), "go")
    assert result.final_output == OtherAnswer(total=4)


@pytest.mark.parametrize("mode", ["message", "parts", "stream"])
async def test_refusal_does_not_enter_format_repair(monkeypatch, mode):
    calls = []

    def generate(self, payload):
        calls.append(payload)
        message = {"refusal": "Cannot answer"}
        if mode == "parts":
            message = {
                "content": [
                    {"type": "refusal", "refusal": "Cannot"},
                    {"type": "refusal", "refusal": " answer"},
                ]
            }
        return {"choices": [{"message": message}]}

    def stream(self, payload):
        calls.append(payload)
        for text in ("Cannot", " answer"):
            yield json.dumps({"choices": [{"delta": {"refusal": text}}]})
        yield '{"choices":[{"delta":{},"finish_reason":"stop"}]}'
        yield "[DONE]"

    monkeypatch.setattr(ChatCompletionsHTTPModel, "_post", generate)
    monkeypatch.setattr(ChatCompletionsHTTPModel, "_stream_data", stream)
    agent = Agent("refuses", model=model(), output_codec=JsonOutput(Answer, native=True))
    with pytest.raises(ModelRefusalError, match="Cannot answer"):
        if mode == "stream":
            result = Runner.run_streamed(agent, "go")
            async for _ in result.stream_events():
                pass
        else:
            await Runner.run(agent, "go")
    assert len(calls) == 1


async def test_native_output_rejects_incompatible_runs_before_request():
    codec = JsonOutput(Answer, native=True)
    for adapter, error, message in (
        (ScriptedModel([]), TypeError, "with_output_schema"),
        (model(extra_body={"response_format": {}}), ValueError, "conflicts"),
        (model(), ContextBudgetExceeded, "Required model input"),
    ):
        with pytest.raises(error, match=message):
            await Runner.run(
                Agent("native", model=adapter, output_codec=codec),
                "go",
                context_budget=ContextBudget(300),
            )


def test_native_output_rejects_non_object_and_open_maps():
    with pytest.raises(ValueError, match="object at the root"):
        JsonOutput(list[int], native=True)
    with pytest.raises(ValueError, match="open maps"):
        JsonOutput(dict[str, int], native=True)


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
