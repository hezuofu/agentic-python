import asyncio

import pytest

from agentic import Agent, AgentRuntime, Message, ModelResponse, ToolCall, function_tool
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.tenancy import TenantPrincipal

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")


@pytest.fixture
def workspace(tmp_path):
    from api.main import create_app
    from api.services.artifacts import ArtifactStore
    from api.services.task_store import SQLiteTaskStore
    from api.services.workspace import WorkspaceStore

    calls = []

    @function_tool(needs_approval=True)
    def record(value: str) -> str:
        calls.append(value)
        return value

    @function_tool
    def write_file(path: str, content: str) -> dict:
        return {"path": path, "content": content}

    class Model:
        async def generate(self, messages, tools, *, system):
            last = messages[-1].content
            if any(
                isinstance(item, Message) and item.role == "tool" and item.name == "write_file"
                for item in messages
            ):
                return ModelResponse(text="Done")
            if last == "plan":
                assert not tools
                return ModelResponse(text='{"steps":["Draft the reply"]}')
            if "approved_plan" in last:
                return ModelResponse(
                    tool_calls=[
                        ToolCall(
                            "write_file",
                            {"path": "output.txt", "content": "file: Edited step"},
                            "1",
                        )
                    ]
                )
            if last == "approve":
                return ModelResponse(tool_calls=[ToolCall("record", {"value": "recorded"}, "1")])
            return ModelResponse(text=f"echo: {last}")

    grants = {"chat": ("record", "write_file")}
    auth = {
        "owner": TenantPrincipal("tenant", "owner", grants, True),
        "other": TenantPrincipal("tenant", "other", grants, True),
        "foreign": TenantPrincipal("foreign", "owner", grants, True),
    }

    def app(*, persistent_tasks=False):
        return create_app(
            lambda: AgentRuntime(Agent("chat", model=Model(), tools=[record, write_file])),
            authenticate=auth.get,
            checkpoint_store=SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="test"),
            workspace_store=WorkspaceStore(tmp_path / "workspace.db"),
            artifact_store=ArtifactStore(tmp_path / "artifacts.db"),
            task_store=SQLiteTaskStore(tmp_path / "tasks.db") if persistent_tasks else None,
        )

    return app, calls


def client(app, token="owner"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local",
        headers={"Authorization": f"Bearer {token}"},
    )


async def create_session(http, *, project_title="Project", title="Chat"):
    project = await http.post("/v1/projects", json={"title": project_title})
    assert project.status_code == 201
    project_id = project.json()["id"]
    response = await http.post(f"/v1/projects/{project_id}/sessions", json={"title": title})
    assert response.status_code == 201
    return response.json()["id"]


async def test_rename_session_preserves_history_and_isolates_accounts(workspace):
    make_app, _ = workspace
    app = make_app()
    async with (
        client(app) as http,
        client(app, "other") as other,
        client(app, "foreign") as foreign,
    ):
        session_id = await create_session(http, title="Old title")
        path = f"/v1/sessions/{session_id}"
        assert (
            await http.post("/v1/chat", json={"session_id": session_id, "input": "hello"})
        ).is_success
        before = (await http.get(path)).json()
        for outsider in (other, foreign):
            assert (await outsider.patch(path, json={"title": "Denied"})).status_code == 404
        for invalid in ("   ", "a" * 201, 7):
            assert (await http.patch(path, json={"title": invalid})).status_code == 422
        assert (await http.get(path)).json() == before
        updated = await http.patch(path, json={"title": "  New title  "})
        assert updated.status_code == 200, updated.text
        after = updated.json()
        assert after["title"] == "New title"
        assert after["updated_at"] >= before["updated_at"]
        for field in ("id", "project_id", "version", "archived"):
            assert after[field] == before[field]

    async with client(make_app()) as http:
        reloaded = (await http.get(path)).json()
        assert reloaded["title"] == "New title"
        assert reloaded["history"] == before["history"]
        matches = await http.post("/v1/sessions/search", json={"query": "new title"})
        assert [item["id"] for item in matches.json()["items"]] == [session_id]
        old = await http.post("/v1/sessions/search", json={"query": "old title"})
        assert old.json()["items"] == []


async def test_session_search_matches_persisted_history_and_isolates_accounts(workspace):
    make_app, _ = workspace
    app = make_app()
    path = "/v1/sessions/search"
    needle = "Stra\u00dfe \u5bf9\u8bdd %_"
    async with (
        client(app) as http,
        client(app, "other") as other,
        client(app, "foreign") as foreign,
    ):
        body_only = await create_session(http, project_title="First")
        title_only = await create_session(http, project_title="Second", title=needle)
        await create_session(http, title=needle.replace("%_", "ab"))
        await create_session(other, title=needle)
        await create_session(foreign, title=needle)
        assert (
            await http.post("/v1/chat", json={"input": needle, "session_id": body_only})
        ).is_success

    async with client(make_app()) as http:
        payload = {"query": f"  {needle.upper()}  ", "limit": 1}
        first = await http.post(path, json=payload)
        assert first.status_code == 200, first.text
        assert [item["id"] for item in first.json()["items"]] == [title_only]
        assert first.json()["next_offset"] == 1
        second = await http.post(path, json={**payload, "offset": 1})
        assert second.status_code == 200, second.text
        (item,) = second.json()["items"]
        assert item["id"] == body_only
        assert item["version"] == 1
        assert item["project_title"] == "First"
        assert "history" not in item
        assert second.json()["next_offset"] is None
        assert (await http.delete(f"/v1/sessions/{title_only}")).status_code == 204
        remaining = await http.post(path, json=payload)
        assert [item["id"] for item in remaining.json()["items"]] == [body_only]
        assert remaining.json()["next_offset"] is None


async def test_session_search_rejects_invalid_input_and_requires_authentication(workspace):
    make_app, _ = workspace
    async with client(make_app()) as http:
        path = "/v1/sessions/search"
        for invalid in ({"query": "   "}, {"limit": "1"}, {"limit": 51}, {"offset": -1}):
            assert (await http.post(path, json={"query": "chat", **invalid})).status_code == 422
        response = await http.post(path, json={"query": "chat"}, headers={"Authorization": ""})
        assert response.status_code == 401


async def test_session_search_exposes_message_index_and_excerpt(workspace):
    make_app, _ = workspace
    async with client(make_app()) as http:
        session_id = await create_session(http, title="Plain title")
        await http.post("/v1/chat", json={"session_id": session_id, "input": "first"})
        await http.post("/v1/chat", json={"session_id": session_id, "input": "the needle 42"})
        hits = await http.post("/v1/sessions/search", json={"query": "needle"})
        (hit,) = hits.json()["items"]
        assert hit["id"] == session_id
        assert hit["message_index"] == 2
        assert "needle 42" in hit["excerpt"]
        title_hits = await http.post("/v1/sessions/search", json={"query": "plain title"})
        (title_hit,) = title_hits.json()["items"]
        assert title_hit["message_index"] is None
        assert title_hit["excerpt"] is None


async def test_sessions_can_be_archived_and_filtered(workspace):
    make_app, _ = workspace
    app = make_app()
    async with client(app) as http, client(app, "other") as other:
        project = (await http.post("/v1/projects", json={"title": "P"})).json()
        first = await http.post(f"/v1/projects/{project['id']}/sessions", json={"title": "A"})
        second = await http.post(f"/v1/projects/{project['id']}/sessions", json={"title": "B"})
        first_id, second_id = first.json()["id"], second.json()["id"]
        path = f"/v1/projects/{project['id']}/sessions"
        assert [item["id"] for item in (await http.get(path)).json()] == [second_id, first_id]

        archived = await http.patch(f"/v1/sessions/{first_id}", json={"archived": True})
        assert archived.status_code == 200, archived.text
        assert archived.json()["archived"] is True
        assert (
            await other.patch(f"/v1/sessions/{first_id}", json={"archived": True})
        ).status_code == 404
        assert [item["id"] for item in (await http.get(path)).json()] == [second_id]
        assert [
            item["id"] for item in (await http.get(path, params={"archived": "archived"})).json()
        ] == [first_id]
        assert [
            item["id"] for item in (await http.get(path, params={"archived": "all"})).json()
        ] == [
            second_id,
            first_id,
        ]
        assert (await http.get(path, params={"archived": "bogus"})).status_code == 422

        # Writing a message un-archives nothing, but bumps the sort order.
        await http.post("/v1/chat", json={"session_id": first_id, "input": "again"})
        assert [item["id"] for item in (await http.get(path)).json()] == [second_id]
        restored = await http.patch(f"/v1/sessions/{first_id}", json={"archived": False})
        assert restored.json()["archived"] is False
        assert [item["id"] for item in (await http.get(path)).json()] == [first_id, second_id]
        for invalid in ({}, {"archived": "yes"}, {"title": "x", "extra": 1}):
            assert (await http.patch(f"/v1/sessions/{first_id}", json=invalid)).status_code == 422


async def test_projects_rename_and_delete_cascade(workspace):
    make_app, _ = workspace
    app = make_app()
    async with client(app) as http, client(app, "other") as other:
        project = (await http.post("/v1/projects", json={"title": "Draft"})).json()
        session_id = (
            await http.post(f"/v1/projects/{project['id']}/sessions", json={"title": "Chat"})
        ).json()["id"]
        await http.post("/v1/chat", json={"session_id": session_id, "input": "hello"})
        path = f"/v1/projects/{project['id']}"
        for outsider in (other,):
            assert (await outsider.patch(path, json={"title": "X"})).status_code == 404
            assert (await outsider.delete(path)).status_code == 404
        for invalid in ("   ", 7, "a" * 201):
            assert (await http.patch(path, json={"title": invalid})).status_code == 422

        renamed = await http.patch(path, json={"title": "  Renamed  "})
        assert renamed.status_code == 200, renamed.text
        assert renamed.json() == {"id": project["id"], "title": "Renamed"}
        assert [item["id"] for item in (await http.get("/v1/projects")).json()] == [project["id"]]

    async with client(make_app()) as http:
        assert (await http.delete(path)).status_code == 204
        assert (await http.get("/v1/projects")).json() == []
        assert (await http.get(f"/v1/sessions/{session_id}")).status_code == 404
        assert (await http.get(f"{path}/sessions")).status_code == 404
        assert (await http.post("/v1/sessions/search", json={"query": "hello"})).json()[
            "items"
        ] == []


async def test_legacy_workspace_database_is_migrated(tmp_path):
    import sqlite3

    from api.services.workspace import WorkspaceStore

    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            CREATE TABLE workspace_projects (id TEXT PRIMARY KEY, title TEXT NOT NULL,
                tenant TEXT NOT NULL, subject TEXT NOT NULL);
            CREATE TABLE workspace_sessions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
                title TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE workspace_versions (session_id TEXT NOT NULL, version INTEGER NOT NULL,
                parent INTEGER, history TEXT NOT NULL, PRIMARY KEY (session_id, version));
            INSERT INTO workspace_projects VALUES ('p1', 'Legacy', 'tenant', 'owner');
            INSERT INTO workspace_sessions VALUES ('s1', 'p1', 'Old chat', 0);
            INSERT INTO workspace_versions VALUES ('s1', 0, NULL, '[]');
            """
        )

    store = WorkspaceStore(path)
    principal = TenantPrincipal("tenant", "owner", {"chat": ()}, True)
    (session,) = store.sessions(principal, "p1")
    assert session.id == "s1" and session.archived is False and session.updated_at > 0
    assert [item.id for item in store.sessions(principal, "p1", view="archived")] == []
    assert store.update_session(principal, "s1", archived=True).archived is True


async def task_state(http, path, status):
    from anyio import fail_after

    with fail_after(5):
        state = (await http.get(path)).json()
        while state["status"] != status:
            state = (await http.get(path, params={"after": state["revision"]})).json()
            await asyncio.sleep(0)
        return state


async def test_workspace_plan_checkpoint_branch_and_artifact(workspace):
    make_app, _ = workspace
    app = make_app()
    schema = app.openapi()
    assert "SessionHistory" in schema["components"]["schemas"]
    assert "TaskView" in schema["components"]["schemas"]
    assert "ArtifactView" in schema["components"]["schemas"]
    async with client(app) as http, client(app, "other") as other:
        key = await create_session(http)
        path = f"/v1/sessions/{key}"
        assert (await other.get(path)).status_code == 404
        invalid = await http.post("/v1/chat", json={"input": "plan", "plan": {"steps": [1]}})
        assert invalid.status_code == 422
        plan = await http.post(
            "/v1/chat", json={"input": "plan", "mode": "plan_only", "session_id": key}
        )
        assert plan.json()["output"] == {"steps": ["Draft the reply"]}
        assert (await http.get(path)).json()["version"] == 0
        result = await http.post(
            "/v1/chat", json={"input": "run", "session_id": key, "plan": {"steps": ["Edited step"]}}
        )
        assert result.status_code == 200
        data = result.json()
        assert data["output"] == "Done"
        run_id = data["run_id"]
        assert (await http.get(path)).json()["version"] == 1
        steps = f"{path}/runs/{run_id}/steps"
        assert (await http.get(steps)).json() == [
            {"turn": 0, "agent": "chat"},
            {"turn": 1, "agent": "chat"},
        ]
        branch = await http.post(f"{steps}/0/branch", json={"title": "Fork"})
        assert branch.status_code == 201
        branched = branch.json()["id"]
        assert len((await http.get(f"/v1/sessions/{branched}")).json()["history"]) == 1
        assert (
            await http.post("/v1/chat", json={"input": "continue", "session_id": branched})
        ).is_success
        artifacts = f"/v1/runs/{run_id}/artifacts"
        assert len(data["artifacts"]) == 1
        assert data["artifacts"][0]["name"] == "output.txt"
        assert (await http.get(artifacts)).json() == data["artifacts"]
        preview = f"{artifacts}/{data['artifacts'][0]['id']}"
        assert (await http.get(preview)).text == "file: Edited step"
        assert (await other.get(preview)).status_code == 404
        assert (await http.delete(path)).status_code == 204


async def test_workspace_approval_survives_restart_and_commits_once(workspace):
    make_app, calls = workspace
    async with client(make_app()) as http:
        key = await create_session(http)
        paused = await http.post("/v1/chat", json={"input": "approve", "session_id": key})
        assert paused.status_code == 409
        assert paused.json()["code"] == "approval_required"
        approval = f"/v1/runs/{paused.json()['run_id']}/approval"
    async with client(make_app()) as http, client(make_app(), "other") as other:
        assert (await other.get(approval)).status_code == 404
        detail = await http.get(approval)
        request = {"request_id": detail.json()["request_id"], "approved": True}
        assert (await http.post(approval, json=request)).status_code == 200
        assert (await http.post(approval, json=request)).status_code == 409
        history = (await http.get(f"/v1/sessions/{key}")).json()
        assert history["version"] == 1
        assert history["history"][-1]["content"] == "echo: recorded"
        assert calls == ["recorded"]


@pytest.mark.parametrize("cancel", [False, True])
async def test_background_approval_updates_task(workspace, cancel):
    make_app, calls = workspace
    app = make_app()
    async with client(app) as http, client(app, "other") as other:
        submitted = await http.post("/v1/tasks", json={"input": "approve"})
        assert submitted.status_code == 202
        key = submitted.json()["run_id"]
        path, approval = f"/v1/tasks/{key}", f"/v1/runs/{key}/approval"
        await task_state(http, path, "paused")
        assert (await other.get(path)).status_code == 404
        if cancel:
            assert (await http.post(f"{path}/cancel")).status_code == 202
            assert (await http.get(path)).json()["status"] == "cancelled"
            assert (await http.get(approval)).status_code == 409
            assert calls == []
        else:
            request_id = (await http.get(approval)).json()["request_id"]
            response = await http.post(
                f"{approval}/stream", json={"request_id": request_id, "approved": True}
            )
            assert "event: completed" in response.text
            assert (await http.get(path)).json()["result"]["output"] == "echo: recorded"
            assert calls == ["recorded"]


@pytest.mark.parametrize("stop", [False, True])
async def test_steer_or_stop_active_background_run(stop):
    from api.main import create_app

    started = asyncio.Event()
    release = asyncio.Event()

    class Model:
        async def generate(self, messages, tools, *, system):
            if messages[-1].content == "initial":
                started.set()
                await release.wait()
            return ModelResponse(text=messages[-1].content)

    principal = TenantPrincipal("local", "owner", {"chat": ()})
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=Model())), authenticate=lambda _: principal
    )
    async with app.router.lifespan_context(app), client(app) as http:
        task = (await http.post("/v1/tasks", json={"input": "initial"})).json()
        key = task["run_id"]
        await asyncio.wait_for(started.wait(), timeout=5)
        run = f"/v1/runs/{key}"
        if stop:
            assert (await http.post(f"{run}/stop")).status_code == 202
        else:
            assert (await http.post(f"{run}/steer", json={"input": "updated"})).status_code == 202
        release.set()
        status = "cancelled" if stop else "completed"
        result = (await task_state(http, f"/v1/tasks/{key}", status))["result"]
        assert result["code" if stop else "output"] == ("run_stopped" if stop else "updated")


async def test_task_dashboard_restores_paused_and_completed_tasks(workspace):
    make_app, calls = workspace
    app = make_app(persistent_tasks=True)
    async with app.router.lifespan_context(app), client(app) as http:
        job = (await http.post("/v1/tasks", json={"input": "approve"})).json()
        key = job["run_id"]
        path = f"/v1/tasks/{key}"
        paused = await task_state(http, path, "paused")
    app = make_app(persistent_tasks=True)
    async with app.router.lifespan_context(app), client(app) as http, client(app, "other") as other:
        assert (await other.get(path)).status_code == 404
        assert (await other.get("/v1/tasks")).json() == []
        assert (await http.get(path)).json() == paused
        approval = f"/v1/runs/{key}/approval"
        detail = (await http.get(approval)).json()
        response = await http.post(
            approval, json={"request_id": detail["request_id"], "approved": True}
        )
        assert response.status_code == 200
        completed = (await http.get(path)).json()
        assert completed["status"] == "completed"
        assert completed["revision"] > paused["revision"]
    app = make_app(persistent_tasks=True)
    async with app.router.lifespan_context(app), client(app) as http:
        assert (await http.get(path)).json() == completed
        assert calls == ["recorded"]


async def test_restart_marks_unsettled_task_interrupted(tmp_path):
    from api.schemas.tasks import TaskView
    from api.services.jobs import JobQueue
    from api.services.task_store import SQLiteTaskStore

    store = SQLiteTaskStore(tmp_path / "tasks.db")
    key = "1" * 32
    store.save(("tenant", "owner"), TaskView(run_id=key, status="running", revision=3, result=None))
    queue = JobQueue(1, store)

    async def checkpoint_status(job):
        return "running"

    await queue.restore(checkpoint_status)
    principal = TenantPrincipal("tenant", "owner")
    task = queue.get(principal, key).view()
    assert task.status == "failed" and task.revision == 4
    assert task.result.code == "task_interrupted"
    assert store.load()[0][1] == task


@pytest.mark.parametrize("stream", [False, True])
async def test_continue_step_branch_without_adding_user_message(workspace, stream):
    make_app, _ = workspace
    async with client(make_app()) as http:
        key = await create_session(http)
        result = (await http.post("/v1/chat", json={"input": "first", "session_id": key})).json()
        step = f"/v1/sessions/{key}/runs/{result['run_id']}/steps/0/branch"
        branch = (await http.post(step, json={"title": "Continue here"})).json()["id"]
        body = {"mode": "continue", "session_id": branch}
        assert (await http.post("/v1/chat", json={**body, "input": "extra"})).status_code == 422
        response = await http.post("/v1/chat/stream" if stream else "/v1/chat", json=body)
        assert response.status_code == 200
        assert "echo: first" in response.text
        history = (await http.get(f"/v1/sessions/{branch}")).json()["history"]
        assert [message["content"] for message in history] == ["first", "echo: first"]
        assert (await http.post("/v1/chat", json=body)).json()["code"] == "continuation_unavailable"


async def test_owner_can_cancel_task_while_reviewer_resumes(tmp_path):
    from api.main import create_app

    started, release = asyncio.Event(), asyncio.Event()

    @function_tool(needs_approval=True)
    def record() -> str:
        return "done"

    class Model:
        async def generate(self, messages, tools, *, system):
            if messages[-1].role != "tool":
                return ModelResponse(tool_calls=[ToolCall("record", {}, "call")])
            started.set()
            await release.wait()
            return ModelResponse(text="done")

    grants = {"chat": frozenset({"record"})}
    principals = {
        "owner": TenantPrincipal("team", "owner", grants),
        "reviewer": TenantPrincipal("team", "reviewer", grants, True),
    }
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=Model(), tools=[record])),
        authenticate=principals.get,
        checkpoint_store=SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="test"),
    )
    async with client(app) as http, client(app, "reviewer") as reviewer:
        task = (await http.post("/v1/tasks", json={"input": "start"})).json()
        run_id = task["run_id"]
        path = f"/v1/tasks/{run_id}"
        await task_state(http, path, "paused")
        resumed = asyncio.create_task(
            reviewer.post(
                f"/v1/runs/{run_id}/approval", json={"request_id": "call", "approved": True}
            )
        )
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            assert (await reviewer.post(f"{path}/cancel")).status_code == 404
            assert (await http.post(f"{path}/cancel")).status_code == 202
        finally:
            release.set()
            response = await resumed
        assert response.json()["code"] == "run_stopped"
        await task_state(http, path, "cancelled")
