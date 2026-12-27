from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.artifacts import FileView

from ..services.artifacts import _HEADERS, ArtifactStore
from .workspace import ResourceId


def files_router(store: ArtifactStore, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/files")

    @router.get("", response_model=list[FileView])
    def list_files(
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
        run_id: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
    ) -> list[FileView]:
        response.headers.update(_HEADERS)
        return store.list_files(principal, run_id=run_id)

    @router.get("/{file_id}", response_model=FileView)
    async def get_file(
        file_id: ResourceId,
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> FileView:
        response.headers.update(_HEADERS)
        return await store.get_file(principal, file_id)

    @router.get("/{file_id}/content")
    async def content(
        file_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        return await store.content(principal, file_id)

    @router.get("/{file_id}/url")
    async def url(
        file_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> dict[str, int | str]:
        return await store.file_url(principal, file_id)

    @router.delete("/{file_id}", status_code=204)
    async def remove(
        file_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        await store.delete_file(principal, file_id)
        return Response(status_code=204)

    return router
