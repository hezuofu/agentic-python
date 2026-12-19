"""Run the authenticated workspace on loopback with uvicorn's --factory option."""

import os
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.tenancy import TenantPrincipal
from api.auth import BearerTokens
from api.main import create_app
from api.services.artifacts import ArtifactStore
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore


def create_workspace():
    token = os.environ["AGENTIC_WORKSPACE_TOKEN"]
    root = Path(os.getenv("AGENTIC_WORKSPACE_HOME", ".agentic-workspace")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    principal = TenantPrincipal("local", "operator", {"chat": frozenset()}, True)
    app = create_app(
        authenticate=BearerTokens({token: principal}),
        workspace_store=WorkspaceStore(root / "workspace.db"),
        artifact_store=ArtifactStore(root / "artifacts.db"),
        task_store=SQLiteTaskStore(root / "tasks.db"),
        checkpoint_store=SQLiteRunCheckpointStore(root / "runs.db", revision="workspace-v1"),
    )
    frontend = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    index = frontend / "index.html"
    if index.is_file():

        @app.get("/", include_in_schema=False)
        def chat_home() -> FileResponse:
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

        app.mount("/workspace", StaticFiles(directory=frontend, html=True), name="workspace")
    return app
