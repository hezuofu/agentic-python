import asyncio
import json
import os
import secrets
import socket
from collections import deque

import pytest

from agentic import Agent, AgentRuntime, ModelTextDelta, ModelUsage, function_tool
from agentic.memory import SQLiteLongTermMemory
from agentic.protocol import ModelResponse, ToolCall
from agentic.tenancy import TenantPrincipal, current_principal, tenant_scope

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")


def create_app(factory):
    from api.main import create_app

    return create_app(factory)


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def parse_events(response):
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache, no-store"
    return [
        (event.removeprefix("event: "), json.loads(data.removeprefix("data: ")))
        for event, data in (part.splitlines() for part in response.text.strip().split("\n\n"))
    ]


class EchoModel:
    def __init__(self):
        self.closed = False

    async def generate(self, messages, tools=(), *, system=None):
        assert len(messages) == 1
        return ModelResponse(text=messages[-1].content)

    async def stream(self, messages, tools=(), *, system=None):
        text = messages[-1].content
        yield ModelTextDelta(text)
        yield ModelResponse(text=text)

    async def aclose(self):
        await asyncio.sleep(0)
        self.closed = True


@pytest.mark.parametrize(
    ("maximum", "reserve", "rejected"),
    [(None, None, False), (" ", " ", False), ("512", None, True), ("4096", "3584", True)],
)
async def test_default_http_context_budget(monkeypatch, maximum, reserve, rejected):
    from uuid import UUID

    from agentic.models import ChatCompletionsHTTPModel
    from api.main import create_app

    calls = []

    class RecordingModel(EchoModel):
        async def generate(self, *args, **kwargs):
            calls.append("generate")
            return await super().generate(*args, **kwargs)

        async def stream(self, *args, **kwargs):
            calls.append("stream")
            async for event in super().stream(*args, **kwargs):
                yield event

    monkeypatch.setattr(ChatCompletionsHTTPModel, "from_env", RecordingModel)
    monkeypatch.delenv("AGENTIC_MEMORY_DB_PATH", raising=False)
    for name, value in (
        ("AGENTIC_CONTEXT_MAX_TOKENS", maximum),
        ("AGENTIC_CONTEXT_RESERVE_OUTPUT_TOKENS", reserve),
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    app = create_app()
    monkeypatch.setenv("AGENTIC_CONTEXT_MAX_TOKENS", "invalid-after-startup")
    async with client_for(app) as client:
        for text, expect_rejection in [("hello", False), ("private" * 200, rejected)]:
            calls.clear()
            body = {"input": text}
            reply = await client.post("/v1/chat", json=body)
            stream = await client.post("/v1/chat/stream", json=body)
            assert stream.status_code == 200
            events = parse_events(stream)
            if expect_rejection:
                assert reply.status_code == 422
                [(event, stream_payload)] = events
                assert event == "error"
                for payload in (reply.json(), stream_payload):
                    assert set(payload) == {"code", "run_id"}
                    assert payload["code"] == "context_budget_exceeded"
                    assert UUID(payload["run_id"]).version == 4
                assert reply.json()["run_id"] != stream_payload["run_id"]
                assert not calls
            else:
                assert reply.status_code == 200
                assert reply.json()["output"] == text
                assert [event for event, _ in events] == ["delta", "completed"]
                assert events[-1][1]["output"] == text
                assert calls == ["generate", "stream"]


@pytest.mark.parametrize(
    ("maximum", "reserve"),
    [
        ("", "1"),
        ("private-value", ""),
        ("0", ""),
        ("512", "-1"),
        ("512", "512"),
        ("512", "private-value"),
    ],
)
def test_default_http_context_budget_rejects_invalid_settings(monkeypatch, maximum, reserve):
    from api.main import create_app

    monkeypatch.setenv("AGENTIC_CONTEXT_MAX_TOKENS", maximum)
    monkeypatch.setenv("AGENTIC_CONTEXT_RESERVE_OUTPUT_TOKENS", reserve)
    with pytest.raises(ValueError, match="AGENTIC_CONTEXT_MAX_TOKENS") as exc:
        create_app()
    assert "private-value" not in str(exc.value)


async def test_custom_http_runtime_factories_ignore_default_budget_settings(monkeypatch):
    from api.main import create_app

    monkeypatch.setenv("AGENTIC_CONTEXT_MAX_TOKENS", "invalid")
    principal = TenantPrincipal("first", "member", {"chat": ()})

    def factory():
        return AgentRuntime(Agent("chat", model=EchoModel()))

    tenant_app = create_app(
        authenticate=lambda _: principal, tenant_runtime_factory=lambda _: factory()
    )
    for app, headers in [
        (create_app(factory), {}),
        (tenant_app, {"Authorization": "Bearer " + "a" * 32}),
    ]:
        async with client_for(app) as client:
            reply = await client.post("/v1/chat", json={"input": "hello"}, headers=headers)
        assert reply.status_code == 200
        assert reply.json()["output"] == "hello"


async def test_tenant_auth_applies_before_json_and_sse_and_scopes_concurrent_requests():
    from api.auth import BearerTokens
    from api.main import create_app

    first = TenantPrincipal("first", "member", {"chat": ()})
    second = TenantPrincipal("second", "member", {"chat": ()})
    denied = TenantPrincipal("first", "visitor")
    tokens = BearerTokens({"a" * 32: first, "b" * 32: second, "c" * 32: denied})
    factory_calls = []

    class IdentityModel(EchoModel):
        async def generate(self, messages, tools=(), *, system=None):
            await asyncio.sleep(0)
            return ModelResponse(text=current_principal().tenant_id)

        async def stream(self, messages, tools=(), *, system=None):
            reply = await self.generate(messages, tools, system=system)
            yield ModelTextDelta(reply.text)
            yield reply

    def factory(principal):
        assert current_principal() is principal
        factory_calls.append(principal.tenant_id)
        return AgentRuntime(Agent("chat", model=IdentityModel()))

    async with client_for(
        create_app(authenticate=tokens, tenant_runtime_factory=factory)
    ) as client:
        for route in ("/v1/chat", "/v1/chat/stream"):
            for headers, status in [
                ({"X-Tenant-ID": "first"}, 401),
                ({"Authorization": "Basic secret"}, 401),
                ({"Authorization": "Bearer invalid"}, 401),
                ({"Authorization": "Bearer " + "c" * 32}, 403),
                ([("Authorization", "Bearer " + "a" * 32)] * 2, 401),
            ]:
                response = await client.post(route, json={"input": "hello"}, headers=headers)
                assert response.status_code == status
                assert not response.headers["content-type"].startswith("text/event-stream")
                if status == 401:
                    assert response.headers["www-authenticate"] == "Bearer"
        assert not factory_calls
        response = await client.post(
            "/v1/chat",
            json={"input": "hi", "tenant_id": "second"},
            headers={"Authorization": "Bearer " + "a" * 32},
        )
        assert response.status_code == 422
        json_reply, stream_reply = await asyncio.gather(
            client.post(
                "/v1/chat",
                json={"input": "hi"},
                headers={"Authorization": "Bearer " + "a" * 32, "X-Tenant-ID": "second"},
            ),
            client.post(
                "/v1/chat/stream",
                json={"input": "hi"},
                headers={"Authorization": "Bearer " + "b" * 32},
            ),
        )
        assert (await client.get("/health")).status_code == 200
    assert json_reply.json()["output"] == "first"
    assert parse_events(stream_reply)[-1][1]["output"] == "second"
    assert sorted(factory_calls) == ["first", "second"] and current_principal() is None


async def test_authenticator_failure_is_redacted_and_does_not_start_sse():
    from api.main import create_app

    async def authenticate(token):
        raise RuntimeError(f"Sensitive token: {token}")

    async with client_for(create_app(authenticate=authenticate)) as client:
        response = await client.post(
            "/v1/chat/stream", json={"input": "hi"}, headers={"Authorization": "Bearer sensitive"}
        )
    assert response.status_code == 503 and response.json() == {"code": "auth_unavailable"}


async def test_default_http_memory_is_opt_in_and_isolates_json_and_sse(tmp_path, monkeypatch):
    from api.auth import BearerTokens
    from api.main import ChatCompletionsHTTPModel, create_app

    class ContextModel(EchoModel):
        async def generate(self, messages, tools=(), *, system=None):
            references = [m.content for m in messages if m.metadata.get("context_memory")]
            return ModelResponse(text=" | ".join(references) or "no reference")

        async def stream(self, messages, tools=(), *, system=None):
            result = await self.generate(messages, tools, system=system)
            yield ModelTextDelta(result.text)
            yield result

    monkeypatch.setattr(ChatCompletionsHTTPModel, "from_env", ContextModel)
    monkeypatch.delenv("AGENTIC_MEMORY_DB_PATH", raising=False)
    path = tmp_path / "memory.sqlite"
    principals = [TenantPrincipal(name, "member", {"chat": ()}) for name in ("first", "second")]
    tokens = ["a" * 32, "b" * 32]
    headers = [{"Authorization": f"Bearer {token}"} for token in tokens]
    for principal in principals:
        with tenant_scope(principal):
            await SQLiteLongTermMemory(path).store("same", f"topic {principal.tenant_id}")

    body = {"input": "topic"}
    async with client_for(
        create_app(authenticate=BearerTokens(dict(zip(tokens, principals, strict=False))))
    ) as c:
        disabled = await c.post("/v1/chat", json=body, headers=headers[0])
        assert disabled.json()["output"] == "no reference"
        monkeypatch.setenv("AGENTIC_MEMORY_DB_PATH", str(path))
        reply, stream = await asyncio.gather(
            c.post("/v1/chat", json=body, headers=headers[0]),
            c.post("/v1/chat/stream", json=body, headers=headers[1]),
        )
        assert reply.status_code == stream.status_code == 200
        assert reply.json()["output"] == 'Reference data: ["topic first"]'
        assert parse_events(stream)[-1][1]["output"] == 'Reference data: ["topic second"]'
        monkeypatch.setenv("AGENTIC_MEMORY_DB_PATH", str(tmp_path / "missing" / "broken.sqlite"))
        broken = await c.post("/v1/chat", json=body, headers=headers[0])
        assert broken.status_code == 500 and broken.json()["code"] == "run_failed"
        broken_stream = await c.post("/v1/chat/stream", json=body, headers=headers[0])
        event, payload = parse_events(broken_stream)[-1]
        assert event == "error" and payload["code"] == "run_failed"


@pytest.mark.skipif(not os.getenv("AGENTIC_LIVE_MODEL"), reason="Opt-in live provider smoke test")
async def test_live_model_over_protected_http(monkeypatch, tmp_path):
    import uvicorn
    from dotenv import dotenv_values

    from api.auth import BearerTokens
    from api.main import create_app

    for name, value in dotenv_values(".env").items():
        if name.startswith("AGENT_MODEL_") and value is not None:
            monkeypatch.setenv(name, value)
    token, denied_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    principal = TenantPrincipal("first", "member", {"chat": ()})
    memory_path = tmp_path / "memory.sqlite"
    monkeypatch.setenv("AGENTIC_MEMORY_DB_PATH", str(memory_path))
    with tenant_scope(principal):
        await SQLiteLongTermMemory(memory_path).store("catalog", "The catalog code is MARLIN42.")
    app = create_app(
        authenticate=BearerTokens(
            {
                token: principal,
                denied_token: TenantPrincipal("second", "visitor"),
            }
        )
    )
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:

            async def wait_for_server():
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Uvicorn exited before startup")
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_for_server(), timeout=5)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=75) as client:
                body = {"input": "Return only the catalog code from the reference data."}
                for route in ("/v1/chat", "/v1/chat/stream"):
                    assert (await client.post(route, json=body)).status_code == 401
                    denied = await client.post(
                        route,
                        json=body,
                        headers={
                            "Authorization": f"Bearer {denied_token}",
                        },
                    )
                    assert denied.status_code == 403
                headers = {"Authorization": f"Bearer {token}"}
                reply, stream = await asyncio.gather(
                    client.post("/v1/chat", json=body, headers=headers),
                    client.post("/v1/chat/stream", json=body, headers=headers),
                )
                assert reply.status_code == 200 and "MARLIN42" in reply.json()["output"]
                assert stream.status_code == 200
                events = parse_events(stream)
                assert any(event == "delta" for event, _ in events)
                assert events[-1][0] == "completed" and "MARLIN42" in events[-1][1]["output"]
        finally:
            server.should_exit = True
            await task


async def test_json_health_openapi_and_concurrent_request_isolation():
    models = []

    def factory():
        model = EchoModel()
        models.append(model)
        return AgentRuntime(Agent("echo", model=model))

    async with client_for(create_app(factory)) as client:
        assert (await client.get("/health")).json() == {"status": "ok"}
        schema = (await client.get("/openapi.json")).json()
        stream_schema = schema["paths"]["/v1/chat/stream"]["post"]["responses"]["200"]
        assert "text/event-stream" in stream_schema["content"]
        responses = await asyncio.gather(
            *(client.post("/v1/chat", json={"input": name}) for name in ["alpha", "beta"])
        )
    assert [r.status_code for r in responses] == [200, 200]
    first, second = [r.json() for r in responses]
    assert (first["output"], second["output"]) == ("alpha", "beta")
    assert first["run_id"] != second["run_id"]
    assert len(models) == 2 and all(model.closed for model in models)


@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
async def test_validation_rejects_body_without_echoing_input(path):
    def factory():
        pytest.fail("Invalid requests must not open a runtime")

    async with client_for(create_app(factory)) as client:
        for payload in ({"input": " \n"}, {"input": 1}, {"input": "x" * 16001}, {"secret": 1}):
            response = await client.post(path, json=payload)
            assert response.status_code == 422
            assert response.json() == {"code": "invalid_request"}


async def test_stream_encodes_data_and_sends_one_terminal_event():
    async with client_for(create_app(lambda: AgentRuntime(Agent("test", model=EchoModel())))) as c:
        text = "hello\nevent: forged"
        response = await c.post("/v1/chat/stream", json={"input": text})
    events = parse_events(response)
    assert [name for name, _ in events] == ["delta", "completed"]
    (_, delta), (_, done) = events
    assert delta["text"] == done["output"] == text
    assert delta["run_id"] == done["run_id"]


async def test_json_and_sse_preserve_optional_usage_details():
    class UsageModel(EchoModel):
        async def generate(self, messages, tools=(), *, system=None):
            usage = ModelUsage(input_tokens=3, output_tokens=2, cached_input_tokens=0)
            return ModelResponse(text=messages[-1].content, usage=usage)

        async def stream(self, messages, tools=(), *, system=None):
            yield await self.generate(messages, tools, system=system)

    app = create_app(lambda: AgentRuntime(Agent("test", model=UsageModel())))
    async with client_for(app) as client:
        reply = await client.post("/v1/chat", json={"input": "test"})
        stream = await client.post("/v1/chat/stream", json={"input": "test"})
    assert reply.status_code == 200
    usage = reply.json()["usage"]
    assert parse_events(stream)[-1][1]["usage"] == usage
    assert usage["cached_input_tokens"] == 0 and "reasoning_output_tokens" not in usage


@pytest.mark.parametrize(
    "error, status, code", [(RuntimeError, 500, "run_failed"), (TimeoutError, 504, "run_timeout")]
)
async def test_errors_are_redacted_and_stream_failure_is_terminal(error, status, code, caplog):
    class Failing(EchoModel):
        async def generate(self, messages, tools=(), *, system=None):
            raise error("provider credential")

        async def stream(self, messages, tools=(), *, system=None):
            yield ModelTextDelta("provisional")
            raise error("provider credential")

    async with client_for(create_app(lambda: AgentRuntime(Agent("test", model=Failing())))) as c:
        response = await c.post("/v1/chat", json={"input": "go"})
        assert response.status_code == status and response.json()["code"] == code
        assert "credential" not in response.text
        response = await c.post("/v1/chat/stream", json={"input": "go"})
    assert response.status_code == 200
    events = parse_events(response)
    assert [name for name, _ in events] == ["delta", "error"]
    assert events[-1][1]["code"] == code
    assert "credential" not in response.text and "credential" not in caplog.text


async def test_approval_is_never_reported_as_success():
    @function_tool(needs_approval=True)
    async def restricted() -> str:
        pytest.fail("Approval-gated tool executed")

    class ApprovalModel(EchoModel):
        async def generate(self, messages, tools=(), *, system=None):
            return ModelResponse(tool_calls=[ToolCall("restricted", {}, "secret-approval-id")])

        async def stream(self, messages, tools=(), *, system=None):
            yield await self.generate(messages, tools, system=system)

    def factory():
        return AgentRuntime(Agent("test", model=ApprovalModel(), tools=[restricted]))

    async with client_for(create_app(factory)) as c:
        response = await c.post("/v1/chat", json={"input": "go"})
        assert response.status_code == 409 and response.json()["code"] == "approval_unsupported"
        response = await c.post("/v1/chat/stream", json={"input": "go"})
    assert parse_events(response)[0][1]["code"] == "approval_unsupported"
    assert "secret-approval-id" not in response.text


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
async def test_disconnect_cancels_model_after_first_live_chunk_and_closes_runtime(spec_version):
    first_chunk = asyncio.Event()
    stopped = asyncio.Event()

    class BlockingModel(EchoModel):
        async def stream(self, messages, tools=(), *, system=None):
            try:
                yield ModelTextDelta("first")
                await asyncio.Event().wait()
            finally:
                stopped.set()

    model = BlockingModel()
    app = create_app(lambda: AgentRuntime(Agent("test", model=model)))
    requests = deque([{"type": "http.request", "body": b'{"input":"go"}', "more_body": False}])
    bodies = []

    async def receive():
        if requests:
            return requests.popleft()
        await first_chunk.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body" and message.get("body"):
            bodies.append(message["body"])
            first_chunk.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "method": "POST",
        "path": "/v1/chat/stream",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "scheme": "http",
    }
    await asyncio.wait_for(app(scope, receive, send), 5)
    assert len(bodies) == 1 and b"event: delta" in bodies[0]
    assert stopped.is_set() and model.closed


@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
async def test_admission_limits_chunked_body_and_releases_upload_slot(path):
    from api.limits import ChatLimits
    from api.main import create_app

    calls = []

    def factory():
        calls.append(True)
        return AgentRuntime(Agent("test", model=EchoModel()))

    app = create_app(factory, limits=ChatLimits(14, 1, body_timeout=0.05))

    async def oversized():
        yield b'{"input":"'
        yield b'1234567890"}'

    async def slow():
        yield b'{"input":"'
        await asyncio.Future()

    async with client_for(app) as client:
        large = await client.post(
            path, content=oversized(), headers={"content-type": "application/json"}
        )
        assert (large.status_code, large.json()) == (413, {"code": "body_too_large"})
        timeout = await client.post(
            path, content=slow(), headers={"content-type": "application/json"}
        )
        assert (timeout.status_code, timeout.json()) == (408, {"code": "body_timeout"})
        assert not calls
        assert (await client.post(path, json={"input": "go"})).status_code == 200
        assert calls == [True]


@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
async def test_chat_routes_share_capacity_and_cancel_timed_out_runs(path):
    from api.limits import ChatLimits
    from api.main import create_app

    started = asyncio.Event()
    cancelled = asyncio.Event()

    class Blocked(EchoModel):
        async def generate(self, *args, **kwargs):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def stream(self, *args, **kwargs):
            yield ModelTextDelta("first")
            await self.generate()

    model = Blocked()
    models = iter([model, EchoModel()])
    app = create_app(
        lambda: AgentRuntime(Agent("test", model=next(models))),
        limits=ChatLimits(max_in_flight=1, run_timeout=0.25),
    )
    async with client_for(app) as client:
        first = asyncio.create_task(client.post(path, json={"input": "go"}))
        try:
            await asyncio.wait_for(started.wait(), 2)
            other = "/v1/chat" if path.endswith("/stream") else "/v1/chat/stream"
            busy = await client.post(other, json={"input": "go"})
            assert busy.status_code == 503 and busy.json() == {"code": "overloaded"}
            assert busy.headers["retry-after"] == "1"
            assert (await client.get("/health")).status_code == 200
        finally:
            response = await first
        if path.endswith("/stream"):
            events = parse_events(response)
            assert [event for event, _ in events] == ["delta", "error"]
            assert events[-1][1]["code"] == "run_timeout"
        else:
            assert response.status_code == 504 and response.json()["code"] == "run_timeout"
        assert cancelled.is_set() and model.closed
        assert (await client.post(other, json={"input": "go"})).status_code == 200


def test_http_configuration_is_validated(monkeypatch):
    from api.limits import ChatLimits
    from api.main import create_app

    monkeypatch.setenv("AGENTIC_HTTP_MAX_IN_FLIGHT", "1")
    assert ChatLimits.from_env().max_in_flight == 1
    monkeypatch.setenv("AGENTIC_HTTP_RUN_TIMEOUT", "nan")
    with pytest.raises(ValueError, match="AGENTIC_HTTP_RUN_TIMEOUT"):
        create_app(lambda: None)


async def test_http_admission_over_real_loopback_socket():
    import uvicorn

    from api.limits import ChatLimits
    from api.main import create_app

    app = create_app(
        lambda: AgentRuntime(Agent("test", model=EchoModel())),
        limits=ChatLimits(max_body_bytes=32, max_in_flight=1),
    )

    async def upload():
        yield b'{"input":"'
        yield b"x" * 32 + b'"}'

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:

            async def wait_for_server():
                while not server.started:
                    if task.done():
                        await task
                        pytest.fail("Uvicorn exited before startup")
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_for_server(), timeout=5)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5) as client:
                large = await client.post("/v1/chat", content=upload())
                assert (large.status_code, large.json()) == (413, {"code": "body_too_large"})
                result = await client.post("/v1/chat/stream", json={"input": "hello"})
                events = parse_events(result)
                assert [event for event, _ in events] == ["delta", "completed"]
                assert events[-1][1]["output"] == "hello"
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=5)


async def test_json_disconnect_closes_runtime_and_releases_capacity():
    from api.limits import ChatLimits
    from api.main import create_app

    started = asyncio.Event()

    class Blocked(EchoModel):
        async def generate(self, *args, **kwargs):
            started.set()
            await asyncio.Future()

    model = Blocked()
    models = iter([model, EchoModel()])
    app = create_app(
        lambda: AgentRuntime(Agent("test", model=next(models))),
        limits=ChatLimits(max_in_flight=1),
    )
    body = deque([{"type": "http.request", "body": b'{"input":"go"}'}])

    async def receive():
        if body:
            return body.popleft()
        await started.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        pytest.fail(f"Unexpected response after disconnect: {message['type']}")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "method": "POST",
        "path": "/v1/chat",
        "query_string": b"",
        "root_path": "",
        "headers": [(b"content-type", b"application/json")],
        "scheme": "http",
    }
    await asyncio.wait_for(app(scope, receive, send), 5)
    assert model.closed
    async with client_for(app) as client:
        assert (await client.post("/v1/chat", json={"input": "go"})).status_code == 200
