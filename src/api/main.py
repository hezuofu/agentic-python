from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI

from agentic import (
    Agent,
    AgentRuntime,
    ContextBudget,
    RuntimeComponents,
)
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.memory import MemoryPlugin, SQLiteLongTermMemory
from agentic.models import ChatCompletionsHTTPModel
from agentic.tenancy import TenantPrincipal
from agentic.tracing.cost import TokenRates
from api.auth import Authenticator
from api.dependencies import principal_dependency
from api.errors import install_error_handlers
from api.limits import ChatAdmissionMiddleware, ChatLimits
from api.routers import approvals, chat, controls, tasks
from api.routers.artifacts import artifact_router
from api.routers.workspace import workspace_router
from api.services.artifacts import ArtifactStore
from api.services.runs import RunService
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore


def _context_budget_from_env() -> ContextBudget | None:
    max_name = "AGENTIC_CONTEXT_MAX_TOKENS"
    reserve_name = "AGENTIC_CONTEXT_RESERVE_OUTPUT_TOKENS"
    maximum = os.getenv(max_name, "").strip()
    reserve = os.getenv(reserve_name, "").strip()
    if not maximum:
        if reserve:
            raise ValueError(f"{reserve_name} requires {max_name}")
        return None
    try:
        return ContextBudget(max_tokens=int(maximum), reserve_output_tokens=int(reserve or "0"))
    except ValueError:
        raise ValueError(
            f"{max_name} must be a positive integer and {reserve_name} a non-negative "
            "integer smaller than the maximum"
        ) from None


def _default_runtime(context_budget: ContextBudget | None) -> AgentRuntime:
    db_path = os.getenv("AGENTIC_MEMORY_DB_PATH", "").strip()
    plugins = [MemoryPlugin(SQLiteLongTermMemory(db_path))] if db_path else []
    return AgentRuntime(
        Agent("chat", model=ChatCompletionsHTTPModel.from_env()),
        plugins=plugins,
        components=RuntimeComponents(context_budget=context_budget),
    )


def create_app(
    runtime_factory: Callable[[], AgentRuntime] | None = None,
    *,
    authenticate: Authenticator | None = None,
    tenant_agent: str = "chat",
    tenant_runtime_factory: Callable[[TenantPrincipal], AgentRuntime] | None = None,
    limits: ChatLimits | None = None,
    checkpoint_store: SQLiteRunCheckpointStore | None = None,
    checkpoint_agents: dict[str, Agent] | None = None,
    token_rates: Mapping[tuple[str, str], TokenRates] | None = None,
    workspace_store: WorkspaceStore | None = None,
    artifact_store: ArtifactStore | None = None,
    task_store: SQLiteTaskStore | None = None,
) -> FastAPI:
    """Wire the HTTP service. The runtime factory must create a fresh runtime per run."""
    if authenticate is None and tenant_runtime_factory is not None:
        raise ValueError("A tenant runtime factory requires authentication")
    if checkpoint_store is not None and authenticate is None:
        raise ValueError("HTTP approvals require authentication")
    if workspace_store is not None and authenticate is None:
        raise ValueError("Workspace routes require authentication")
    if artifact_store is not None and authenticate is None:
        raise ValueError("Artifact routes require authentication")
    if task_store is not None and authenticate is None:
        raise ValueError("Task storage requires authentication")
    if checkpoint_agents is not None and checkpoint_store is None:
        raise ValueError("Checkpoint agents require a checkpoint store")
    if tenant_runtime_factory is not None and runtime_factory is not None:
        raise ValueError("Configure only one runtime factory")
    if authenticate is not None and (not callable(authenticate) or not tenant_agent.strip()):
        raise ValueError("Configure an authenticator and an entry agent")
    factory = runtime_factory
    if factory is None and tenant_runtime_factory is None:
        factory = partial(_default_runtime, _context_budget_from_env())
    limits = ChatLimits.from_env() if limits is None else limits
    service = RunService(
        factory=factory,
        tenant_runtime_factory=tenant_runtime_factory,
        tenant_agent=tenant_agent,
        limits=limits,
        checkpoint_store=checkpoint_store,
        checkpoint_agents=checkpoint_agents,
        token_rates=token_rates,
        workspace_store=workspace_store,
        artifact_store=artifact_store,
        task_store=task_store,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await service.jobs.restore(service.task_checkpoint_status)
        try:
            yield
        finally:
            await service.jobs.close()

    app = FastAPI(title="Agentic Chat", lifespan=lifespan)
    app.add_middleware(
        ChatAdmissionMiddleware,
        limits=limits,
        approvals=checkpoint_store is not None,
        workspace=workspace_store is not None,
        controls=authenticate is not None,
    )
    install_error_handlers(app)
    identity = principal_dependency(authenticate, tenant_agent, limits)
    app.include_router(chat.router_for(service, identity, authenticated=authenticate is not None))
    if authenticate is not None:
        app.include_router(controls.router_for(service, identity))
        app.include_router(tasks.router_for(service, identity))
    if checkpoint_store is not None:
        app.include_router(approvals.router_for(service, identity))
    if workspace_store is not None:
        app.include_router(workspace_router(workspace_store, identity))
    if artifact_store is not None:
        app.include_router(artifact_router(artifact_store, identity))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
