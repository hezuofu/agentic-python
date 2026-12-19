from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from contextlib import asynccontextmanager

from fastapi import FastAPI

from agentic import Agent, AgentRuntime
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.mcp import MCPRegistry
from agentic.skills import LocalSkillCatalog
from agentic.tenancy import TenantPrincipal
from agentic.tracing.cost import TokenRates
from api.auth import Authenticator
from api.bootstrap import resolve_defaults
from api.dependencies import principal_dependency
from api.errors import install_error_handlers
from api.limits import ChatAdmissionMiddleware, ChatLimits
from api.routers import approvals, chat, controls, tasks
from api.routers.artifacts import artifact_router
from api.routers.capabilities import capabilities_router
from api.routers.workspace import workspace_router
from api.services.artifacts import ArtifactStore
from api.services.capabilities import (
    AgentBrowser,
    ConnectorBrowser,
    MemoryBrowser,
    SkillBrowser,
)
from api.services.runs import RunService
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore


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
    skill_catalog: LocalSkillCatalog | None = None,
    capability_memory_db: str | None = None,
    capability_agents: Mapping[str, Agent] | None = None,
    capability_mcp: MCPRegistry | None = None,
    direct_connector_tools: Iterable[str] = (),
    capability_namespace: str = "default",
    available_models: Iterable[str] | None = None,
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
    if skill_catalog is not None and (
        authenticate is None or runtime_factory is not None or tenant_runtime_factory is not None
    ):
        raise ValueError("A skill catalog requires the authenticated default runtime")
    if authenticate is not None and (not callable(authenticate) or not tenant_agent.strip()):
        raise ValueError("Configure an authenticator and an entry agent")
    if capability_memory_db is not None and authenticate is None:
        raise ValueError("Capability memory requires authentication")
    if capability_agents is not None and authenticate is None:
        raise ValueError("Capability agents require authentication")
    if capability_mcp is not None and authenticate is None:
        raise ValueError("Capability connectors require authentication")
    factory, limits, model_catalog = resolve_defaults(
        runtime_factory,
        use_default_runtime=tenant_runtime_factory is None,
        skill_catalog=skill_catalog,
        limits=limits,
        available_models=available_models,
    )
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
        model_catalog=model_catalog,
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

    memory_browser = (
        MemoryBrowser(capability_memory_db, namespace=capability_namespace)
        if capability_memory_db
        else None
    )
    capability_router = capabilities_router(
        memory_browser=memory_browser,
        skills=SkillBrowser(skill_catalog, tenant_agent),
        connectors=ConnectorBrowser(
            capability_mcp, tenant_agent, direct_connector_tools, limits.run_timeout
        ),
        agents=AgentBrowser(capability_agents, tenant_agent),
        models=model_catalog,
        identity=identity,
    )
    if capability_router.routes:
        app.include_router(capability_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
