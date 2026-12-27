from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Path, Query, Response

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.knowledge import (
    KnowledgeArtifactSave,
    KnowledgeDocumentContent,
    KnowledgeDocumentCreate,
    KnowledgeDocumentDetail,
    KnowledgeDocumentUpdate,
    KnowledgeDocumentUpload,
    KnowledgeDocumentView,
    KnowledgeFolderCreate,
    KnowledgeFolderUpdate,
    KnowledgeFolderView,
    KnowledgeLinkCreate,
    KnowledgeTaskGroup,
)

from ..services.artifacts import _HEADERS
from ..services.knowledge import KnowledgeService


def knowledge_router(service: KnowledgeService, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/knowledge")
    ResourceId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]
    FolderScope = Annotated[str | None, Query(pattern=r"^(root|[0-9a-f]{32})$")]

    @router.get("/folders", response_model=list[KnowledgeFolderView])
    def list_folders(
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[KnowledgeFolderView]:
        response.headers.update(_HEADERS)
        return service.list_folders(principal)

    @router.post("/folders", status_code=201, response_model=KnowledgeFolderView)
    def create_folder(
        body: KnowledgeFolderCreate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeFolderView:
        return service.create_folder(principal, body.name, body.parent_id)

    @router.patch("/folders/{folder_id}", response_model=KnowledgeFolderView)
    def update_folder(
        folder_id: ResourceId,
        body: KnowledgeFolderUpdate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeFolderView:
        return service.update_folder(principal, folder_id, body.model_dump(exclude_unset=True))

    @router.delete("/folders/{folder_id}", status_code=204)
    def delete_folder(
        folder_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        service.delete_folder(principal, folder_id)
        return Response(status_code=204)

    @router.get("/documents", response_model=list[KnowledgeDocumentView])
    def list_documents(
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
        folder_id: FolderScope = None,
        q: Annotated[str | None, Query(max_length=200)] = None,
        filter: Annotated[Literal["all", "recent", "favorite"], Query()] = "all",
        media_type: Annotated[str | None, Query(max_length=100)] = None,
    ) -> list[KnowledgeDocumentView]:
        response.headers.update(_HEADERS)
        return service.list_documents(
            principal, folder_id=folder_id, query=q, filter=filter, media_type=media_type
        )

    @router.post("/documents", status_code=201, response_model=KnowledgeDocumentDetail)
    async def create_document(
        body: KnowledgeDocumentCreate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentDetail:
        return await service.create_document(principal, body.name, body.content, body.folder_id)

    @router.post("/documents/upload", status_code=201, response_model=KnowledgeDocumentDetail)
    async def upload_document(
        body: KnowledgeDocumentUpload,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentDetail:
        return await service.upload_document(
            principal, body.name, body.content_base64, body.folder_id
        )

    @router.post("/documents/link", status_code=201, response_model=KnowledgeDocumentDetail)
    def create_link(
        body: KnowledgeLinkCreate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentDetail:
        return service.add_link(principal, body.url, body.name, body.folder_id)

    @router.get("/documents/{document_id}", response_model=KnowledgeDocumentDetail)
    def get_document(
        document_id: ResourceId,
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentDetail:
        response.headers.update(_HEADERS)
        return service.get_document(principal, document_id)

    @router.get("/documents/{document_id}/content")
    async def document_content(
        document_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        data, media_type, name = await service.content(principal, document_id)
        return Response(
            data,
            media_type=media_type,
            headers={
                **_HEADERS,
                "Content-Disposition": f"inline; filename*=UTF-8''{quote(name)}",
            },
        )

    @router.put("/documents/{document_id}/content", response_model=KnowledgeDocumentDetail)
    async def write_document_content(
        document_id: ResourceId,
        body: KnowledgeDocumentContent,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentDetail:
        return await service.write_text(principal, document_id, body.content)

    @router.patch("/documents/{document_id}", response_model=KnowledgeDocumentView)
    def update_document(
        document_id: ResourceId,
        body: KnowledgeDocumentUpdate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentView:
        return service.update_document(principal, document_id, body.model_dump(exclude_unset=True))

    @router.delete("/documents/{document_id}", status_code=204)
    async def delete_document(
        document_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        await service.delete_document(principal, document_id)
        return Response(status_code=204)

    @router.get("/tasks", response_model=list[KnowledgeTaskGroup])
    def task_groups(
        response: Response,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[KnowledgeTaskGroup]:
        response.headers.update(_HEADERS)
        return service.task_groups(principal)

    @router.post("/tasks/{file_id}/save", status_code=201, response_model=KnowledgeDocumentView)
    async def save_artifact(
        file_id: ResourceId,
        body: KnowledgeArtifactSave,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> KnowledgeDocumentView:
        return await service.save_artifact(principal, file_id, body.folder_id)

    return router
