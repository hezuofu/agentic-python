"""Extension endpoints: skill detail/toggle, MCP connector servers and local plugins."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")
yaml = pytest.importorskip("yaml")

from agentic import Agent, ModelResponse  # noqa: E402
from agentic.mcp import MCPRegistry, MCPTool  # noqa: E402
from agentic.skills import LocalSkillCatalog  # noqa: E402
from agentic.tenancy import TenantPrincipal  # noqa: E402
from api.main import create_app  # noqa: E402
from api.services.capabilities import SkillRuntimeSource  # noqa: E402
from api.services.config import ConfigStore  # noqa: E402
from api.services.connectors import MCPServerService  # noqa: E402
from api.services.plugins import PluginCatalog  # noqa: E402


class EchoModel:
    async def generate(self, messages, tools=(), *, system=None):
        return ModelResponse(text="ok")

    async def stream(self, messages, tools=(), *, system=None):
        yield ModelResponse(text="ok")


class FakeMCPClient:
    def __init__(self, url: str, headers, allowed) -> None:
        self.url = url
        self.headers = headers
        self.allowed = allowed

    async def list_tools(self):
        return [
            MCPTool(
                "search",
                "Search docs",
                {"type": "object", "properties": {"q": {"type": "string"}}},
                annotations={"readOnlyHint": True},
            )
        ]

    async def call_tool(self, name: str, arguments):
        if name == "boom":
            raise RuntimeError("remote failed")
        return {"tool": name, "arguments": arguments, "authenticated": bool(self.headers)}


SEEN_PROBES: list[tuple[str, object]] = []


@asynccontextmanager
async def fake_probe(url, headers, timeout, allowed):
    SEEN_PROBES.append((url, headers))
    if "fail" in url:
        raise ConnectionError("unreachable")
    yield FakeMCPClient(url, headers, allowed)


def write_skill(root, name: str, description: str, body: str = "Body", **extra) -> None:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    lines = ["---", f"name: {name}", f"description: {description}"]
    lines.extend(f"{key}: {value}" for key, value in extra.items())
    lines.append("---")
    (directory / "SKILL.md").write_text("\n".join(lines) + "\n" + body + "\n", encoding="utf-8")


def write_plugin(
    root,
    plugin_id: str,
    *,
    name: str = "演示套件",
    description: str = "捆绑技能与连接",
    version: str = "1.0.0",
    skill: str = "report-writer",
    server_url: str | None = "https://mcp.example.com/mcp",
    meta: bool = True,
) -> None:
    directory = root / plugin_id
    if meta:
        (directory / "skills").mkdir(parents=True, exist_ok=True)
        (directory / "plugin.json").write_text(
            f'{{"name": "{name}", "description": "{description}", "version": "{version}"}}',
            encoding="utf-8",
        )
        write_skill(
            directory / "skills",
            skill,
            "按固定结构整理周报",
            "# 周报整理\n",
            version="1.0.0",
            author=plugin_id,
        )
        if server_url is not None:
            (directory / "mcp.json").write_text(
                json.dumps(
                    {"mcpServers": {"demo-mcp": {"url": server_url, "allowed_tools": ["search"]}}}
                ),
                encoding="utf-8",
            )
    else:
        directory.mkdir(parents=True, exist_ok=True)


def build(tmp_path, *, with_plugin: bool = True):
    principal = TenantPrincipal(
        "local",
        "operator",
        {
            "chat": ("load_skill", "lookup", "search", "boom"),
            "researcher": (),
        },
        True,
    )
    limited = TenantPrincipal("local", "operator", {"chat": ()}, True)
    member = TenantPrincipal("local", "member", {"chat": ("load_skill", "search")}, True)
    outsider = TenantPrincipal("other", "operator", {"chat": ("load_skill", "search")}, True)
    config = ConfigStore(tmp_path / "config.db")
    builtin_root = tmp_path / "skills"
    write_skill(
        builtin_root,
        "draft",
        "Draft a reply",
        "Use a concise opening.",
        version="0.1.0",
        author="core",
    )
    catalog = LocalSkillCatalog(builtin_root, ["draft"], permissions=())
    registry = MCPRegistry().register(
        MCPTool("lookup", "Look up a key", {"type": "object", "properties": {}}, lambda args: "ok")
    )
    plugins_root = tmp_path / "plugins"
    if with_plugin:
        write_plugin(plugins_root, "demo-kit")
    plugins = PluginCatalog(plugins_root, config_store=config, reserved_skills=("draft",))
    servers = MCPServerService(
        config,
        builtin_registry=registry,
        direct_tools=frozenset({"lookup"}),
        plugins=plugins,
        probe=fake_probe,
    )
    app = create_app(
        authenticate={
            "token": principal,
            "limited": limited,
            "member": member,
            "outsider": outsider,
        }.get,
        skill_catalog=catalog,
        plugin_catalog=plugins,
        capability_agents={"chat": Agent("chat", model=EchoModel())},
        capability_mcp=registry,
        mcp_servers=servers,
        direct_connector_tools=("lookup",),
        config_store=config,
        workspace_operator=("local", "operator"),
    )
    return app, config, plugins, catalog


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


AUTH = {"Authorization": "Bearer token"}
LIMITED = {"Authorization": "Bearer limited"}


@pytest.mark.parametrize("token", ["member", "outsider"])
async def test_extension_management_requires_workspace_operator(tmp_path, token):
    app, _, _, _ = build(tmp_path)
    async with client_for(app) as client:
        headers = {"Authorization": f"Bearer {token}"}
        before = len(SEEN_PROBES)
        assert (await client.get("/v1/skills/draft", headers=headers)).status_code == 200
        for method, path, body in (
            ("PATCH", "/v1/skills/draft", {"enabled": False}),
            ("POST", "/v1/plugins/rescan", None),
            ("PATCH", "/v1/plugins/demo-kit", {"enabled": False}),
            ("GET", "/v1/connectors/servers", None),
            ("POST", "/v1/connectors/servers", {"name": "Test", "url": "https://example.com"}),
            ("PUT", "/v1/connectors/servers/builtin", {"enabled": False}),
            ("DELETE", "/v1/connectors/servers/builtin", None),
            ("POST", "/v1/connectors/servers/plugin:demo-kit:demo-mcp/test", None),
            ("POST", "/v1/connectors/servers/plugin:demo-kit:demo-mcp/tools/search/call", {}),
        ):
            response = await client.request(method, path, json=body, headers=headers)
            assert response.status_code == 403, (method, path, response.text)
        assert len(SEEN_PROBES) == before


async def test_rescan_exposes_first_plugin_skill_to_next_chat(tmp_path, monkeypatch):
    from api.server import create_server
    from api.services.models import ModelStore

    monkeypatch.setenv("AGENTIC_API_HOME", str(tmp_path))
    monkeypatch.setenv("AGENTIC_PLUGINS_DIR", str(tmp_path / "plugins"))
    monkeypatch.setenv("AGENTIC_API_TOKEN", "workspace-token-for-plugin-regression")
    monkeypatch.delenv("AGENTIC_SKILLS_DIR", raising=False)
    monkeypatch.delenv("AGENTIC_SKILLS", raising=False)
    monkeypatch.delenv("AGENTIC_AGENTS", raising=False)
    observed = []

    class InspectModel(EchoModel):
        async def generate(self, messages, tools=(), *, system=None):
            observed.append([tool["parameters"]["properties"]["name"]["enum"] for tool in tools])
            return ModelResponse(text="ok")

    monkeypatch.setattr(ModelStore, "build_model", lambda self, name=None: InspectModel())
    headers = {"Authorization": "Bearer workspace-token-for-plugin-regression"}
    async with client_for(create_server()) as client:
        assert (await client.post("/v1/chat", json={"input": "before"}, headers=headers)).is_success
        write_plugin(tmp_path / "plugins", "first", server_url=None)
        scan = await client.post("/v1/plugins/rescan", headers=headers)
        assert scan.is_success
        assert (await client.post("/v1/chat", json={"input": "after"}, headers=headers)).is_success
        assert (
            await client.patch("/v1/plugins/first", json={"enabled": False}, headers=headers)
        ).is_success
        assert (await client.post("/v1/chat", json={"input": "off"}, headers=headers)).is_success
    assert observed == [[], [["report-writer"]], []]


async def test_connector_repository_serializes_independent_instances(tmp_path):
    path = tmp_path / "config.db"
    services = [MCPServerService(ConfigStore(path)) for _ in range(12)]
    created = await asyncio.gather(
        *(
            asyncio.to_thread(
                service.create, {"name": f"Endpoint {i}", "url": "https://example.com"}
            )
            for i, service in enumerate(services)
        )
    )
    await asyncio.gather(
        *(
            asyncio.to_thread(
                service.update, entry["id"], {"description": "updated"}, fields={"description"}
            )
            if i % 2 == 0
            else asyncio.to_thread(service.delete, entry["id"])
            for i, (service, entry) in enumerate(zip(services, created, strict=True))
        )
    )
    actual = services[0].list_servers(None)
    assert {row["id"] for row in actual} == {entry["id"] for entry in created[::2]}
    assert all(row["description"] == "updated" for row in actual)


async def test_skill_list_detail_and_toggle(tmp_path):
    app, config, plugins, catalog = build(tmp_path)
    async with client_for(app) as client:
        listed = (await client.get("/v1/skills", headers=AUTH)).json()
        by_name = {item["name"]: item for item in listed}
        assert by_name["draft"]["version"] == "0.1.0"
        assert by_name["draft"]["author"] == "core"
        assert by_name["draft"]["source"] == "builtin"
        assert by_name["draft"]["enabled"] is True
        assert by_name["report-writer"]["source"] == "plugin"
        assert by_name["report-writer"]["plugin_id"] == "demo-kit"
        assert by_name["report-writer"]["enabled"] is True

        assert (await client.get("/v1/skills", headers=LIMITED)).json() == []
        assert (await client.get("/v1/skills/draft", headers=LIMITED)).status_code == 403

        detail = await client.get("/v1/skills/draft", headers=AUTH)
        assert detail.status_code == 200
        assert "Use a concise opening." in detail.json()["content"]
        assert detail.json()["version"] == "0.1.0"

        plugin_detail = await client.get("/v1/skills/report-writer", headers=AUTH)
        assert plugin_detail.status_code == 200
        assert plugin_detail.json()["source"] == "plugin"
        assert "周报整理" in plugin_detail.json()["content"]

        assert (await client.get("/v1/skills/missing", headers=AUTH)).status_code == 404

        toggled = await client.patch("/v1/skills/draft", json={"enabled": False}, headers=AUTH)
        assert toggled.status_code == 200
        assert toggled.json()["enabled"] is False
        assert config.get("capabilities")["skills.disabled"] == ["draft"]
        listed = (await client.get("/v1/skills", headers=AUTH)).json()
        assert {item["name"]: item["enabled"] for item in listed}["draft"] is False

        active = SkillRuntimeSource(catalog, plugins, config).active()
        assert active is not None
        assert [item.name for item in active.metadata] == ["report-writer"]

        await client.patch("/v1/skills/draft", json={"enabled": True}, headers=AUTH)
        active = SkillRuntimeSource(catalog, plugins, config).active()
        assert active is not None
        assert {item.name for item in active.metadata} == {"draft", "report-writer"}

        assert (
            await client.patch("/v1/skills/missing", json={"enabled": False}, headers=AUTH)
        ).status_code == 404
        assert (
            await client.patch("/v1/skills/draft", json={"enabled": False}, headers=LIMITED)
        ).status_code == 403


async def test_plugin_lifecycle_and_skill_visibility(tmp_path):
    app, config, plugins, _ = build(tmp_path)
    async with client_for(app) as client:
        listed = await client.get("/v1/plugins", headers=AUTH)
        assert listed.status_code == 200
        assert listed.json() == [
            {
                "id": "demo-kit",
                "name": "演示套件",
                "description": "捆绑技能与连接",
                "version": "1.0.0",
                "enabled": True,
                "error": None,
                "skills": ["report-writer"],
                "connectors": ["demo-mcp"],
            }
        ]

        disabled = await client.patch("/v1/plugins/demo-kit", json={"enabled": False}, headers=AUTH)
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert config.get("capabilities")["plugins.disabled"] == ["demo-kit"]

        skills = (await client.get("/v1/skills", headers=AUTH)).json()
        assert {item["name"]: item["enabled"] for item in skills}["report-writer"] is False
        servers = (await client.get("/v1/connectors/servers", headers=AUTH)).json()
        plugin_server = next(item for item in servers if item["id"] == "plugin:demo-kit:demo-mcp")
        assert plugin_server["status"] == "disabled"
        assert plugin_server["enabled"] is False
        assert (
            await client.post("/v1/connectors/servers/plugin:demo-kit:demo-mcp/test", headers=AUTH)
        ).status_code == 409

        active = SkillRuntimeSource(None, plugins, config).active()
        assert active is None

        await client.patch("/v1/plugins/demo-kit", json={"enabled": True}, headers=AUTH)
        active = SkillRuntimeSource(None, plugins, config).active()
        assert active is not None
        assert [item.name for item in active.metadata] == ["report-writer"]

        write_plugin(
            tmp_path / "plugins", "extra-kit", name="追加套件", skill="extra-skill", server_url=None
        )
        rescan = await client.post("/v1/plugins/rescan", headers=AUTH)
        assert rescan.status_code == 200
        assert {item["id"] for item in rescan.json()} == {"demo-kit", "extra-kit"}

        write_plugin(tmp_path / "plugins", "broken", meta=False)
        rescan = await client.post("/v1/plugins/rescan", headers=AUTH)
        broken = next(item for item in rescan.json() if item["id"] == "broken")
        assert broken["error"] == "missing plugin.json"
        assert broken["enabled"] is False
        assert (
            await client.patch("/v1/plugins/broken", json={"enabled": True}, headers=AUTH)
        ).status_code == 409
        assert (
            await client.patch("/v1/plugins/missing", json={"enabled": True}, headers=AUTH)
        ).status_code == 404


async def test_mcp_server_crud_probe_and_call(tmp_path):
    SEEN_PROBES.clear()
    app, config, _, _ = build(tmp_path, with_plugin=False)
    async with client_for(app) as client:
        initial = (await client.get("/v1/connectors/servers", headers=AUTH)).json()
        assert [item["id"] for item in initial] == ["builtin"]
        builtin = initial[0]
        assert builtin["read_only"] is True
        assert builtin["tools"][0]["name"] == "lookup"
        assert builtin["tools"][0]["callable"] is True

        builtin_call = await client.post(
            "/v1/connectors/servers/builtin/tools/lookup/call",
            json={"arguments": {}},
            headers=AUTH,
        )
        assert builtin_call.status_code == 200
        assert builtin_call.json() == "ok"
        assert (
            await client.post(
                "/v1/connectors/servers/builtin/tools/lookup/call",
                json={"arguments": {}},
                headers=LIMITED,
            )
        ).status_code == 403

        created = await client.post(
            "/v1/connectors/servers",
            json={
                "name": "Docs",
                "description": "团队文档检索",
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer secret-token"},
                "allowed_tools": ["search"],
                "timeout_ms": 5000,
            },
            headers=AUTH,
        )
        assert created.status_code == 201, created.text
        server = created.json()
        server_id = server["id"]
        assert server["status"] == "idle"
        assert server["read_only"] is False
        assert server["source"] == "custom"
        assert server["has_auth"] is True
        assert server["header_names"] == ["Authorization"]
        assert server["allowed_tools"] == ["search"]
        assert server["timeout_ms"] == 5000

        stored = config.get("mcp")["servers"][0]
        assert "secret-token" not in str(stored)
        assert stored["headers_enc"]

        duplicate = await client.post(
            "/v1/connectors/servers",
            json={"name": "docs", "url": "https://mcp.example.com/mcp"},
            headers=AUTH,
        )
        assert duplicate.status_code == 409
        invalid = await client.post(
            "/v1/connectors/servers",
            json={"name": "Bad", "url": "ftp://mcp.example.com/mcp"},
            headers=AUTH,
        )
        assert invalid.status_code == 422
        bad_timeout = await client.post(
            "/v1/connectors/servers",
            json={"name": "Slow", "url": "https://mcp.example.com/mcp", "timeout_ms": 10},
            headers=AUTH,
        )
        assert bad_timeout.status_code == 422

        tested = await client.post(f"/v1/connectors/servers/{server_id}/test", headers=AUTH)
        assert tested.status_code == 200, tested.text
        body = tested.json()
        assert body["status"] == "connected"
        assert body["tools"] == [
            {
                "name": "search",
                "description": "Search docs",
                "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}},
                "annotations": {"readOnlyHint": True},
                "callable": True,
            }
        ]
        assert SEEN_PROBES[-1] == (
            "https://mcp.example.com/mcp",
            {"Authorization": "Bearer secret-token"},
        )

        called = await client.post(
            f"/v1/connectors/servers/{server_id}/tools/search/call",
            json={"arguments": {"q": "release"}},
            headers=AUTH,
        )
        assert called.status_code == 200
        assert called.json() == {
            "tool": "search",
            "arguments": {"q": "release"},
            "authenticated": True,
        }
        forbidden_tool = await client.post(
            f"/v1/connectors/servers/{server_id}/tools/other/call",
            json={"arguments": {}},
            headers=AUTH,
        )
        assert forbidden_tool.status_code == 403

        paused = await client.put(
            f"/v1/connectors/servers/{server_id}",
            json={"enabled": False},
            headers=AUTH,
        )
        assert paused.status_code == 200
        assert paused.json()["status"] == "disabled"
        assert paused.json()["has_auth"] is True
        assert (
            await client.post(f"/v1/connectors/servers/{server_id}/test", headers=AUTH)
        ).status_code == 409
        assert (
            await client.post(
                f"/v1/connectors/servers/{server_id}/tools/search/call",
                json={"arguments": {}},
                headers=AUTH,
            )
        ).status_code == 409

        replacement = {"enabled": True, "url": "https://fail.example.com/mcp"}
        rejected = await client.put(
            f"/v1/connectors/servers/{server_id}", json=replacement, headers=AUTH
        )
        assert rejected.status_code == 422
        assert rejected.json()["code"] == "connector_headers_required_for_new_endpoint"
        broken = await client.put(
            f"/v1/connectors/servers/{server_id}",
            json={**replacement, "headers": {}},
            headers=AUTH,
        )
        assert broken.status_code == 200
        assert broken.json()["status"] == "idle"
        failed = await client.post(f"/v1/connectors/servers/{server_id}/test", headers=AUTH)
        assert failed.status_code == 200
        assert failed.json()["status"] == "error"
        assert failed.json()["error"] == "unreachable"
        assert SEEN_PROBES[-1] == (replacement["url"], None)

        assert (
            await client.put(
                "/v1/connectors/servers/builtin", json={"enabled": False}, headers=AUTH
            )
        ).status_code == 403
        assert (
            await client.delete("/v1/connectors/servers/builtin", headers=AUTH)
        ).status_code == 403
        assert (
            await client.delete(f"/v1/connectors/servers/{server_id}", headers=AUTH)
        ).status_code == 204
        assert (
            await client.delete(f"/v1/connectors/servers/{server_id}", headers=AUTH)
        ).status_code == 404


async def test_plugin_connector_is_read_only(tmp_path):
    app, _, _, _ = build(tmp_path)
    async with client_for(app) as client:
        servers = (await client.get("/v1/connectors/servers", headers=AUTH)).json()
        plugin_server = next(item for item in servers if item["id"] == "plugin:demo-kit:demo-mcp")
        assert plugin_server["read_only"] is True
        assert plugin_server["source"] == "plugin"
        assert plugin_server["plugin_id"] == "demo-kit"
        assert plugin_server["status"] == "idle"
        assert plugin_server["allowed_tools"] == ["search"]

        tested = await client.post(
            "/v1/connectors/servers/plugin:demo-kit:demo-mcp/test", headers=AUTH
        )
        assert tested.status_code == 200
        assert tested.json()["status"] == "connected"
        assert tested.json()["tools"][0]["name"] == "search"

        assert (
            await client.delete("/v1/connectors/servers/plugin:demo-kit:demo-mcp", headers=AUTH)
        ).status_code == 403
        assert (
            await client.put(
                "/v1/connectors/servers/plugin:demo-kit:demo-mcp",
                json={"name": "renamed"},
                headers=AUTH,
            )
        ).status_code == 403
