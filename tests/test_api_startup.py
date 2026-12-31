import os
import secrets

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("uvicorn")

from fastapi.testclient import TestClient  # noqa: E402
from uvicorn.importer import import_from_string  # noqa: E402

from api import server  # noqa: E402


def test_standalone_api_factory_starts_without_web_or_local_storage(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTIC_API_TOKEN", raising=False)
    home = tmp_path / "api-data"
    monkeypatch.setenv("AGENTIC_API_HOME", str(home))
    factory = import_from_string("api.main:create_app")
    with TestClient(factory()) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/").status_code == 404
        assert client.get("/v1/projects").status_code == 404
    assert not home.exists()


@pytest.mark.parametrize("built", [False, True])
def test_web_factory_enables_authenticated_projects_and_mounts_built_assets(
    monkeypatch, tmp_path, built
):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("AGENTIC_API_TOKEN", token)
    monkeypatch.setenv("AGENTIC_API_HOME", str(tmp_path / "web-data"))
    for name in ("AGENTIC_SKILLS_DIR", "AGENTIC_SKILLS", "AGENTIC_AGENTS"):
        monkeypatch.delenv(name, raising=False)
    dist = tmp_path / "dist"
    monkeypatch.setattr(server, "_WEB_DIST", dist)
    if built:
        dist.mkdir()
        (dist / "index.html").write_text("<title>Agentic</title>", encoding="utf-8")
        (dist / "client.js").write_text("/* agentic client */", encoding="utf-8")
    factory = import_from_string("api.server:create_server")
    with TestClient(factory()) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/v1/projects").status_code == 401
        assert client.get("/v1/projects", headers={"Authorization": f"Bearer {token}"}).is_success
        home = client.get("/")
        if built:
            assert home.text == "<title>Agentic</title>"
            assert client.get("/client.js").text == "/* agentic client */"
        else:
            assert home.status_code == 404


def test_web_factory_reuses_generated_token_when_not_configured(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTIC_API_TOKEN", raising=False)
    monkeypatch.setenv("AGENTIC_API_HOME", str(tmp_path / "web-data"))
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<title>Agentic</title>", encoding="utf-8")
    monkeypatch.setattr(server, "_WEB_DIST", dist)
    factory = import_from_string("api.server:create_server")

    with TestClient(factory()) as first:
        token = first.get("/v1/local-session").json()["token"]
        assert os.environ["AGENTIC_API_TOKEN"] == token
    with TestClient(factory()) as second:
        assert second.get("/v1/local-session").json()["token"] == token
        assert os.environ["AGENTIC_API_TOKEN"] == token

    assert (tmp_path / "web-data" / ".api-token").read_text(encoding="utf-8") == token
