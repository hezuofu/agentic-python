import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ApprovalDecision,
    ChatCompletionsHTTPModel,
    Message,
    ModelResponse,
    ModelTextDelta,
    RawResponsesStreamEvent,
    ResultPlugin,
    RunItemStreamEvent,
    Runner,
    ScriptedModel,
    SQLiteRunCheckpointStore,
    ToolCall,
    function_tool,
)


def _choice(delta, finish=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


@pytest.fixture
def sse_server():
    release = threading.Event()
    requests = []
    scripts = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            requests.append(json.loads(self.rfile.read(size)))
            script = scripts[len(requests) - 1]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.end_headers()
            self.wfile.write(b": comment\r\n\r\n")
            for chunk in script:
                if chunk is release:
                    if not release.wait(5):
                        return
                    continue
                encoded = chunk if isinstance(chunk, str) else json.dumps(chunk, indent=2)
                self.wfile.write(
                    (
                        "\r\n".join(f"data: {line}" for line in encoded.splitlines()) + "\r\n\r\n"
                    ).encode()
                )
                self.wfile.flush()

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        model = ChatCompletionsHTTPModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
            api_key="test-key",
            model="test-model",
            timeout=5,
        )
        try:
            yield model, scripts, release, requests
        finally:
            release.set()
            server.shutdown()
            thread.join()


async def test_http_stream_limits_cumulative_bytes_and_never_emits_truncated_result(sse_server):
    model, scripts, _, _ = sse_server
    model.max_response_bytes = 220
    scripts.append([json.dumps(_choice({"content": "first"})), "x" * 256])
    received = []
    with pytest.raises(ValueError, match="exceeded max_response_bytes"):
        async for event in model.stream([Message("user", "hi")]):
            received.append(event)
    assert received == [ModelTextDelta("first")]


async def test_http_stream_delivers_first_delta_before_response_and_reassembles_tools(sse_server):
    model, scripts, release, requests = sse_server
    executions = []

    @function_tool
    def record(value: int) -> int:
        executions.append(value)
        return value

    def fragment(index, arguments, *, start=False):
        function = {"arguments": arguments}
        item = {"index": index, "function": function}
        if start:
            function["name"] = "record"
            item.update(id=f"call-{index}", type="function")
        return item

    scripts.extend(
        [
            [
                _choice({"content": "checking"}),
                release,
                _choice(
                    {
                        "tool_calls": [
                            fragment(1, '{"value":', start=True),
                            fragment(0, '{"value":', start=True),
                        ]
                    }
                ),
                _choice({"tool_calls": [fragment(0, "1}"), fragment(1, "2}")]}),
                _choice({}, "tool_calls"),
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 3,
                        "completion_tokens": 2,
                        "prompt_tokens_details": {"cached_tokens": 2},
                        "completion_tokens_details": {"reasoning_tokens": 0},
                    },
                },
                "[DONE]",
            ],
            [
                _choice({"content": "all "}),
                _choice({"content": "done"}, "stop"),
                {**_choice({}), "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
                "[DONE]",
            ],
        ]
    )
    observed = []
    runtime = AgentRuntime(
        Agent("worker", model=model, tools=[record]), plugins=[ResultPlugin((observed.append,))]
    )
    from agentic.governance import TokenBudget

    async with runtime.run_streamed(
        "go", run_id="http-test", token_budget=TokenBudget(max_total=12)
    ) as run:
        events = run.stream_events()
        assert (await anext(events)).type == "agent_updated_stream_event"
        first = await asyncio.wait_for(anext(events), 3)
        assert first.data == ModelTextDelta("checking") and first.turn == 1
        assert first.run_id == "http-test" and not executions and run.final is None
        release.set()
        remaining = [event async for event in events]
    items = [event for event in remaining if isinstance(event, RunItemStreamEvent)]
    assert [event.name for event in items] == [
        "tool_called",
        "tool_output",
        "tool_called",
        "tool_output",
        "message_output_created",
    ]
    assert observed == items
    deltas = [event.data.text for event in remaining if isinstance(event, RawResponsesStreamEvent)]
    assert deltas == ["all ", "done"]
    assert executions == [1, 2] and run.final.final_output == "all done"
    assert run.final.usage["input_tokens"] == 8 and run.final.usage["output_tokens"] == 4
    assert run.final.usage["cached_input_tokens"] == 2
    assert run.final.usage["reasoning_output_tokens"] == 0
    assert requests[0]["stream"] is True and requests[0]["stream_options"]["include_usage"]
    assert [m["tool_call_id"] for m in requests[1]["messages"] if m["role"] == "tool"] == [
        "call-0",
        "call-1",
    ]


@pytest.mark.parametrize("ending", [[], ["[DONE]"], [_choice({}, "length"), "[DONE]"]])
async def test_http_stream_never_executes_tool_on_incomplete_turn(sse_server, ending):
    model, scripts, _, requests = sse_server

    @function_tool
    def forbidden() -> str:
        pytest.fail("incomplete model turn reached tool execution")

    call = {"index": 0, "id": "one", "function": {"name": "forbidden", "arguments": "{}"}}
    scripts.append([_choice({"tool_calls": [call]}), *ending])
    async with Runner.run_streamed(Agent("worker", model=model, tools=[forbidden]), "go") as run:
        with pytest.raises(ValueError, match="stream"):
            _ = [event async for event in run.stream_events()]
    assert run.final is None and len(requests) == 1


async def test_early_close_cancels_runner_and_closes_model_stream():
    closed = asyncio.Event()

    class Model:
        async def generate(self, *_args, **_kwargs):
            pytest.fail("streaming did not reach the model")

        async def stream(self, *_args, **_kwargs):
            try:
                yield ModelTextDelta("part")
                await asyncio.Future()
            finally:
                closed.set()

    async with Runner.run_streamed(Agent("worker", model=Model()), "go") as run:
        async for event in run.stream_events():
            if isinstance(event, RawResponsesStreamEvent):
                break
    assert closed.is_set() and run.final is None


async def test_native_model_stream_requires_exactly_one_terminal_response():
    class Model:
        async def generate(self, *_args, **_kwargs):
            pytest.fail("native streaming should not fall back to generate")

        async def stream(self, *_args, **_kwargs):
            yield ModelResponse(text="first")
            yield ModelResponse(text="second")

    async with Runner.run_streamed(Agent("worker", model=Model()), "go") as run:
        with pytest.raises(ValueError, match="after its complete response"):
            _ = [event async for event in run.stream_events()]
    assert run.final is None


async def test_output_validation_does_not_publish_unvalidated_text():
    class Model:
        async def generate(self, *_args, **_kwargs):
            pytest.fail("native streaming should not fall back to generate")

        async def stream(self, *_args, **_kwargs):
            yield ModelTextDelta("unvalidated")
            yield ModelResponse(text="unvalidated")

    async def reject(*_args, phase="input"):
        if phase == "output":
            raise ValueError("guardrail blocked")

    observed = []
    agent = Agent("worker", model=Model(), output_guardrails=[object()])
    async with Runner.run_streamed(agent, "go", guardrail_evaluator=reject) as run:
        with pytest.raises(ValueError, match="guardrail blocked"):
            async for event in run.stream_events():
                observed.append(event.type)
    assert observed == ["agent_updated_stream_event"] and run.final is None


async def test_generate_fallback_streams_semantic_events_and_resumes_checkpoint(tmp_path):
    executions = []

    @function_tool(needs_approval=True)
    def record() -> str:
        executions.append(1)
        return "recorded"

    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    agent = Agent(
        "worker",
        tools=[record],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("record", {}, "review")]),
                ModelResponse(text="done"),
            ]
        ),
    )
    options = {"run_id": "job", "checkpoint_store": store}
    async with Runner.run_streamed(agent, "go", **options) as paused:
        assert [event.type async for event in paused.stream_events()] == [
            "agent_updated_stream_event",
        ]
    assert paused.final.state.paused and not executions
    assert (await store.get("job")).pending_approval.id == "review"
    async with Runner.run_streamed(agent, ApprovalDecision("review", True), **options) as run:
        names = [
            event.name
            async for event in run.stream_events()
            if isinstance(event, RunItemStreamEvent)
        ]
    assert names == ["tool_called", "tool_output", "message_output_created"]
    assert executions == [1] and run.final.final_output == "done"
    assert (await store.get("job")).status == "completed"
