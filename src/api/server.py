"""Assemble the API server with the bundled web client."""

import os
import secrets
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from agentic import Agent
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.skills import LocalSkillCatalog
from agentic.tenancy import TenantPrincipal
from api.auth import BearerTokens
from api.main import create_app
from api.services.artifacts import ArtifactStore
from api.services.config import ConfigStore
from api.services.knowledge import KnowledgeService
from api.services.models import ModelStore
from api.services.plugins import PluginCatalog
from api.services.schedules import ScheduleService
from api.services.storage import default_registry
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore
from api.services.workspace_files import WorkspaceFiles

_WEB_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _api_token(root: Path) -> str:
    configured = os.environ.get("AGENTIC_API_TOKEN", "").strip()
    token_path = root / ".api-token"
    if configured:
        os.environ["AGENTIC_API_TOKEN"] = configured
        if not token_path.exists():
            try:
                descriptor = os.open(token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(descriptor, "w", encoding="utf-8") as token_file:
                    token_file.write(configured)
        return configured

    try:
        descriptor = os.open(token_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        token = token_path.read_text(encoding="utf-8").strip()
        if not token:
            raise RuntimeError("The local API token file is empty") from None
        os.environ["AGENTIC_API_TOKEN"] = token
        return token
    token = secrets.token_urlsafe(32)
    with os.fdopen(descriptor, "w", encoding="utf-8") as token_file:
        token_file.write(token)
    os.environ["AGENTIC_API_TOKEN"] = token
    return token


def create_server() -> FastAPI:
    root = Path(os.getenv("AGENTIC_API_HOME", ".agentic-data")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    token = _api_token(root)
    skill_root = os.environ.get("AGENTIC_SKILLS_DIR", "").strip()
    skill_names = [
        name.strip() for name in os.environ.get("AGENTIC_SKILLS", "").split(",") if name.strip()
    ]
    if bool(skill_root) != bool(skill_names):
        raise ValueError("Configure both AGENTIC_SKILLS_DIR and AGENTIC_SKILLS")
    catalog = LocalSkillCatalog(skill_root, skill_names, permissions=()) if skill_names else None
    config_store = ConfigStore(root / "config.db")
    plugins_dir = os.environ.get("AGENTIC_PLUGINS_DIR", "").strip() or str(root / "plugins")
    plugins = PluginCatalog(
        plugins_dir,
        config_store=config_store,
        reserved_skills=tuple(item.name for item in catalog.metadata) if catalog else (),
    )
    grants = frozenset({"load_skill"})

    # Specialist agents are opt-in via AGENTIC_AGENTS (comma-separated names)
    # and run only through the bounded orchestration endpoint, never on the
    # chat path.
    agent_names = [
        name.strip()
        for name in os.environ.get("AGENTIC_AGENTS", "").split(",")
        if name.strip() and name.strip() != "chat"
    ]
    agents: dict[str, Agent] = {}
    agent_grants: dict[str, frozenset[str]] = {"chat": grants}
    model_store = ModelStore(root / "models.db")
    model_store.seed_from_env()
    if os.environ.get("AGENT_MODEL_BASE_URL") and agent_names:
        # Model construction needs credentials; only wire the specialist catalog
        # when the environment is configured, so startup never fails.
        for name in agent_names:
            agent_grants[name] = grants
            agents[name] = Agent(
                name,
                model=model_store.build_model(),
                instructions=(
                    f"You are a specialist agent named {name}. Complete the assigned task."
                ),
            )
    principal = TenantPrincipal("local", "operator", agent_grants, True)
    local_root = os.environ.get("AGENTIC_FILES_LOCAL_DIR", "").strip() or str(root / "local_files")
    registry = default_registry(root / "artifacts.db", local_root=local_root)

    def configured_backend() -> str:
        chosen = config_store.get("files").get("default_backend")
        return (
            chosen if isinstance(chosen, str) and chosen in registry.backends else registry.default
        )

    workspace_store = WorkspaceStore(root / "workspace.db")
    artifact_store = ArtifactStore(
        root / "artifacts.db", registry=registry, default_backend=configured_backend
    )
    knowledge_service = KnowledgeService(
        root / "knowledge.db",
        registry=registry,
        artifacts=artifact_store,
        workspace=workspace_store,
        default_backend=configured_backend,
    )
    schedule_service = ScheduleService(
        root / "schedules.db",
        principal_for=lambda tenant, subject: (
            principal if (tenant, subject) == (principal.tenant_id, principal.subject) else None
        ),
    )
    app = create_app(
        authenticate=BearerTokens({token: principal}),
        workspace_store=workspace_store,
        artifact_store=artifact_store,
        task_store=SQLiteTaskStore(root / "tasks.db"),
        checkpoint_store=SQLiteRunCheckpointStore(root / "runs.db", revision="workspace-v1"),
        skill_catalog=catalog,
        plugin_catalog=plugins,
        capability_memory_db=str(root / "memory.db"),
        capability_agents=agents or None,
        config_store=config_store,
        model_store=model_store,
        workspace_operator=(principal.tenant_id, principal.subject),
        storage_registry=registry,
        knowledge_service=knowledge_service,
        schedule_service=schedule_service,
        workspace_files=WorkspaceFiles(
            os.environ.get("AGENTIC_WORKSPACE_ROOT", "").strip() or str(root / "workspace_files")
        ),
    )
    frontend = _WEB_DIST
    index = frontend / "index.html"
    if index.is_file():

        @app.get("/", include_in_schema=False)
        def home() -> FileResponse:
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

        @app.get("/v1/local-session", include_in_schema=False)
        def local_session(request: Request) -> JSONResponse:
            client = request.client.host if request.client else ""
            if client not in {"127.0.0.1", "::1", "testclient"}:
                return JSONResponse({"code": "not_found"}, status_code=404)
            return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})

        app.mount("/", StaticFiles(directory=frontend, html=True), name="web")
    return app
