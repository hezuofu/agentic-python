import asyncio
import base64
import sqlite3
from contextlib import closing

import pytest

from agentic import Agent, AgentRuntime, Message, ModelResponse, ToolCall, function_tool
from agentic.tenancy import TenantPrincipal
from api.services.artifacts import ArtifactStore
from api.services.knowledge import KnowledgeService
from api.services.storage import default_registry
from api.services.workspace import WorkspaceError, WorkspaceStore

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


def _app(tmp_path, **options):
    from api.main import create_app

    registry = default_registry(tmp_path / "artifacts.db", local_root=tmp_path / "local_files")
    artifacts = ArtifactStore(tmp_path / "artifacts.db", registry=registry)
    workspace = WorkspaceStore(tmp_path / "workspace.db")
    knowledge = KnowledgeService(
        tmp_path / "knowledge.db", registry=registry, artifacts=artifacts, workspace=workspace
    )
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=_Model())),
        authenticate={"owner": PRINCIPAL}.get,
        workspace_store=workspace,
        artifact_store=artifacts,
        storage_registry=registry,
        knowledge_service=knowledge,
        **options,
    )
    return app, registry, artifacts, workspace


def _client(app):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local",
        headers={"Authorization": "Bearer owner"},
    )


@pytest.mark.asyncio
async def test_folders_create_nest_move_and_delete(tmp_path):
    app, *_ = _app(tmp_path)
    async with _client(app) as http:
        docs = await http.post("/v1/knowledge/folders", json={"name": "项目资料"})
        assert docs.status_code == 201
        folder = docs.json()
        assert folder["parent_id"] is None and folder["document_count"] == 0

        child = await http.post(
            "/v1/knowledge/folders", json={"name": "周报", "parent_id": folder["id"]}
        )
        assert child.status_code == 201
        child_id = child.json()["id"]

        duplicate = await http.post(
            "/v1/knowledge/folders", json={"name": "周报", "parent_id": folder["id"]}
        )
        assert duplicate.status_code == 409

        cycle = await http.patch(
            f"/v1/knowledge/folders/{folder['id']}", json={"parent_id": child_id}
        )
        assert cycle.status_code == 422

        nested = await http.delete(f"/v1/knowledge/folders/{folder['id']}")
        assert nested.status_code == 409

        renamed = await http.patch(
            f"/v1/knowledge/folders/{child_id}", json={"name": "周报归档", "parent_id": None}
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "周报归档" and renamed.json()["parent_id"] is None

        listing = (await http.get("/v1/knowledge/folders")).json()
        assert {item["id"] for item in listing} == {folder["id"], child_id}

        assert (await http.delete(f"/v1/knowledge/folders/{folder['id']}")).status_code == 204
        assert (await http.delete(f"/v1/knowledge/folders/{child_id}")).status_code == 204
        assert (await http.get("/v1/knowledge/folders")).json() == []


@pytest.mark.asyncio
async def test_documents_crud_search_edit_and_storage_cleanup(tmp_path):
    app, registry, *_ = _app(tmp_path)
    async with _client(app) as http:
        folder = (await http.post("/v1/knowledge/folders", json={"name": "方案"})).json()

        created = await http.post(
            "/v1/knowledge/documents",
            json={
                "name": "上线方案.md",
                "content": "# 上线方案\n\n灰度发布与回滚步骤",
                "folder_id": folder["id"],
            },
        )
        assert created.status_code == 201
        doc = created.json()
        assert doc["name"] == "上线方案.md"
        assert doc["media_type"] == "text/markdown"
        assert doc["source"] == "created"
        assert doc["uri"] and doc["uri"].startswith("server://")
        assert doc["folder_id"] == folder["id"]

        unsupported = await http.post(
            "/v1/knowledge/documents", json={"name": "archive.exe", "content": "x"}
        )
        assert unsupported.status_code == 422

        content = await http.get(f"/v1/knowledge/documents/{doc['id']}/content")
        assert content.status_code == 200
        assert content.text == "# 上线方案\n\n灰度发布与回滚步骤"
        assert content.headers["content-type"].startswith("text/markdown")

        hits = (await http.get("/v1/knowledge/documents", params={"q": "灰度"})).json()
        assert [item["id"] for item in hits] == [doc["id"]]
        misses = (await http.get("/v1/knowledge/documents", params={"q": "不存在"})).json()
        assert misses == []

        unfiled = (await http.get("/v1/knowledge/documents", params={"folder_id": "root"})).json()
        assert unfiled == []
        scoped = (
            await http.get("/v1/knowledge/documents", params={"folder_id": folder["id"]})
        ).json()
        assert [item["id"] for item in scoped] == [doc["id"]]

        edited = await http.put(
            f"/v1/knowledge/documents/{doc['id']}/content", json={"content": "# 上线方案 v2"}
        )
        assert edited.status_code == 200
        assert edited.json()["size"] == len("# 上线方案 v2".encode())
        assert edited.json()["etag"] != doc["etag"]
        assert (await http.get(f"/v1/knowledge/documents/{doc['id']}/content")).text == (
            "# 上线方案 v2"
        )

        favorite = await http.patch(
            f"/v1/knowledge/documents/{doc['id']}", json={"favorite": True, "folder_id": None}
        )
        assert favorite.json()["favorite"] is True and favorite.json()["folder_id"] is None
        favorites = (
            await http.get("/v1/knowledge/documents", params={"filter": "favorite"})
        ).json()
        assert [item["id"] for item in favorites] == [doc["id"]]

        renamed = await http.patch(
            f"/v1/knowledge/documents/{doc['id']}", json={"name": "上线方案.md"}
        )
        assert renamed.status_code == 200

        detail = (await http.get(f"/v1/knowledge/documents/{doc['id']}")).json()
        assert detail["text"] == "# 上线方案 v2"

        with pytest.raises(WorkspaceError):
            await registry.get(doc["uri"])
        uri = edited.json()["uri"]
        assert (await http.delete(f"/v1/knowledge/documents/{doc['id']}")).status_code == 204
        assert (await http.get(f"/v1/knowledge/documents/{doc['id']}")).status_code == 404
        with pytest.raises(WorkspaceError):
            await registry.get(uri)


@pytest.mark.asyncio
async def test_upload_and_links(tmp_path):
    app, *_ = _app(tmp_path)
    async with _client(app) as http:
        payload = "name,qty\nkeyboard,2\n"
        uploaded = await http.post(
            "/v1/knowledge/documents/upload",
            json={
                "name": "清单.csv",
                "content_base64": base64.b64encode(payload.encode()).decode(),
            },
        )
        assert uploaded.status_code == 201
        assert uploaded.json()["source"] == "upload"
        assert uploaded.json()["media_type"] == "text/csv"
        assert (
            await http.get(f"/v1/knowledge/documents/{uploaded.json()['id']}/content")
        ).text == (payload)

        bad64 = await http.post(
            "/v1/knowledge/documents/upload",
            json={"name": "清单.csv", "content_base64": "not base64!!"},
        )
        assert bad64.status_code == 422

        link = await http.post(
            "/v1/knowledge/documents/link",
            json={"url": "https://example.com/docs/guide", "name": "接入指南"},
        )
        assert link.status_code == 201
        body = link.json()
        assert body["source"] == "link" and body["url"] == "https://example.com/docs/guide"
        assert body["uri"] is None
        assert (await http.get(f"/v1/knowledge/documents/{body['id']}/content")).text == (
            "https://example.com/docs/guide"
        )

        invalid = await http.post(
            "/v1/knowledge/documents/link", json={"url": "file:///etc/passwd"}
        )
        assert invalid.status_code == 422

        edit_link = await http.put(
            f"/v1/knowledge/documents/{body['id']}/content", json={"content": "x"}
        )
        assert edit_link.status_code == 409


@pytest.mark.asyncio
async def test_task_artifacts_group_by_session_and_save_to_knowledge(tmp_path):
    @function_tool
    def write_file(path: str, content: str) -> dict:
        return {"path": path, "content": content}

    call = ToolCall("write_file", {"path": "reports/weekly.md", "content": "# 周报\n完成 A"}, "1")
    result = await AgentRuntime(Agent("chat", model=_Model(call), tools=[write_file])).run("write")
    app, registry, artifacts, workspace = _app(tmp_path)
    await artifacts.record(PRINCIPAL, RUN_ID, result)
    project = workspace.projects(PRINCIPAL, "工作区")
    session = workspace.sessions(PRINCIPAL, project.id, "周报整理")
    workspace.bind_run(PRINCIPAL, RUN_ID, session.id, 0)

    async with _client(app) as http:
        groups = (await http.get("/v1/knowledge/tasks")).json()
        assert len(groups) == 1
        group = groups[0]
        assert group["title"] == "周报整理"
        assert group["run_id"] == RUN_ID and group["session_id"] == session.id
        artifact = group["artifacts"][0]
        assert artifact["name"] == "reports/weekly.md"

        saved = await http.post(f"/v1/knowledge/tasks/{artifact['id']}/save", json={})
        assert saved.status_code == 201
        doc = saved.json()
        assert doc["source"] == "artifact"
        assert doc["name"] == "weekly.md"
        assert doc["uri"] != artifact["uri"]

        again = await http.post(f"/v1/knowledge/tasks/{artifact['id']}/save", json={})
        assert again.status_code == 201 and again.json()["id"] == doc["id"]
        assert len((await http.get("/v1/knowledge/documents")).json()) == 1

        content = await http.get(f"/v1/knowledge/documents/{doc['id']}/content")
        assert content.text == "# 周报\n完成 A"
        assert (await http.get(f"/v1/files/{artifact['id']}/content")).content == (
            "# 周报\n完成 A".encode()
        )
        original = content.content
        path = f"/v1/knowledge/documents/{doc['id']}"
        assert (await http.put(f"{path}/content", json={"content": "edited"})).status_code == 200
        assert (await http.get(f"{path}/content")).content == b"edited"
        assert (await http.delete(path)).status_code == 204
        assert (await http.get(f"/v1/files/{artifact['id']}/content")).content == original


@pytest.mark.parametrize("action", ["edit", "delete", "save"])
async def test_existing_shared_artifact_rows_never_mutate_source(tmp_path, action):
    from api.services.storage import make_key

    app, registry, artifacts, _ = _app(tmp_path)
    ref = await registry.backend(registry.default).put(
        make_key("tenant", "owner", "artifacts", "original.txt"),
        b"original",
        media_type="text/plain",
    )
    file_id, doc_id = "1" * 32, "2" * 32
    with closing(artifacts._open()) as db, db:
        db.execute(
            "INSERT INTO run_artifacts (id, run_id, tenant, subject, name, media_type, content, "
            "uri, etag, size) VALUES (?, ?, ?, ?, ?, ?, X'', ?, ?, ?)",
            (
                file_id,
                RUN_ID,
                "tenant",
                "owner",
                "original.txt",
                "text/plain",
                ref.uri,
                ref.etag,
                ref.size,
            ),
        )
    with closing(sqlite3.connect(tmp_path / "knowledge.db")) as db, db:
        db.execute("""CREATE TABLE knowledge_documents (
            id TEXT PRIMARY KEY, tenant TEXT, subject TEXT, folder_id TEXT, name TEXT,
            media_type TEXT, size INTEGER, uri TEXT, etag TEXT, source TEXT, url TEXT,
            text TEXT, favorite INTEGER, created_at TEXT, updated_at TEXT, opened_at TEXT)""")
        db.execute(
            "INSERT INTO knowledge_documents VALUES (?, 'tenant', 'owner', NULL, 'original.txt', "
            "'text/plain', ?, ?, ?, 'artifact', NULL, 'original', 1, '', '', '')",
            (doc_id, ref.size, ref.uri, ref.etag),
        )
    async with _client(app) as http:
        path = f"/v1/knowledge/documents/{doc_id}"
        save_path = f"/v1/knowledge/tasks/{file_id}/save"
        if action == "edit":
            edited = await http.put(f"{path}/content", json={"content": "edited"})
            assert edited.status_code == 200 and edited.json()["uri"] != ref.uri
            assert (await http.post(save_path, json={})).json()["id"] == doc_id
            assert (await http.get(f"{path}/content")).content == b"edited"
        elif action == "save":
            saved = (await http.post(save_path, json={})).json()
            assert saved["id"] == doc_id and saved["favorite"] is True and saved["uri"] != ref.uri
            assert (await http.get(f"{path}/content")).content == b"original"
        assert (await http.delete(path)).status_code == 204
        assert (await http.get(f"/v1/files/{file_id}/content")).content == b"original"


async def test_concurrent_saves_share_one_copy(tmp_path, monkeypatch):
    _, registry, artifacts, _ = _app(tmp_path)
    from api.services.storage import make_key

    backend = registry.backend(registry.default)
    ref = await backend.put(
        make_key("tenant", "owner", "artifacts", "original.txt"),
        b"original",
        media_type="text/plain",
    )
    file_id = "1" * 32
    with closing(artifacts._open()) as db, db:
        db.execute(
            "INSERT INTO run_artifacts (id, run_id, tenant, subject, name, media_type, content, "
            "uri, etag, size) VALUES (?, ?, ?, ?, ?, ?, X'', ?, ?, ?)",
            (
                file_id,
                RUN_ID,
                "tenant",
                "owner",
                "original.txt",
                "text/plain",
                ref.uri,
                ref.etag,
                ref.size,
            ),
        )
    both_written = asyncio.Event()
    copies = []
    put = backend.put

    async def delayed_put(*args, **kwargs):
        copy = await put(*args, **kwargs)
        copies.append(copy.uri)
        if len(copies) == 2:
            both_written.set()
        await both_written.wait()
        return copy

    monkeypatch.setattr(backend, "put", delayed_put)
    first, second = [
        KnowledgeService(tmp_path / "knowledge.db", registry=registry, artifacts=artifacts)
        for _ in range(2)
    ]
    a, b = await asyncio.wait_for(
        asyncio.gather(
            first.save_artifact(PRINCIPAL, file_id), second.save_artifact(PRINCIPAL, file_id)
        ),
        timeout=5,
    )
    assert a.id == b.id and a.uri == b.uri
    assert len(first.list_documents(PRINCIPAL)) == 1
    with pytest.raises(WorkspaceError, match="file_not_found"):
        await registry.get(next(uri for uri in copies if uri != a.uri))


async def test_knowledge_requires_authentication_and_bounds_large_bodies(tmp_path):
    from api.limits import ChatLimits
    from api.main import create_app
    from api.services.storage import MAX_FILE_BYTES

    app, registry, *_ = _app(tmp_path, limits=ChatLimits(max_in_flight=1, body_timeout=0.2))
    with pytest.raises(ValueError, match="Knowledge base requires authentication"):
        create_app(
            knowledge_service=KnowledgeService(tmp_path / "unprotected.db", registry=registry)
        )

    async with _client(app) as http:
        upload = "/v1/knowledge/documents/upload"
        assert (
            await http.get("/v1/knowledge/documents", headers={"Authorization": ""})
        ).status_code == 401
        for size, status in [(MAX_FILE_BYTES, 201), (MAX_FILE_BYTES + 1, 413), (2_100_000, 413)]:
            result = await http.post(
                upload,
                json={
                    "name": "max.txt",
                    "content_base64": "YWFh" * (size // 3)
                    + base64.b64encode(b"a" * (size % 3)).decode(),
                },
            )
            assert result.status_code == status
            if size == MAX_FILE_BYTES:
                assert result.json()["size"] == size
            else:
                assert result.json()["code"] == (
                    "artifact_limit" if size == MAX_FILE_BYTES + 1 else "body_too_large"
                )
        text = "\U0001f600" * 200_000
        created = await http.post(
            "/v1/knowledge/documents", json={"name": "text.txt", "content": text}
        )
        assert created.status_code == 201
        edited = await http.put(
            f"/v1/knowledge/documents/{created.json()['id']}/content", json={"content": text}
        )
        assert edited.status_code == 200 and edited.json()["text"] == text

        started = asyncio.Event()

        async def slow_body():
            started.set()
            yield b'{"name":'
            await asyncio.Future()

        pending = asyncio.create_task(http.post(upload, content=slow_body()))
        await started.wait()
        assert (await http.get("/v1/knowledge/documents")).status_code == 503
        assert (await pending).json() == {"code": "body_timeout"}
        assert (await http.get("/v1/knowledge/documents")).status_code == 200
