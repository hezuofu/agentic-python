"""Application-layer capability endpoints: memory, skills, connectors, agents."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
yaml = pytest.importorskip("yaml")

from agentic import Agent, ModelResponse  # noqa: E402
from agentic.mcp import MCPRegistry, MCPTool  # noqa: E402
from agentic.skills import LocalSkillCatalog  # noqa: E402
from agentic.tenancy import TenantPrincipal  # noqa: E402
from api.main import create_app  # noqa: E402


class EchoModel:
    async def generate(self, messages, tools=(), *, system=None):
        return ModelResponse(text="ok")

    async def stream(self, messages, tools=(), *, system=None):
        yield ModelResponse(text="ok")


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _principal(*agents):
    return TenantPrincipal("local", "operator", {name: frozenset() for name in agents})


async def _app(tmp_path, *, agents=None, direct_tools=("lookup",)):
    principal = TenantPrincipal(
        "local", "operator", {"chat": ("load_skill", "lookup"), **dict.fromkeys(agents or (), ())}
    )
    skill = tmp_path / "draft"
    skill.mkdir()
    (skill / "SKILL.md").write_text(
        "---\nname: draft\ndescription: Draft a reply\n---\nUse a concise opening.\n",
        encoding="utf-8",
    )
    registry = MCPRegistry().register(
        MCPTool("lookup", "Look up a key", {"type": "object", "properties": {}}, lambda args: "ok")
    )
    agent_map = {"chat": Agent("chat", model=EchoModel())}
    for name in agents or {}:
        agent_map[name] = Agent(name, model=EchoModel(), instructions=f"You are {name}.")
    return create_app(
        authenticate={"test-token": principal, "limited-token": _principal("chat")}.get,
        capability_memory_db=str(tmp_path / "memory.db"),
        skill_catalog=LocalSkillCatalog(tmp_path, ["draft"], permissions=()),
        capability_agents=agent_map,
        capability_mcp=registry,
        direct_connector_tools=direct_tools,
    )


@pytest.fixture
def auth():
    return {"Authorization": "Bearer test-token"}


async def test_memory_add_list_search_delete(tmp_path, auth):
    app = await _app(tmp_path)
    async with client_for(app) as client:
        response = await client.post(
            "/v1/memory",
            json={
                "key": "preference",
                "value": "prefer concise answers",
                "metadata": {"kind": "note"},
            },
            headers=auth,
        )
        assert response.status_code == 201, response.text

        response = await client.get("/v1/memory", headers=auth)
        assert response.status_code == 200
        records = response.json()
        assert [item["key"] for item in records] == ["preference"]
        assert records[0]["metadata"] == {"kind": "note"}

        response = await client.post(
            "/v1/memory/search", json={"key": "q", "value": "concise"}, headers=auth
        )
        assert response.status_code == 200
        assert any(item["key"] == "preference" for item in response.json())

        response = await client.delete("/v1/memory/preference", headers=auth)
        assert response.status_code == 204
        response = await client.get("/v1/memory", headers=auth)
        assert response.json() == []

        response = await client.delete("/v1/memory/preference", headers=auth)
        assert response.status_code == 404


async def test_memory_list_on_fresh_database_is_empty(tmp_path, auth):
    app = await _app(tmp_path)
    async with client_for(app) as client:
        response = await client.get("/v1/memory", headers=auth)
        assert response.status_code == 200
        assert response.json() == []


async def test_memory_requires_auth_and_is_tenant_scoped(tmp_path, auth):
    app = await _app(tmp_path)
    async with client_for(app) as client:
        assert (await client.get("/v1/memory")).status_code == 401
        await client.post(
            "/v1/memory", json={"key": "secret", "value": "tenant data"}, headers=auth
        )

    other = TenantPrincipal("other", "operator", {"chat": frozenset()})
    app2 = create_app(
        authenticate={"other-token": other}.get,
        capability_memory_db=str(tmp_path / "memory.db"),
    )
    async with client_for(app2) as client:
        response = await client.get("/v1/memory", headers={"Authorization": "Bearer other-token"})
        assert response.json() == []


async def test_skills_and_connectors_list(tmp_path, auth):
    app = await _app(tmp_path)
    async with client_for(app) as client:
        limited = {"Authorization": "Bearer limited-token"}
        for route in ("skills", "connectors", "agents"):
            assert (await client.get(f"/v1/{route}")).status_code == 401
        for route in ("skills", "connectors"):
            assert (await client.get(f"/v1/{route}", headers=limited)).json() == []
        denied = await client.post(
            "/v1/connectors/lookup/call", json={"arguments": {}}, headers=limited
        )
        assert denied.status_code == 403
        skills = await client.get("/v1/skills", headers=auth)
        assert skills.status_code == 200
        assert skills.json() == [
            {
                "name": "draft",
                "description": "Draft a reply",
                "version": None,
                "author": None,
                "source": "builtin",
                "plugin_id": None,
                "enabled": True,
            }
        ]

        connectors = await client.get("/v1/connectors", headers=auth)
        assert connectors.status_code == 200
        assert connectors.json()[0]["name"] == "lookup"
        assert connectors.json()[0]["callable"] is True
        malformed = await client.post("/v1/connectors/lookup/call", json={}, headers=auth)
        assert malformed.status_code == 422

        called = await client.post(
            "/v1/connectors/lookup/call", json={"arguments": {}}, headers=auth
        )
        assert called.status_code == 200, called.text
        assert called.json() == "ok"


async def test_agents_list_and_orchestrate(tmp_path, auth):
    app = await _app(tmp_path, agents={"researcher": 1, "writer": 1})
    async with client_for(app) as client:
        agents = await client.get("/v1/agents", headers=auth)
        assert agents.status_code == 200
        names = {item["name"] for item in agents.json()}
        assert {"chat", "researcher", "writer"} <= names

        response = await client.post(
            "/v1/agents/orchestrate",
            json={
                "tasks": [
                    {"key": "find", "agent": "researcher", "task": "Find facts"},
                    {"key": "write", "agent": "writer", "task": "Write it", "depends_on": ["find"]},
                ],
                "max_concurrency": 2,
            },
            headers=auth,
        )
        assert response.status_code == 200, response.text
        outcomes = response.json()["outcomes"]
        assert set(outcomes) == {"find", "write"}
        assert outcomes["find"]["status"] == "succeeded"


async def test_orchestrate_rejects_unknown_agent(tmp_path, auth):
    app = await _app(tmp_path)
    async with client_for(app) as client:
        response = await client.post(
            "/v1/agents/orchestrate",
            json={"tasks": [{"key": "x", "agent": "ghost", "task": "do it"}]},
            headers=auth,
        )
        assert response.status_code == 404


async def test_orchestrate_stream_emits_lifecycle_events(tmp_path, auth):
    """The streaming endpoint yields live task events then a terminal result."""
    app = await _app(tmp_path, agents=["researcher"])
    async with client_for(app) as client:
        async with client.stream(
            "POST",
            "/v1/agents/orchestrate/stream",
            json={
                "tasks": [
                    {"key": "find", "agent": "researcher", "task": "Find facts"},
                    {
                        "key": "write",
                        "agent": "researcher",
                        "task": "Write it",
                        "depends_on": ["find"],
                    },
                ],
                "max_concurrency": 2,
            },
            headers=auth,
        ) as response:
            assert response.status_code == 200, response.text
            assert response.headers["content-type"].startswith("text/event-stream")
            events = []
            name = None
            async for line in response.aiter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: "):
                    events.append((name, line[6:]))

    names = [name for name, _ in events]
    assert "task_pending" in names
    assert "task_started" in names
    assert "task_succeeded" in names
    assert "result" in names
    assert names[-1] == "complete"
    result = next(data for name, data in events if name == "result")
    import json as _json

    outcomes = _json.loads(result)["outcomes"]
    assert set(outcomes) == {"find", "write"}
    assert outcomes["write"]["status"] == "succeeded"


class NamedModel:
    def __init__(self, name: str) -> None:
        self.model = name

    async def generate(self, messages, tools=(), *, system=None):
        return ModelResponse(text=f"model:{self.model}")

    async def stream(self, messages, tools=(), *, system=None):
        yield ModelResponse(text=f"model:{self.model}")


async def test_models_catalog_and_request_override(tmp_path, auth):
    from agentic import AgentRuntime

    principal = _principal("chat")
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=NamedModel("alpha"))),
        authenticate={"test-token": principal}.get,
        available_models=["alpha", "beta"],
    )
    async with client_for(app) as client:
        unauthorized = await client.get("/v1/models")
        assert unauthorized.status_code == 401

        response = await client.get("/v1/models", headers=auth)
        assert response.status_code == 200
        assert response.json() == [
            {"name": "alpha", "default": True},
            {"name": "beta", "default": False},
        ]

        default = await client.post("/v1/chat", json={"input": "hello"}, headers=auth)
        assert default.status_code == 200, default.text
        assert default.json()["output"] == "model:alpha"

        chosen = await client.post(
            "/v1/chat", json={"input": "hello", "model": "beta"}, headers=auth
        )
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["output"] == "model:beta"

        streamed = await client.post(
            "/v1/chat/stream", json={"input": "hello", "model": "beta"}, headers=auth
        )
        assert streamed.status_code == 200, streamed.text
        assert "model:beta" in streamed.text

        rejected = await client.post(
            "/v1/chat", json={"input": "hello", "model": "gamma"}, headers=auth
        )
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "model_unavailable"
