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
from api.dependencies import operator_dependency, principal_dependency
from api.errors import install_error_handlers
from api.limits import ChatAdmissionMiddleware, ChatLimits
from api.routers import approvals, chat, controls, tasks
from api.routers.artifacts import artifact_router
from api.routers.capabilities import capabilities_router
from api.routers.config import config_router
from api.routers.extensions import extensions_router
from api.routers.files import files_router
from api.routers.knowledge import knowledge_router
from api.routers.models import models_router
from api.routers.schedules import schedules_router
from api.routers.workspace import workspace_router
from api.routers.workspace_files import workspace_files_router
from api.services.artifacts import ArtifactStore
from api.services.capabilities import (
    AgentBrowser,
    ConnectorBrowser,
    MemoryBrowser,
    SkillBrowser,
    SkillRuntimeSource,
)
from api.services.config import ConfigStore
from api.services.connectors import MCPServerService
from api.services.knowledge import KnowledgeService
from api.services.models import ModelStore
from api.services.plugins import PluginCatalog
from api.services.runs import RunService
from api.services.schedules import ScheduleService
from api.services.storage import StorageRegistry
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore
from api.services.workspace_files import WorkspaceFiles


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
    plugin_catalog: PluginCatalog | None = None,
    capability_memory_db: str | None = None,
    capability_agents: Mapping[str, Agent] | None = None,
    capability_mcp: MCPRegistry | None = None,
    mcp_servers: MCPServerService | None = None,
    direct_connector_tools: Iterable[str] = (),
    capability_namespace: str = "default",
    available_models: Iterable[str] | None = None,
    config_store: ConfigStore | None = None,
    model_store: ModelStore | None = None,
    workspace_operator: tuple[str, str] | None = None,
    storage_registry: StorageRegistry | None = None,
    knowledge_service: KnowledgeService | None = None,
    schedule_service: ScheduleService | None = None,
    workspace_files: WorkspaceFiles | None = None,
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
    if plugin_catalog is not None and authenticate is None:
        raise ValueError("Plugin catalog requires authentication")
    if authenticate is not None and (not callable(authenticate) or not tenant_agent.strip()):
        raise ValueError("Configure an authenticator and an entry agent")
    if capability_memory_db is not None and authenticate is None:
        raise ValueError("Capability memory requires authentication")
    if capability_agents is not None and authenticate is None:
        raise ValueError("Capability agents require authentication")
    if capability_mcp is not None and authenticate is None:
        raise ValueError("Capability connectors require authentication")
    if mcp_servers is not None and authenticate is None:
        raise ValueError("MCP connector servers require authentication")
    if config_store is not None and authenticate is None:
        raise ValueError("Config routes require authentication")
    if model_store is not None and authenticate is None:
        raise ValueError("Model routes require authentication")
    if schedule_service is not None and authenticate is None:
        raise ValueError("Scheduled tasks require authentication")
    if knowledge_service is not None and authenticate is None:
        raise ValueError("Knowledge base requires authentication")
    if workspace_files is not None and authenticate is None:
        raise ValueError("Workspace files require authentication")
    if workspace_operator is None and any(
        store is not None
        for store in (config_store, model_store, plugin_catalog, mcp_servers, workspace_files)
    ):
        raise ValueError("Workspace management requires an explicit workspace operator")
    if model_store is not None:
        model_store.seed_from_env()
    direct_tools = frozenset(direct_connector_tools)
    skill_source = SkillRuntimeSource(skill_catalog, plugin_catalog, config_store)
    factory, limits, model_catalog = resolve_defaults(
        runtime_factory,
        use_default_runtime=tenant_runtime_factory is None,
        skill_catalog=skill_source,
        limits=limits,
        available_models=available_models,
        model_factory=model_store.build_model if model_store is not None else None,
    )
    catalog = model_store if model_store is not None else model_catalog
    service = RunService(
        factory=factory,
        managed_models=(
            model_store is not None and runtime_factory is None and tenant_runtime_factory is None
        ),
        tenant_runtime_factory=tenant_runtime_factory,
        tenant_agent=tenant_agent,
        limits=limits,
        checkpoint_store=checkpoint_store,
        checkpoint_agents=checkpoint_agents,
        token_rates=token_rates,
        workspace_store=workspace_store,
        artifact_store=artifact_store,
        task_store=task_store,
        model_catalog=catalog,
    )
    if schedule_service is not None:
        schedule_service.bind(service)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await service.jobs.restore(service.task_checkpoint_status)
        if schedule_service is not None and schedule_service.autostart:
            await schedule_service.start()
        try:
            yield
        finally:
            if schedule_service is not None:
                await schedule_service.close()
            await service.jobs.close()

    app = FastAPI(title="Agentic Chat", lifespan=lifespan)
    app.add_middleware(
        ChatAdmissionMiddleware,
        limits=limits,
        approvals=checkpoint_store is not None,
        workspace=workspace_store is not None,
        controls=authenticate is not None,
        knowledge=knowledge_service is not None,
        schedules=schedule_service is not None,
    )
    install_error_handlers(app)
    identity = principal_dependency(authenticate, tenant_agent, limits)
    app.include_router(chat.router_for(service, identity, authenticated=authenticate is not None))
    if authenticate is not None:
        app.include_router(controls.router_for(service, identity))
        app.include_router(tasks.router_for(service, identity))
    if schedule_service is not None and authenticate is not None:
        app.include_router(schedules_router(schedule_service, identity))
    if checkpoint_store is not None:
        app.include_router(approvals.router_for(service, identity))
    if workspace_store is not None:
        app.include_router(workspace_router(workspace_store, identity))
    if artifact_store is not None:
        if storage_registry is not None:
            artifact_store.use_registry(storage_registry)
        app.include_router(artifact_router(artifact_store, identity))
        app.include_router(files_router(artifact_store, identity))
    if knowledge_service is not None:
        app.include_router(knowledge_router(knowledge_service, identity))
    operator = None
    if workspace_operator is not None:
        operator = operator_dependency(identity, workspace_operator)
        if workspace_files is not None:
            app.include_router(workspace_files_router(workspace_files, operator))
        if config_store is not None:
            app.include_router(config_router(config_store, operator))
        if model_store is not None:
            app.include_router(models_router(model_store, operator))

    memory_browser = (
        MemoryBrowser(capability_memory_db, namespace=capability_namespace)
        if capability_memory_db
        else None
    )
    skill_browser = SkillBrowser(
        skill_catalog, tenant_agent, plugins=plugin_catalog, config=config_store
    )
    server_service = mcp_servers or (
        MCPServerService(
            config_store,
            builtin_registry=capability_mcp,
            agent=tenant_agent,
            direct_tools=direct_tools,
            plugins=plugin_catalog,
        )
        if config_store is not None
        else None
    )
    capability_router = capabilities_router(
        memory_browser=memory_browser,
        skills=skill_browser,
        connectors=ConnectorBrowser(capability_mcp, tenant_agent, direct_tools, limits.run_timeout),
        agents=AgentBrowser(capability_agents, tenant_agent),
        models=catalog,
        identity=identity,
    )
    if capability_router.routes:
        app.include_router(capability_router)
    app.include_router(
        extensions_router(
            skills=skill_browser,
            mcp_servers=server_service,
            plugins=plugin_catalog,
            identity=identity,
            operator=operator,
        )
    )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
