import io
import json
import sqlite3

import pytest

from agentic.tenancy import TenantPrincipal

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")


@pytest.fixture
def stores(tmp_path, monkeypatch):
    from api.services.config import ConfigStore
    from api.services.models import ModelStore

    monkeypatch.setenv("AGENT_MODEL_BASE_URL", "https://provider.example/v1")
    monkeypatch.setenv("AGENT_MODEL_API_KEY", "secret-key")
    monkeypatch.setenv("AGENT_MODEL_MODEL", "primary-model")
    monkeypatch.setenv("AGENT_MODEL_ALTERNATIVES", "alt-model")
    monkeypatch.setenv("AGENT_MODEL_TEMPERATURE", "0.3")
    monkeypatch.setenv("AGENT_MODEL_PROVIDER_NAME", "primary-provider")
    models = ModelStore(tmp_path / "models.db")
    models.seed_from_env()
    return ConfigStore(tmp_path / "config.db"), models


async def test_config_categories_are_isolated_and_json_safe(stores):
    config, _ = stores
    assert config.put("appearance", {"theme": "dark", "ui_scale": 110}) == {
        "theme": "dark",
        "ui_scale": 110,
    }
    assert config.put("general", {"approval_mode": "auto"}) == {"approval_mode": "auto"}
    assert config.get("appearance") == {"theme": "dark", "ui_scale": 110}
    assert config.delete("appearance", "theme") is True
    assert config.get("appearance") == {"ui_scale": 110}
    assert config.delete("appearance", "theme") is False


async def test_model_store_seeds_from_env_and_builds_adapter(stores):
    _, models = stores
    assert [item.name for item in models.list()] == ["primary-model", "alt-model"]
    assert models.default == "primary-model"
    assert models.allows("alt-model")
    assert not models.allows("unknown")

    adapter = models.build_model()
    assert adapter.model == "primary-model"
    assert adapter.base_url == "https://provider.example/v1"
    assert adapter.api_key == "secret-key"
    assert adapter.temperature == 0.3
    assert adapter.provider_name == "primary-provider"

    details = models.details()
    assert all(item["has_key"] for item in details)
    assert all("api_key" not in item and "api_key_enc" not in item for item in details)
    assert "secret-key" not in (stores[1].path).read_bytes().decode("latin-1")


async def test_config_and_model_routes(stores):
    from api.main import create_app

    config, models = stores
    principal = TenantPrincipal("local", "operator", {"chat": ()}, True)
    member = TenantPrincipal("local", "member", {"chat": ()}, True)
    foreign = TenantPrincipal("foreign", "operator", {"chat": ()}, True)
    app = create_app(
        authenticate={"token": principal, "member": member, "foreign": foreign}.get,
        config_store=config,
        model_store=models,
        workspace_operator=(principal.tenant_id, principal.subject),
    )
    headers = {"Authorization": "Bearer token"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://local", headers=headers
    ) as http:
        assert (await http.put("/v1/config/appearance", json={"theme": "light"})).json() == {
            "theme": "light"
        }
        assert (await http.get("/v1/config/appearance")).json() == {"theme": "light"}
        assert (await http.get("/v1/config/unknown")).status_code == 422
        for token in ("member", "foreign"):
            denied = {"Authorization": f"Bearer {token}"}
            for method, path in (
                ("GET", "/v1/config/appearance"),
                ("PUT", "/v1/config/appearance"),
                ("DELETE", "/v1/config/appearance/theme"),
                ("GET", "/v1/models/details"),
                ("POST", "/v1/models"),
                ("PATCH", "/v1/models/test"),
                ("DELETE", "/v1/models/test"),
            ):
                assert (
                    await http.request(method, path, headers=denied, json={})
                ).status_code == 403
            assert (await http.get("/v1/models", headers=denied)).status_code == 200
        assert (await http.delete("/v1/config/appearance/theme")).status_code == 204
        assert (await http.get("/v1/models")).json() == [
            {"name": "primary-model", "default": True},
            {"name": "alt-model", "default": False},
        ]
        created = await http.post(
            "/v1/models",
            json={
                "name": "custom",
                "base_url": "https://custom.example/v1",
                "api_key": "another-key",
                "params": {"max_tokens": 2048, "timeout": 30},
            },
        )
        assert created.status_code == 201
        detail = next(
            item
            for item in (await http.get("/v1/models/details")).json()
            if item["name"] == "custom"
        )
        assert detail["params"] == {"max_tokens": 2048, "timeout": 30}
        assert detail["has_key"] is True
        assert models.build_model("custom").max_tokens == 2048
        replacement = {"name": "custom", "base_url": "https://other.example/v1"}
        path = f"/v1/models/{detail['id']}"
        for missing in ({}, {"api_key": "   "}):
            refused = await http.patch(path, json={**replacement, **missing})
            assert refused.status_code == 422
            assert refused.json()["detail"]["code"] == "model_key_required_for_new_endpoint"
        assert models.build_model("custom").base_url == "https://custom.example/v1"
        assert (await http.patch(path, json={**replacement, "api_key": "replacement"})).is_success
        assert models.build_model("custom").api_key == "replacement"
        assert (await http.delete(f"/v1/models/{detail['id']}")).status_code == 204


async def test_chat_uses_selected_model_transport_and_rejects_disabled_model(stores, monkeypatch):
    from api.main import create_app

    _, models = stores
    custom = {
        "name": "custom",
        "base_url": "https://custom.example/v1",
        "api_key": "custom-key",
        "params": {"temperature": 0.7},
    }
    entry = models.upsert(custom)
    calls = []

    def send(request, *, timeout):
        calls.append(
            (request.full_url, request.get_header("Authorization"), json.loads(request.data))
        )
        return io.BytesIO(b'{"choices":[{"message":{"role":"assistant","content":"ok"}}]}')

    monkeypatch.setattr("urllib.request.urlopen", send)
    principal = TenantPrincipal("local", "operator", {"chat": ()})
    app = create_app(
        authenticate={"token": principal}.get,
        model_store=models,
        workspace_operator=(principal.tenant_id, principal.subject),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local",
        headers={"Authorization": "Bearer token"},
    ) as http:
        for request in ({"input": "default"}, {"input": "selected", "model": "custom"}):
            reply = await http.post("/v1/chat", json=request)
            assert reply.is_success, reply.text
        models.upsert({**custom, "enabled": False}, model_id=entry["id"])
        refused = await http.post("/v1/chat", json={"input": "disabled", "model": "custom"})
        assert refused.status_code == 422
    assert [(url, key, body["model"], body["temperature"]) for url, key, body in calls] == [
        ("https://provider.example/v1/chat/completions", "Bearer secret-key", "primary-model", 0.3),
        ("https://custom.example/v1/chat/completions", "Bearer custom-key", "custom", 0.7),
    ]


async def test_invalid_file_backend_does_not_get_saved_or_block_startup(tmp_path, monkeypatch):
    from api.server import create_server
    from api.services.config import ConfigStore

    token = "test-token-with-at-least-thirty-two-characters"
    monkeypatch.setenv("AGENTIC_API_TOKEN", token)
    monkeypatch.setenv("AGENTIC_API_HOME", str(tmp_path))
    config = ConfigStore(tmp_path / "config.db")
    config.put("files", {"default_backend": "local"})
    with sqlite3.connect(config.path) as db:
        db.execute("UPDATE config SET value='[]' WHERE category='files'")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_server()),
        base_url="http://local",
        headers={"Authorization": f"Bearer {token}"},
    ) as http:
        assert (await http.get("/health")).is_success
        assert (await http.put("/v1/config/files", json={"default_backend": "server"})).is_success
        for invalid in ([], {}, None, "unknown"):
            response = await http.put("/v1/config/files", json={"default_backend": invalid})
            assert response.status_code == 422
            assert response.json()["detail"]["code"] == "invalid_storage_backend"
        assert config.get("files") == {"default_backend": "server"}
