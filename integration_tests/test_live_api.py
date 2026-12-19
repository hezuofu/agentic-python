import asyncio
import json
import os
import secrets
import socket

import pytest

from agentic.memory import SQLiteLongTermMemory
from agentic.tenancy import TenantPrincipal, tenant_scope

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")

pytestmark = pytest.mark.integration


def parse_events(response):
    assert response.headers["content-type"].startswith("text/event-stream")
    return [
        (event.removeprefix("event: "), json.loads(data.removeprefix("data: ")))
        for event, data in (frame.splitlines() for frame in response.text.strip().split("\n\n"))
    ]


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
