import asyncio
import json
import threading
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import get_type_hints

import pytest

from agentic import (
    AnthropicMessagesModel,
    CallableModel,
    ChatCompletionsModel,
    Message,
    ModelEndpointError,
    ModelResponse,
    ModelSpec,
    ModelTextDelta,
    ProviderKind,
    ResponsesModel,
    SpecProvider,
    ToolCall,
    register_model_adapter,
)


class _Handler(BaseHTTPRequestHandler):
    requests: list = []
    response: dict = {}
    events: list = []
    mode = "json"

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(length))
        type(self).requests.append((self.path, dict(self.headers), body))
        if type(self).mode == "sse":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event, data in type(self).events:
                payload = data if isinstance(data, str) else json.dumps(data)
                frame = (f"event: {event}\n" if event else "") + f"data: {payload}\n\n"
                self.wfile.write(frame.encode())
                self.wfile.flush()
            return
        encoded = json.dumps(type(self).response).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *_):
        pass


def _server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_legacy_model_names_are_aliases():
    from agentic import ChatCompletionsHTTPModel, ResponsesHTTPModel
    from agentic.models import (
        ChatCompletionsHTTPModel as PackageChatAlias,
        ResponsesHTTPModel as PackageResponsesAlias,
    )
    from agentic.models.http import ChatCompletionsHTTPModel as ModuleChatAlias
    from agentic.models.responses import ResponsesHTTPModel as ModuleResponsesAlias

    assert ChatCompletionsHTTPModel is PackageChatAlias is ModuleChatAlias is ChatCompletionsModel
    assert ResponsesHTTPModel is PackageResponsesAlias is ModuleResponsesAlias is ResponsesModel


def test_canonical_model_and_testing_imports_preserve_legacy_aliases():
    from agentic.agent import (
        Model as LegacyModel,
        ModelRouter as LegacyRouter,
        ScriptedModel as LegacyScriptedModel,
    )
    from agentic.model import Model, ModelRouter
    from agentic.models import (
        Model as PackageModel,
        ModelRouter as PackageRouter,
        ScriptedModel as PackageScriptedModel,
    )
    from agentic.protocol import ScriptedModel as ProtocolScriptedModel
    from agentic.testing import ScriptedModel

    assert LegacyModel is PackageModel is Model
    assert LegacyRouter is PackageRouter is ModelRouter
    assert LegacyScriptedModel is PackageScriptedModel is ProtocolScriptedModel is ScriptedModel


def test_canonical_model_protocol_annotations_resolve_at_runtime():
    from agentic.agent import Agent
    from agentic.model import Model, ModelRouter

    model_hints = get_type_hints(Model.generate)
    router_hints = get_type_hints(ModelRouter.validate_model)

    assert model_hints["messages"] == Sequence[Message]
    assert model_hints["return"] is ModelResponse
    assert router_hints["agent"] is Agent
    assert router_hints["return"] is Model


def test_model_spec_validates_and_builds(monkeypatch):
    spec = ModelSpec(
        route="claude",
        model="claude-x",
        base_url="https://api.anthropic.test/v1",
        provider=ProviderKind.ANTHROPIC,
        api_key="secret",
        params={"max_tokens": 64},
    )
    model = spec.build()
    assert isinstance(model, AnthropicMessagesModel) and model.max_tokens == 64
    assert "secret" not in repr(model)
    assert "secret" not in repr(spec)
    assert spec.view()["capabilities"]["vision"] is False

    monkeypatch.setenv("SPEC_KEY", "from-env")
    from_env = ModelSpec(
        route="gpt",
        model="gpt-x",
        base_url="https://api.openai.test/v1",
        provider="responses",
        api_key_env="SPEC_KEY",
    )
    assert isinstance(from_env.build(), ResponsesModel)

    with pytest.raises(ValueError, match="unknown provider"):
        ModelSpec(route="x", model="m", base_url="http://h", provider="grpc", api_key="k")
    with pytest.raises(ValueError, match="params not supported"):
        ModelSpec(
            route="claude",
            model="m",
            base_url="http://h",
            provider="anthropic",
            api_key="k",
            params={"max_output_tokens": 5},
        )
    with pytest.raises(ValueError, match="no API key"):
        ModelSpec(
            route="x", model="m", base_url="http://h", api_key_env="MISSING_MODEL_KEY"
        ).build()
    with pytest.raises(ValueError, match="api_key or api_key_env"):
        ModelSpec(route="x", model="m", base_url="http://h")


def test_custom_model_adapter_factory():
    captured = {}

    class Factory:
        provider = "test_custom_protocol"
        params = frozenset({"mode"})
        capabilities = {
            "streaming": False,
            "tools": False,
            "vision": True,
            "json_schema": False,
        }

        def validate_params(self, params):
            if params.get("mode") != "safe":
                raise ValueError("invalid mode")

        def build(self, spec, api_key):
            captured.update(spec=spec, api_key=api_key)

            async def generate(messages, tools=(), *, system=None):
                return ModelResponse(text="custom response")

            return CallableModel(generate)

    factory = Factory()
    register_model_adapter(factory)
    spec = ModelSpec(
        route="custom",
        model="custom-model",
        base_url="http://localhost",
        provider="test_custom_protocol",
        api_key="secret",
        params={"mode": "safe"},
    )

    assert spec.view()["provider"] == "test_custom_protocol"
    assert spec.effective_capabilities == factory.capabilities
    response = asyncio.run(spec.build().generate([Message("user", "hello")]))
    assert response.text == "custom response"
    assert captured == {"spec": spec, "api_key": "secret"}
    with pytest.raises(ValueError, match="invalid mode"):
        ModelSpec(
            route="custom",
            model="m",
            base_url="http://localhost",
            provider="test_custom_protocol",
            api_key="k",
            params={"mode": "unsafe"},
        )
    with pytest.raises(ValueError, match="params not supported"):
        ModelSpec(
            route="custom",
            model="m",
            base_url="http://localhost",
            provider="test_custom_protocol",
            api_key="k",
            params={"unknown": True},
        )
    with pytest.raises(ValueError, match="Duplicate model adapter"):
        register_model_adapter(factory)


def test_spec_provider_resolves_routes_once():
    provider = SpecProvider(
        [
            ModelSpec(route="a", model="m1", base_url="http://h", api_key="k"),
            ModelSpec(
                route="b",
                model="m2",
                base_url="http://h",
                provider=ProviderKind.ANTHROPIC,
                api_key="k",
            ),
        ]
    )
    first = provider.get_model("a")
    assert first is provider.get_model()  # default route is the first registered spec
    assert isinstance(provider.get_model("b"), AnthropicMessagesModel)
    assert [view["default"] for view in provider.views()] == [True, False]
    assert len(provider) == 2 and "a" in provider
    with pytest.raises(LookupError, match="unknown model"):
        provider.get_model("zzz")
    with pytest.raises(ValueError, match="Duplicate model route"):
        provider.register(ModelSpec(route="a", model="m", base_url="http://h", api_key="k"))
    asyncio.run(provider.aclose())


def test_anthropic_generate_maps_messages_tools_and_usage():
    server = _server()
    original = _Handler.response
    try:
        _Handler.requests = []
        _Handler.mode = "json"
        _Handler.response = {
            "id": "msg_1",
            "model": "claude-x",
            "content": [
                {"type": "text", "text": "Calling add"},
                {"type": "tool_use", "id": "toolu_1", "name": "add", "input": {"a": 4}},
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 11, "output_tokens": 7, "cache_read_input_tokens": 3},
        }
        model = AnthropicMessagesModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
            api_key="secret",
            model="claude-x",
            max_tokens=128,
            temperature=0.2,
        )
        messages = [
            Message("user", "hello"),
            Message(
                "assistant", "", metadata={"tool_calls": [ToolCall("add", {"a": 1}, "toolu_0")]}
            ),
            Message("tool", "3", tool_call_id="toolu_0"),
        ]
        result = asyncio.run(
            model.generate(messages, [{"name": "add", "description": "sum"}], system="be brief")
        )
        path, headers, payload = _Handler.requests[-1]
        sent = {key.lower(): value for key, value in headers.items()}
        assert path == "/v1/messages"
        assert sent["x-api-key"] == "secret" and sent["anthropic-version"] == "2023-06-01"
        assert payload["system"] == "be brief" and payload["max_tokens"] == 128
        assert payload["messages"][0] == {
            "role": "user",
            "content": [{"type": "text", "text": "hello"}],
        }
        assert payload["messages"][1]["content"][0]["type"] == "tool_use"
        assert payload["messages"][2]["content"][0]["tool_use_id"] == "toolu_0"
        assert payload["tools"][0]["input_schema"] == {"type": "object", "properties": {}}
        assert result.text == "Calling add"
        assert result.tool_calls == [ToolCall("add", {"a": 4}, "toolu_1")]
        assert result.finish_reason == "tool_calls"
        assert result.usage.input_tokens == 11 and result.usage.cached_input_tokens == 3
    finally:
        _Handler.response = original
        server.shutdown()
        server.server_close()


def test_anthropic_stream_assembles_text_and_tool_use():
    server = _server()
    try:
        _Handler.requests = []
        _Handler.mode = "sse"
        _Handler.events = [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {"id": "msg_1", "model": "claude-x", "usage": {"input_tokens": 10}},
                },
            ),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "Hel"},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": "lo"},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": 1,
                    "content_block": {"type": "tool_use", "id": "toolu_1", "name": "add"},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": '{"a": 4, '},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 1,
                    "delta": {"type": "input_json_delta", "partial_json": '"b": 5}'},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "tool_use"},
                    "usage": {"output_tokens": 7},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
        model = AnthropicMessagesModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="k", model="claude-x"
        )

        async def collect():
            deltas = []
            final = None
            async for event in model.stream([Message("user", "hi")]):
                if isinstance(event, ModelTextDelta):
                    deltas.append(event.text)
                else:
                    final = event
            return deltas, final

        deltas, final = asyncio.run(collect())
        assert deltas == ["Hel", "lo"]
        assert final.text == "Hello" and final.finish_reason == "tool_calls"
        assert final.tool_calls == [ToolCall("add", {"a": 4, "b": 5}, "toolu_1")]
        assert final.usage.input_tokens == 10 and final.usage.output_tokens == 7
        assert _Handler.requests[-1][2]["stream"] is True
    finally:
        _Handler.mode = "json"
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("index", [None, True, "1", []])
def test_anthropic_stream_rejects_invalid_tool_delta_index(monkeypatch, index):
    events = [
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "tool_use", "id": "toolu_1", "name": "add"},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "input_json_delta", "partial_json": "{}"},
        },
    ]
    monkeypatch.setattr(
        "agentic.models.anthropic.event_stream",
        lambda **_: ((event["type"], json.dumps(event)) for event in events),
    )
    model = AnthropicMessagesModel(api_key="test-key", model="claude-test")

    async def consume():
        return [event async for event in model.stream([Message("user", "hi")])]

    with pytest.raises(ValueError, match="invalid anthropic stream block index"):
        asyncio.run(consume())


def test_anthropic_stream_error_does_not_echo_upstream_text():
    server = _server()
    try:
        _Handler.requests = []
        _Handler.mode = "sse"
        _Handler.events = [
            (
                "error",
                {
                    "type": "error",
                    "error": {"type": "overloaded_error", "message": "secret detail"},
                },
            )
        ]
        model = AnthropicMessagesModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="k", model="claude-x"
        )

        async def drain():
            async for _ in model.stream([Message("user", "hi")]):
                pass

        with pytest.raises(ModelEndpointError) as caught:
            asyncio.run(drain())
        assert "secret detail" not in str(caught.value)
    finally:
        _Handler.mode = "json"
        server.shutdown()
        server.server_close()


def test_responses_generate_maps_items_and_parses_function_call():
    server = _server()
    original = _Handler.response
    try:
        _Handler.requests = []
        _Handler.mode = "json"
        _Handler.response = {
            "id": "resp_1",
            "model": "gpt-x",
            "status": "completed",
            "output": [
                {"type": "message", "content": [{"type": "output_text", "text": "ok"}]},
                {
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "add",
                    "arguments": '{"a": 1}',
                },
            ],
            "usage": {
                "input_tokens": 9,
                "output_tokens": 3,
                "input_tokens_details": {"cached_tokens": 2},
                "output_tokens_details": {"reasoning_tokens": 1},
            },
        }
        model = ResponsesModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
            api_key="secret",
            model="gpt-x",
            max_output_tokens=256,
        )
        messages = [
            Message(
                "assistant", "", metadata={"tool_calls": [ToolCall("add", {"a": 0}, "call_0")]}
            ),
            Message("tool", "1", tool_call_id="call_0"),
            Message("user", "go"),
        ]
        result = asyncio.run(
            model.generate(messages, [{"name": "add", "description": "sum"}], system="brief")
        )
        path, headers, payload = _Handler.requests[-1]
        assert path == "/v1/responses" and headers["Authorization"] == "Bearer secret"
        assert payload["instructions"] == "brief" and payload["max_output_tokens"] == 256
        assert payload["tools"][0] == {
            "type": "function",
            "name": "add",
            "description": "sum",
            "parameters": {"type": "object", "properties": {}},
        }
        assert payload["input"][0]["type"] == "function_call"
        assert payload["input"][1] == {
            "type": "function_call_output",
            "call_id": "call_0",
            "output": "1",
        }
        assert payload["input"][2]["content"][0]["type"] == "input_text"
        assert result.text == "ok" and result.tool_calls == [ToolCall("add", {"a": 1}, "call_1")]
        assert result.usage.cached_input_tokens == 2 and result.usage.reasoning_output_tokens == 1
    finally:
        _Handler.response = original
        server.shutdown()
        server.server_close()


def test_responses_stream_uses_terminal_response():
    server = _server()
    try:
        _Handler.requests = []
        _Handler.mode = "sse"
        _Handler.events = [
            ("response.created", {"type": "response.created", "response": {"id": "resp_1"}}),
            ("response.output_text.delta", {"type": "response.output_text.delta", "delta": "Hi"}),
            (
                "response.output_text.delta",
                {"type": "response.output_text.delta", "delta": " there"},
            ),
            (
                "response.completed",
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp_1",
                        "model": "gpt-x",
                        "status": "completed",
                        "output": [
                            {
                                "type": "message",
                                "content": [{"type": "output_text", "text": "Hi there"}],
                            }
                        ],
                        "usage": {"input_tokens": 5, "output_tokens": 2},
                    },
                },
            ),
        ]
        model = ResponsesModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="k", model="gpt-x"
        )

        async def collect():
            deltas = []
            final = None
            async for event in model.stream([Message("user", "hi")]):
                if isinstance(event, ModelTextDelta):
                    deltas.append(event.text)
                else:
                    final = event
            return deltas, final

        deltas, final = asyncio.run(collect())
        assert deltas == ["Hi", " there"]
        assert final.text == "Hi there" and final.finish_reason == "stop"
        assert final.usage.total_tokens == 7
    finally:
        _Handler.mode = "json"
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    "status,item_status", [("incomplete", "completed"), ("completed", "incomplete")]
)
@pytest.mark.parametrize("stream", [False, True])
async def test_responses_requires_complete_tool_calls(monkeypatch, status, item_status, stream):
    response = {
        "status": status,
        "output": [
            {
                "type": "function_call",
                "status": item_status,
                "call_id": "call_1",
                "name": "add",
                "arguments": "{}",
            }
        ],
    }
    event = f"response.{status}"
    monkeypatch.setattr("agentic.models.responses.post_json", lambda **_: response)
    monkeypatch.setattr(
        "agentic.models.responses.event_stream",
        lambda **_: (entry for entry in [(event, json.dumps({"response": response}))]),
    )
    model = ResponsesModel(api_key="test-key", model="gpt-test")
    with pytest.raises(ValueError, match="require a complete response and item"):
        if stream:
            async for _ in model.stream([Message("user", "hello")]):
                pytest.fail("an incomplete tool call must not be yielded")
        else:
            await model.generate([Message("user", "hello")])
