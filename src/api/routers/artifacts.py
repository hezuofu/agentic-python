from typing import Annotated

from fastapi import APIRouter, Depends, Response

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.artifacts import ArtifactView
from api.services.artifacts import _HEADERS, ArtifactStore

from .workspace import ResourceId


def artifact_router(store: ArtifactStore, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/runs/{run_id}/artifacts")

    @router.get("")
    def artifacts(
        run_id: ResourceId,
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[ArtifactView]:
        response.headers.update(_HEADERS)
        return store.list_artifacts(principal, run_id)

    @router.get("/{artifact_id}")
    async def preview(
        run_id: ResourceId,
        artifact_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        return await store.preview(principal, run_id, artifact_id)

    return router
