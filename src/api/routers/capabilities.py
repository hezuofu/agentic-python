"""Application-layer capability endpoints: memory, skills, connectors, agents."""

import json
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import StreamingResponse

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.capabilities import (
    AgentView,
    ConnectorCall,
    ConnectorView,
    MemoryInput,
    MemoryView,
    ModelView,
    OrchestrateRequest,
    OrchestrateResult,
    SkillView,
)
from api.services.capabilities import (
    AgentBrowser,
    CapabilityError,
    ConnectorBrowser,
    MemoryBrowser,
    ModelDirectory,
    SkillBrowser,
)

_MemoryKey = Annotated[str, Path(pattern=r"^[^\s].{0,255}$")]


def capabilities_router(
    *,
    memory_browser: MemoryBrowser | None,
    skills: SkillBrowser | None,
    connectors: ConnectorBrowser | None,
    agents: AgentBrowser | None,
    models: ModelDirectory | None,
    identity: PrincipalDependency,
) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.get("/models", response_model=list[ModelView])
    def list_models(principal: Annotated[TenantPrincipal, Depends(identity)]):
        return models.list_models() if models is not None else []

    if memory_browser is not None:

        @router.get("/memory", response_model=list[MemoryView])
        def list_memory(
            principal: Annotated[TenantPrincipal, Depends(identity)],
            limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        ):
            return memory_browser.list_memories(principal, limit=limit)

        @router.post("/memory/search", response_model=list[MemoryView])
        async def search_memory(
            body: MemoryInput,
            principal: Annotated[TenantPrincipal, Depends(identity)],
        ):
            return await memory_browser.search(principal, str(body.value))

        @router.post("/memory", status_code=201)
        async def add_memory(
            body: MemoryInput,
            principal: Annotated[TenantPrincipal, Depends(identity)],
        ):
            await memory_browser.add(principal, body.key, body.value, body.metadata)
            return {"key": body.key}

        @router.delete("/memory/{key}", status_code=204)
        async def delete_memory(
            key: _MemoryKey,
            principal: Annotated[TenantPrincipal, Depends(identity)],
        ):
            if not await memory_browser.delete(principal, key):
                raise CapabilityError("memory_not_found", 404)

    if skills is not None:

        @router.get("/skills", response_model=list[SkillView])
        def list_skills(principal: Annotated[TenantPrincipal | None, Depends(identity)]):
            return skills.list_skills(principal)

    if connectors is not None:

        @router.get("/connectors", response_model=list[ConnectorView])
        def list_connectors(principal: Annotated[TenantPrincipal | None, Depends(identity)]):
            return connectors.list_connectors(principal)

        @router.post("/connectors/{name}/call")
        async def call_connector(
            name: str,
            body: ConnectorCall,
            principal: Annotated[TenantPrincipal, Depends(identity)],
        ):
            return await connectors.invoke(principal, name, body.arguments)

    if agents is not None:

        @router.get("/agents", response_model=list[AgentView])
        def list_agents(principal: Annotated[TenantPrincipal | None, Depends(identity)]):
            return agents.list_agents(principal)

        @router.post("/agents/orchestrate", response_model=OrchestrateResult)
        async def orchestrate(
            body: OrchestrateRequest,
            principal: Annotated[TenantPrincipal, Depends(identity)],
        ):
            outcomes = await agents.orchestrate(principal, body.tasks, body.max_concurrency)
            return OrchestrateResult(outcomes=outcomes)

        @router.post("/agents/orchestrate/stream")
        async def orchestrate_stream(
            body: OrchestrateRequest,
            principal: Annotated[TenantPrincipal, Depends(identity)],
        ):
            async def frames() -> AsyncGenerator[str, None]:
                async for message in agents.orchestrate_stream(
                    principal, body.tasks, body.max_concurrency
                ):
                    yield (
                        f"event: {message['event']}\n"
                        f"data: {json.dumps(message['data'], default=str)}\n\n"
                    )

            return StreamingResponse(
                frames(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
            )

    return router
