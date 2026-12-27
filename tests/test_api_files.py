import sqlite3

import pytest

from agentic import Agent, AgentRuntime, Message, ModelResponse, ToolCall, function_tool
from agentic.tenancy import TenantPrincipal
from api.services.artifacts import ArtifactStore, tool_file_artifacts
from api.services.storage import default_registry, make_key

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")

PRINCIPAL = TenantPrincipal("tenant", "owner", {"chat": ()}, True)
RUN_ID = "a" * 32


class _Model:
    def __init__(self, tool_call: ToolCall | None = None):
        self.tool_call = tool_call

    async def generate(self, messages, tools, *, system):
        if self.tool_call and any(
            isinstance(item, Message) and item.role == "tool" for item in messages
        ):
            return ModelResponse(text="done")
        if self.tool_call:
            return ModelResponse(tool_calls=[self.tool_call])
        return ModelResponse(text="plain answer")

    async def stream(self, messages, tools, *, system):
        yield await self.generate(messages, tools, system=system)


def _app(tmp_path, *, default_backend: str = "server", model=None):
    from api.main import create_app

    registry = default_registry(tmp_path / "artifacts.db", local_root=tmp_path / "local_files")
    registry.default = default_backend
    store = ArtifactStore(tmp_path / "artifacts.db", registry=registry)
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=model or _Model())),
        authenticate={"owner": PRINCIPAL}.get,
        artifact_store=store,
        storage_registry=registry,
    )
    return app, store, registry


def _client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local",
        headers={"Authorization": "Bearer owner"},
    )


@pytest.mark.asyncio
async def test_existing_local_uri_becomes_artifact_and_serves_unified_api(tmp_path):
    app, store, registry = _app(tmp_path)
    local = registry.backend("local")
    key = make_key("tenant", "owner", "artifacts", "docs/report.md")
    ref = await local.put(key, b"cloud-or-local bytes", media_type="text/plain")

    @function_tool
    def publish_existing(uri: str, name: str) -> dict:
        return {"uri": uri, "name": name}

    call = ToolCall("publish_existing", {"uri": ref.uri, "name": "docs/report.md"}, "1")
    result = await AgentRuntime(Agent("chat", model=_Model(call), tools=[publish_existing])).run(
        "publish"
    )
    declared = tool_file_artifacts(result)
    assert len(declared) == 1
    assert declared[0].uri == ref.uri
    assert declared[0].content is None
    await store.record(PRINCIPAL, RUN_ID, result)

    async with _client(app) as http:
        files = (await http.get("/v1/files")).json()
        assert len(files) == 1
        assert files[0]["uri"] == ref.uri
        assert files[0]["size"] == len(b"cloud-or-local bytes")
        file_id = files[0]["id"]

        assert (await http.get(f"/v1/files/{file_id}")).json()["name"] == "docs/report.md"
        assert (await http.get(f"/v1/files/{file_id}/content")).content == b"cloud-or-local bytes"
        assert (await http.get(f"/v1/runs/{RUN_ID}/artifacts/{file_id}")).content == (
            b"cloud-or-local bytes"
        )
        assert (await http.get(f"/v1/files/{file_id}/url")).json() == {
            "url": f"/v1/files/{file_id}/content",
            "expires_in": 0,
        }
        assert (await http.delete(f"/v1/files/{file_id}")).status_code == 204
        assert (await http.get(f"/v1/files/{file_id}/content")).status_code == 404
    assert not await local.exists(key)


@pytest.mark.asyncio
async def test_inline_content_uses_default_backend_and_legacy_rows_migrate(tmp_path):
    @function_tool
    def write_file(path: str, content: str) -> dict:
        return {"path": path, "content": content}

    call = ToolCall("write_file", {"path": "output.txt", "content": "hello"}, "1")
    result = await AgentRuntime(Agent("chat", model=_Model(call), tools=[write_file])).run("write")
    app, store, registry = _app(tmp_path, default_backend="local")
    await store.record(PRINCIPAL, RUN_ID, result)
    row = store.list_files(PRINCIPAL)[0]
    assert row.uri and row.uri.startswith("local://")
    assert await registry.get(row.uri) == b"hello"

    # Insert a legacy row with bytes in the index table and no URI.
    legacy_id = "b" * 32
    with sqlite3.connect(store.path) as db:
        db.execute(
            "INSERT INTO run_artifacts VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 0)",
            (
                legacy_id,
                PRINCIPAL.tenant_id,
                PRINCIPAL.subject,
                RUN_ID,
                "old.txt",
                "text/plain",
                b"legacy bytes",
            ),
        )
    async with _client(app) as http:
        assert (await http.get(f"/v1/files/{legacy_id}/content")).content == b"legacy bytes"
    with sqlite3.connect(store.path) as db:
        saved = db.execute(
            "SELECT uri, content, size FROM run_artifacts WHERE id=?", (legacy_id,)
        ).fetchone()
    assert saved[0] and saved[0].startswith(f"{registry.default}://")
    assert saved[1] == b""
    assert saved[2] == len(b"legacy bytes")
