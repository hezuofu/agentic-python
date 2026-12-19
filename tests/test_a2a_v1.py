import asyncio
import socket
import sys
from contextlib import aclosing

import pytest
import pytest_asyncio

from agentic import (
    A2AProtocolError,
    A2ARegistry,
    A2AToolProvider,
    Agent,
    AgentRuntime,
    ToolPlugin,
    connect_a2a,
)
from agentic.models import CallableModel
from agentic.protocol import ModelResponse, ToolCall

CALLBACK = "https://callbacks.example.invalid/task-events"
SIGNING_KEY = b"test-only-symmetric-signing-key-of-sufficient-length"


@pytest_asyncio.fixture(loop_scope="function")
async def peer():
    sdk = pytest.importorskip("a2a.types")
    import uvicorn
    from a2a.server.request_handlers.request_handler import RequestHandler
    from a2a.server.routes.agent_card_routes import create_agent_card_routes
    from a2a.server.routes.jsonrpc_routes import create_jsonrpc_routes
    from a2a.utils.signing import create_agent_card_signer, create_signature_verifier
    from starlette.applications import Starlette

    task = sdk.Task(
        id="task-1", context_id="ctx-1", status=sdk.TaskStatus(state="TASK_STATE_WORKING")
    )
    calls = []
    observed_auth = []

    def message(text):
        return sdk.Message(message_id="reply-1", role="ROLE_AGENT", parts=[sdk.Part(text=text)])

    class Handler(RequestHandler):
        async def on_message_send(self, params, context):
            payload = params.message
            calls.append(payload)
            text = payload.parts[0].text
            if text == "fail":
                raise RuntimeError("private-peer-diagnostic")
            if text == "begin" or payload.task_id:
                return task
            return message("remote-" + text)

        async def on_get_task(self, params, context):
            return task

        async def on_list_tasks(self, params, context):
            return sdk.ListTasksResponse(
                tasks=[task], total_size=2, page_size=1, next_page_token="p2"
            )

        async def on_cancel_task(self, params, context):
            return sdk.Task(
                id=task.id,
                context_id=task.context_id,
                status=sdk.TaskStatus(state="TASK_STATE_CANCELED"),
            )

        async def on_message_send_stream(self, params, context):
            yield message("stream-" + params.message.parts[0].text)

        async def on_subscribe_to_task(self, params, context):
            yield task
            yield sdk.TaskStatusUpdateEvent(
                task_id=task.id,
                context_id=task.context_id,
                status=sdk.TaskStatus(state="TASK_STATE_COMPLETED"),
            )

        async def on_create_task_push_notification_config(self, params, context):
            return sdk.TaskPushNotificationConfig(
                task_id=params.task_id, id="push-1", url=params.url
            )

        async def on_get_task_push_notification_config(self, params, context):
            return sdk.TaskPushNotificationConfig(
                task_id=params.task_id, id=params.id, url=CALLBACK
            )

        async def on_list_task_push_notification_configs(self, params, context):
            return sdk.ListTaskPushNotificationConfigsResponse(
                configs=[
                    sdk.TaskPushNotificationConfig(
                        task_id=params.task_id, id="push-1", url=CALLBACK
                    )
                ]
            )

        async def on_delete_task_push_notification_config(self, params, context):
            assert (params.task_id, params.id) == (task.id, "push-1")

        async def on_get_extended_agent_card(self, params, context):
            return card

    def key_provider(kid, jku):
        assert kid == "local-test" and jku is None
        return SIGNING_KEY

    verifier = create_signature_verifier(key_provider, ["HS256"])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/rpc"
        card = sdk.AgentCard(
            name="test-peer",
            version="1",
            description="Return synthetic tokens",
            supported_interfaces=[
                sdk.AgentInterface(url=url, protocol_binding="JSONRPC", protocol_version="1.0")
            ],
            capabilities=sdk.AgentCapabilities(
                streaming=True, push_notifications=True, extended_agent_card=True
            ),
            default_input_modes=["text/plain"],
            default_output_modes=["text/plain"],
            skills=[sdk.AgentSkill(id="echo", name="echo", description="Echo", tags=["test"])],
        )
        create_agent_card_signer(SIGNING_KEY, {"alg": "HS256", "kid": "local-test"})(card)
        app = Starlette(
            routes=[*create_agent_card_routes(card), *create_jsonrpc_routes(Handler(), "/rpc")]
        )

        async def capture_auth(scope, receive, send):
            if scope["type"] == "http":
                observed_auth.append((scope["path"], dict(scope["headers"]).get(b"authorization")))
            await app(scope, receive, send)

        server = uvicorn.Server(uvicorn.Config(capture_auth, log_level="critical", lifespan="on"))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:

            async def wait_started():
                while not server.started:
                    if serving.done():
                        await serving
                        raise RuntimeError("A2A fixture server did not start")
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_started(), 5)
            yield sdk, url, calls, observed_auth, verifier
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, 5)


async def test_official_peer_discovery_task_operations_and_streams(peer):
    sdk, url, calls, observed_auth, verifier = peer
    async with connect_a2a(
        url, headers={"Authorization": "Bearer fixture"}, verify_card=verifier
    ) as client:
        assert client.card.name == "test-peer"
        client.card.name = "local-mutation"
        assert (await client.get_extended_card()).name == "test-peer"
        assert (await client.send_message("alpha")).parts[0].text == "remote-alpha"
        assert not calls[0].task_id and not calls[0].context_id
        task = await client.send_message("begin", return_immediately=True)
        assert (
            await client.send_message("continue", task_id=task.id, context_id=task.context_id)
        ).id == task.id
        assert (await client.get_task(task.id, context_id=task.context_id)).id == task.id
        with pytest.raises(A2AProtocolError, match="mismatched"):
            await client.get_task("unrelated")
        page = await client.list_tasks(
            sdk.ListTasksRequest(context_id=task.context_id, page_size=1)
        )
        assert page.tasks[0].id == task.id and page.next_page_token == "p2"
        async with aclosing(
            client.subscribe_to_task(task.id, context_id=task.context_id)
        ) as events:
            assert [event.WhichOneof("payload") async for event in events] == [
                "task",
                "status_update",
            ]
        async with aclosing(client.send_streaming_message("beta")) as events:
            assert [e.message.parts[0].text async for e in events] == ["stream-beta"]
        assert (await client.cancel_task(task.id)).status.state == sdk.TaskState.TASK_STATE_CANCELED
        with pytest.raises(A2AProtocolError, match="RPC error") as error:
            await client.send_message("fail")
        assert error.value.rpc_code is not None and "private-peer" not in str(error.value)
    assert observed_auth[0] == ("/.well-known/agent-card.json", None)
    assert all(path == "/rpc" and token == b"Bearer fixture" for path, token in observed_auth[1:])


async def test_push_configs_and_signed_discovery_failure(peer):
    sdk, url, _, observed_auth, verifier = peer
    from a2a.utils.signing import create_signature_verifier

    bad_verifier = create_signature_verifier(
        lambda kid, jku: b"other-key-material-for-invalid-test", ["HS256"]
    )
    with pytest.raises(A2AProtocolError, match="signature"):
        async with connect_a2a(url, verify_card=bad_verifier):
            pytest.fail("bad signature accepted")
    assert observed_auth == [("/.well-known/agent-card.json", None)]

    async with connect_a2a(url, verify_card=verifier, allowed_callbacks={CALLBACK}) as client:
        wrong = sdk.TaskPushNotificationConfig(task_id="task-1", url="https://other.example/notify")
        with pytest.raises(PermissionError, match="not allowed"):
            await client.create_push_config(wrong)
        config = await client.create_push_config(
            sdk.TaskPushNotificationConfig(task_id="task-1", url=CALLBACK)
        )
        assert config.id == "push-1"
        assert (await client.get_push_config("task-1", config.id)).url == CALLBACK
        page = await client.list_push_configs(
            sdk.ListTaskPushNotificationConfigsRequest(task_id="task-1")
        )
        assert [item.id for item in page.configs] == [config.id]
        await client.delete_push_config("task-1", config.id)


async def test_v1_peer_is_available_as_runtime_tool(peer):
    _, url, calls, _, _ = peer

    def generate(messages, tools, *, system):
        assert [tool["name"] for tool in tools] == ["peer"]
        if messages[-1].role == "user":
            return ModelResponse(tool_calls=[ToolCall("peer", {"message": "gamma"}, "tool-1")])
        assert "remote-gamma" in messages[-1].content
        return ModelResponse(text="ok")

    async with connect_a2a(url) as client:
        provider = A2AToolProvider(A2ARegistry().register(client.as_agent("peer")))
        async with AgentRuntime(
            Agent("test", model=CallableModel(generate)), plugins=[ToolPlugin(provider)]
        ) as runtime:
            result = await runtime.run("go")
    assert result.final_output == "ok" and len(calls) == 1


async def test_a2a_example_calls_trusted_loopback_peer(peer, monkeypatch):
    _, url, _, _, _ = peer
    monkeypatch.delenv("A2A_TOKEN", raising=False)
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "examples/a2a_client.py",
        url,
        "hello",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), 15)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode == 0, errors.decode(errors="replace")
    assert b"remote-hello" in output


async def test_connection_rejects_cross_origin_before_network():
    with pytest.raises(ValueError, match="share an origin"):
        async with connect_a2a(
            "https://approved.example/rpc", card_url="https://other.example/card"
        ):
            pytest.fail("unapproved origin reached")
