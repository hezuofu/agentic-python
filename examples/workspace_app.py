"""Run the authenticated workspace on loopback with uvicorn's --factory option."""

import os
from pathlib import Path

from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.tenancy import TenantPrincipal
from api.auth import BearerTokens
from api.main import create_app
from api.services.artifacts import ArtifactStore
from api.services.workspace import WorkspaceStore


def create_workspace():
    token = os.environ["AGENTIC_WORKSPACE_TOKEN"]
    root = Path(os.getenv("AGENTIC_WORKSPACE_HOME", ".agentic-workspace")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    principal = TenantPrincipal("local", "operator", {"chat": frozenset()}, True)
    return create_app(
        authenticate=BearerTokens({token: principal}),
        workspace_store=WorkspaceStore(root / "workspace.db"),
        artifact_store=ArtifactStore(root / "artifacts.db"),
        checkpoint_store=SQLiteRunCheckpointStore(root / "runs.db", revision="workspace-v1"),
    )
