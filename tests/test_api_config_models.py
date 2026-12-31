import io
import json
import sqlite3
from contextlib import closing

import pytest

from agentic.tenancy import TenantPrincipal

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")


def test_model_store_selects_adapter_per_provider(tmp_path):
    from agentic import AnthropicMessagesModel, ChatCompletionsModel, ResponsesModel
    from api.services.models import ModelStore, ModelStoreError

    store = ModelStore(tmp_path / "models.db")
    chat = store.upsert(
        {
            "name": "chat-model",
            "base_url": "http://chat.example/v1",
            "api_key": "k",
            "is_default": True,
        }
    )
    assert chat["provider"] == "chat_completions"
    assert isinstance(store.build_model(), ChatCompletionsModel)

    anthropic = store.upsert(
        {
            "name": "claude-model",
            "base_url": "http://claude.example/v1",
            "api_key": "k",
            "provider": "anthropic",
            "params": {"max_tokens": 64},
        }
    )
    assert anthropic["capabilities"]["vision"] is False
    built = store.build_model("claude-model")
    assert isinstance(built, AnthropicMessagesModel) and built.max_tokens == 64

    store.upsert(
        {
            "name": "gpt-model",
            "base_url": "http://gpt.example/v1",
            "api_key": "k",
            "provider": "responses",
            "params": {"max_output_tokens": 32},
        }
    )
    assert isinstance(store.build_model("gpt-model"), ResponsesModel)

    with pytest.raises(ModelStoreError) as caught:
        store.upsert({"name": "bad", "base_url": "http://h/v1", "api_key": "k", "provider": "grpc"})
    assert caught.value.code == "invalid_provider"

    with pytest.raises(ModelStoreError) as caught:
        store.upsert(
            {
                "name": "bad-params",
                "base_url": "http://h/v1",
                "api_key": "k",
                "provider": "anthropic",
                "params": {"max_output_tokens": 4},
            }
        )
    assert caught.value.code == "invalid_params"

    updated = store.upsert(
        {"name": "claude-model", "base_url": "http://claude.example/v1"}, model_id=anthropic["id"]
    )
    assert updated["provider"] == "anthropic"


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
    assert [item.name for item in models.list_models()] == ["primary-model", "alt-model"]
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


@pytest.mark.parametrize("with_provider", [False, True])
def test_model_store_migrates_existing_routes(tmp_path, with_provider):
    from api.services.models import ModelStore
    from api.services.secrets import encrypt_secret

    store = ModelStore(tmp_path / "legacy.db")
    with closing(sqlite3.connect(store.path)) as db, db:
        db.execute("""CREATE TABLE models (
            id TEXT PRIMARY KEY, name TEXT UNIQUE, base_url TEXT NOT NULL,
            api_key_enc BLOB, params TEXT NOT NULL DEFAULT '{}',
            is_default INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1
        )""")
        if with_provider:
            db.execute("ALTER TABLE models ADD COLUMN provider TEXT DEFAULT 'responses'")
        db.execute(
            "INSERT INTO models (id, name, base_url, api_key_enc, is_default)"
            " VALUES (?, ?, ?, ?, 1)",
            ("row", "legacy-model", "https://provider.example/v1", encrypt_secret("test-key")),
        )

    detail = store.details()[0]
    assert detail["provider"] == ("responses" if with_provider else "chat_completions")
    assert detail["model"] == store.default == "legacy-model"
    assert store.build_model("legacy-model").model == "legacy-model"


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
        assert detail["model"] == "custom"
        assert detail["has_key"] is True
        assert models.build_model("custom").max_tokens == 2048
        replacement = {"name": "custom", "base_url": "https://other.example/v1"}
        path = f"/v1/models/{detail['id']}"
        same_endpoint = {"name": "custom", "base_url": detail["base_url"]}
        for params in (
            {"max_tokens": "bad"},
            {"max_tokens": None},
            {"max_tokens": True},
            {"timeout": 0},
            {"extra_headers": {"X-Test": 1}},
            {"extra_body": []},
            [],
        ):
            invalid = {**same_endpoint, "provider": "anthropic", "params": params}
            for method, url, body in (
                ("PATCH", path, invalid),
                ("POST", "/v1/models", {**invalid, "name": "invalid", "api_key": "test-key"}),
            ):
                refused = await http.request(method, url, json=body)
                assert refused.status_code == 422
                assert refused.json()["detail"]["code"] == "invalid_params"
        assert models.build_model("custom").max_tokens == 2048
        assert not models.allows("invalid")
        changed = await http.patch(path, json={**same_endpoint, "model": "vendor-model-v2"})
        assert changed.status_code == 200
        assert changed.json()["model"] == "vendor-model-v2"
        assert models.allows("custom") and not models.allows("vendor-model-v2")
        assert models.build_model("custom").model == "vendor-model-v2"
        for missing in ({}, {"api_key": "   "}):
            refused = await http.patch(path, json={**replacement, **missing})
            assert refused.status_code == 422
            assert refused.json()["detail"]["code"] == "model_key_required_for_new_endpoint"
        assert models.build_model("custom").base_url == "https://custom.example/v1"
        assert (await http.patch(path, json={**replacement, "api_key": "replacement"})).is_success
        assert models.build_model("custom").api_key == "replacement"
        assert models.build_model("custom").model == "vendor-model-v2"
        assert (await http.delete(f"/v1/models/{detail['id']}")).status_code == 204


async def test_chat_uses_selected_model_transport_and_rejects_disabled_model(stores, monkeypatch):
    from api.main import create_app

    _, models = stores
    custom = {
        "name": "custom",
        "model": "custom-upstream",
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
        (
            "https://custom.example/v1/chat/completions",
            "Bearer custom-key",
            "custom-upstream",
            0.7,
        ),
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
