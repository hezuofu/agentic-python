import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ChatCompletionsHTTPModel,
    FallbackModel,
    ModelEndpointError,
    ModelResponse,
    ScriptedModel,
    ToolContext,
    function_tool,
)
from agentic.protocol import Message, ToolCall


class _Handler(BaseHTTPRequestHandler):
    requests = []
    response = {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }
    status = 200

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(length))
        type(self).requests.append((self.path, dict(self.headers), body))
        encoded = json.dumps(self.response).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *_):
        pass


def _server():
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def test_http_model_request_and_response():
    server = _server()
    try:
        _Handler.requests.clear()
        model = ChatCompletionsHTTPModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1",
            api_key="secret",
            model="agnes-test",
            temperature=0.2,
            max_tokens=10,
        )
        response = asyncio.run(
            model.generate([Message("user", "hello")], [{"name": "add", "description": "sum"}])
        )
        path, headers, payload = _Handler.requests[-1]
        assert path == "/v1/chat/completions"
        assert headers["Authorization"] == "Bearer secret"
        assert payload["model"] == "agnes-test" and payload["temperature"] == 0.2
        assert payload["tools"][0]["function"]["name"] == "add"
        assert response.text == "ok" and response.usage.total_tokens == 5
        assert "secret" not in repr(model)
    finally:
        server.shutdown()


def test_http_model_limits_json_response_bytes(monkeypatch):
    server = _server()
    try:
        monkeypatch.setenv("X_BASE_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("X_API_KEY", "k")
        monkeypatch.setenv("X_MODEL", "m")
        expected_size = len(json.dumps(_Handler.response).encode())
        monkeypatch.setenv("X_MAX_RESPONSE_BYTES", str(expected_size))
        model = ChatCompletionsHTTPModel.from_env(prefix="X_")
        assert asyncio.run(model.generate([Message("user", "hi")])).text == "ok"
        monkeypatch.setenv("X_MAX_RESPONSE_BYTES", str(expected_size - 1))
        model = ChatCompletionsHTTPModel.from_env(prefix="X_")
        with pytest.raises(ValueError, match="exceeded max_response_bytes"):
            asyncio.run(model.generate([Message("user", "hi")]))
    finally:
        server.shutdown()
        server.server_close()


def test_http_model_tool_call_and_env(monkeypatch):
    server = _server()
    try:
        _Handler.response = {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {"id": "c", "function": {"name": "add", "arguments": '{"a": 1}'}}
                        ],
                    }
                }
            ]
        }
        monkeypatch.setenv("X_BASE_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("X_API_KEY", "k")
        monkeypatch.setenv("X_MODEL", "m")
        model = ChatCompletionsHTTPModel.from_env(prefix="X_")
        result = asyncio.run(model.generate([Message("user", "x")]))
        assert result.tool_calls == [ToolCall("add", {"a": 1}, "c")]
    finally:
        _Handler.response = {"choices": [{"message": {"content": "ok"}}]}
        server.shutdown()


def test_http_model_errors():
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel(base_url="ftp://x", api_key="k", model="m")
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel(base_url="http://x", api_key="", model="m")
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel(base_url="http://", api_key="k", model="m")
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel(base_url="http://x", api_key="k", model="m", timeout=float("nan"))
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel._parse({})
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel._parse(
            {"choices": [{"message": {"tool_calls": [{"function": {"arguments": "[]"}}]}}]}
        )
    with pytest.raises(ValueError):
        ChatCompletionsHTTPModel._parse(
            {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": -1}}
        )


@pytest.mark.parametrize("status", [401, 503])
def test_http_model_status_drives_failover(monkeypatch, status):
    monkeypatch.setattr(_Handler, "status", status)
    server = _server()
    try:
        primary = ChatCompletionsHTTPModel(
            base_url=f"http://127.0.0.1:{server.server_port}", api_key="k", model="m"
        )
        backup = ScriptedModel([ModelResponse(text="backup")])
        model = FallbackModel(primary, backup)
        messages = [Message("user", "hello")]
        if status == 503:
            assert asyncio.run(model.generate(messages)).text == "backup"
            backup.assert_complete()
        else:
            with pytest.raises(ModelEndpointError) as failure:
                asyncio.run(model.generate(messages))
            assert failure.value.status_code == status
            assert asyncio.run(backup.generate(messages)).text == "backup"
    finally:
        server.shutdown()
        server.server_close()


def test_http_model_closes_runtime_loop():
    server = _server()
    try:
        model = ChatCompletionsHTTPModel(
            base_url=f"http://127.0.0.1:{server.server_port}", api_key="k", model="m"
        )
        runtime = AgentRuntime.in_memory(Agent("a", model=model))
        assert asyncio.run(runtime.run("hello")).final_output == "ok"
    finally:
        server.shutdown()


@pytest.mark.parametrize(
    "details, expected",
    [
        ({}, (None, None)),
        ({"prompt_tokens_details": None, "completion_tokens_details": {}}, (None, None)),
        (
            {
                "prompt_tokens_details": {"cached_tokens": 0},
                "completion_tokens_details": {"reasoning_tokens": None},
            },
            (0, None),
        ),
        (
            {
                "prompt_tokens_details": {"cached_tokens": 3},
                "completion_tokens_details": {"reasoning_tokens": 1},
            },
            (3, 1),
        ),
    ],
)
def test_http_usage_details_keep_missing_and_zero_distinct(details, expected):
    response = ChatCompletionsHTTPModel._parse(
        {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, **details},
        }
    )
    assert (response.usage.cached_input_tokens, response.usage.reasoning_output_tokens) == expected
    assert response.usage.total_tokens == 5


@pytest.mark.parametrize(
    "details",
    [
        False,
        [],
        {"cached_tokens": True},
        {"cached_tokens": -1},
        {"cached_tokens": 4},
        {"cached_tokens": 1.0},
        {"cached_tokens": "1"},
    ],
)
def test_http_rejects_malformed_usage_details(details):
    with pytest.raises(ValueError, match="prompt_tokens_details"):
        ChatCompletionsHTTPModel._parse(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 3, "prompt_tokens_details": details},
            }
        )


def test_http_model_env_options_and_alias(monkeypatch):
    monkeypatch.setenv("Y_BASE_URL", "http://localhost")
    monkeypatch.setenv("Y_API_KEY", "k")
    monkeypatch.setenv("Y_MODEL", "m")
    monkeypatch.setenv("Y_TEMPERATURE", "0.4")
    monkeypatch.setenv("Y_MAX_TOKENS", "42")
    model = ChatCompletionsHTTPModel.from_env(prefix="Y_")
    assert model.temperature == 0.4 and model.max_tokens == 42
    assert asyncio.run(model.close()) is None


def test_http_model_from_env_treats_blank_optional_values_as_unset(monkeypatch):
    for key, value in {
        "BASE_URL": "http://localhost",
        "MODEL": "test",
        "API_KEY": "test",
        "TIMEOUT": " ",
        "TEMPERATURE": "",
        "MAX_TOKENS": " ",
    }.items():
        monkeypatch.setenv(f"TEST_{key}", value)
    model = ChatCompletionsHTTPModel.from_env(prefix="TEST_")
    assert model.timeout == 120
    assert model.temperature is None and model.max_tokens is None


def test_http_model_runs_real_function_tool_end_to_end():
    server = _server()
    original_response = _Handler.response
    calls = []

    @function_tool
    def add(ctx: ToolContext[dict], a: int, b: int):
        calls.append((a, b))
        return {"total": (a + b) * ctx.context["factor"]}

    try:
        _Handler.requests.clear()
        _Handler.response = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "call-add",
                                "type": "function",
                                "function": {"name": "add", "arguments": '{"a": 4, "b": 5}'},
                            }
                        ]
                    }
                }
            ],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        }
        model = ChatCompletionsHTTPModel(
            base_url=f"http://127.0.0.1:{server.server_port}/v1", api_key="k", model="m"
        )
        runtime = AgentRuntime.in_memory(Agent("calculator", tools=[add], model=model))

        # Route the second HTTP response during the first run after the tool result is posted.
        original_do_post = _Handler.do_POST

        def respond_by_request(self):
            length = int(self.headers["Content-Length"])
            body = json.loads(self.rfile.read(length))
            type(self).requests.append((self.path, dict(self.headers), body))
            if len(type(self).requests) == 1:
                response = {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "call-add",
                                        "type": "function",
                                        "function": {
                                            "name": "add",
                                            "arguments": '{"a": 4, "b": 5}',
                                        },
                                    }
                                ]
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 2},
                }
            else:
                total = json.loads(body["messages"][-1]["content"])["total"]
                response = {
                    "choices": [{"message": {"content": str(total)}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 1},
                }
            encoded = json.dumps(response).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        _Handler.do_POST = respond_by_request
        try:
            result = asyncio.run(
                runtime.run("4+5", context={"factor": 2, "private": "hidden-token"})
            )
        finally:
            _Handler.do_POST = original_do_post
        assert result.final_output == "18"
        assert "hidden-token" not in repr(_Handler.requests)
        assert (
            "ctx" not in _Handler.requests[0][2]["tools"][0]["function"]["parameters"]["properties"]
        )
        assert calls == [(4, 5)]
        assert len(_Handler.requests) == 2
        wire_tool = _Handler.requests[0][2]["tools"][0]
        assert wire_tool["type"] == "function"
        assert wire_tool["function"]["name"] == "add"
        assert "parameters" in wire_tool["function"]
        assert _Handler.requests[1][2]["messages"][-2]["tool_calls"][0]["id"] == "call-add"
    finally:
        _Handler.response = original_response
        server.shutdown()


def test_a2a_tool_http_approval_and_result(monkeypatch):
    import urllib.request
    from types import SimpleNamespace

    from agentic import (
        A2ARegistry,
        A2AToolProvider,
        ApprovalDecision,
        ModelResponse,
        ScriptedModel,
        ToolPlugin,
    )
    from agentic.a2a import A2AAgent

    class Transport:
        async def send(self, url, payload):
            request = urllib.request.Request(
                url, json.dumps(payload).encode(), headers={"Content-Type": "application/json"}
            )
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.load(response)

    server = _server()
    try:
        monkeypatch.setattr(_Handler, "requests", [])
        monkeypatch.setattr(_Handler, "status", 200)
        monkeypatch.setattr(_Handler, "response", {"result": {"message": "hello"}})
        registry = A2ARegistry().register(
            A2AAgent("remote", f"http://127.0.0.1:{server.server_port}/a2a", Transport())
        )
        provider = A2AToolProvider(
            registry, needs_approval=True, permissions={"send"}, context_id="chat"
        )
        call = ToolCall("remote", {"message": "hello"}, "c")
        model = ScriptedModel([ModelResponse(tool_calls=[call]), ModelResponse(text="done")])
        runtime = AgentRuntime(Agent("caller", model=model), plugins=[ToolPlugin(provider)])
        context = SimpleNamespace(permissions={"send"})
        paused = asyncio.run(runtime.run("go", context=context))
        assert paused.state.paused and not _Handler.requests
        decision = ApprovalDecision("c", True)
        with pytest.raises(PermissionError):
            asyncio.run(runtime.run(decision, state=paused.state))
        assert not _Handler.requests
        result = asyncio.run(runtime.run(decision, state=paused.state, context=context))
        assert json.loads(result.state.history[-2].content) == {"message": "hello"}
        assert result.final_output == "done" and len(_Handler.requests) == 1
        path, _, payload = _Handler.requests[0]
        assert path == "/a2a" and payload["method"] == "message/send"
        message = payload["params"]["message"]
        assert message["contextId"] == "chat" and message["parts"] == [
            {"kind": "text", "text": "hello"}
        ]
        monkeypatch.setattr(_Handler, "response", {"error": {"message": "failed"}})
        with pytest.raises(RuntimeError, match="failed"):
            asyncio.run(registry.as_function_tools()[0].invoke({"message": "hello"}))
        with pytest.raises(ValueError, match="Duplicate tool"):
            asyncio.run(AgentRuntime(Agent("a"), plugins=[ToolPlugin(registry, provider)]).run("x"))
        assert len(_Handler.requests) == 2
    finally:
        server.shutdown()
        server.server_close()
