from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Response

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.workspace import (
    BranchRequest,
    ProjectView,
    SessionHistory,
    SessionPatch,
    SessionSearchPage,
    SessionSearchRequest,
    SessionVersion,
    SessionView,
    StepView,
    TitleRequest,
)

from ..services.workspace import WorkspaceStore

ResourceId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


def workspace_router(store: WorkspaceStore, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1")

    @router.get("/projects", response_model=list[ProjectView])
    def projects(principal: Annotated[TenantPrincipal, Depends(identity)]):
        return store.projects(principal)

    @router.post("/projects", status_code=201, response_model=ProjectView)
    def create_project(
        body: TitleRequest, principal: Annotated[TenantPrincipal, Depends(identity)]
    ):
        return store.projects(principal, body.title)

    @router.patch("/projects/{project_id}", response_model=ProjectView)
    def rename_project(
        project_id: ResourceId,
        body: TitleRequest,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ):
        return store.rename_project(principal, project_id, body.title)

    @router.delete("/projects/{project_id}", status_code=204)
    def delete_project(
        project_id: ResourceId, principal: Annotated[TenantPrincipal, Depends(identity)]
    ):
        store.delete_project(principal, project_id)
        return Response(status_code=204)

    @router.get("/projects/{project_id}/sessions", response_model=list[SessionView])
    def sessions(
        project_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
        archived: Annotated[Literal["active", "archived", "all"], Query()] = "active",
    ):
        return store.sessions(principal, project_id, view=archived)

    @router.post("/projects/{project_id}/sessions", status_code=201, response_model=SessionView)
    def create_session(
        project_id: ResourceId,
        body: TitleRequest,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ):
        return store.sessions(principal, project_id, body.title)

    @router.post("/sessions/search", response_model=SessionSearchPage)
    def search_sessions(
        body: SessionSearchRequest, principal: Annotated[TenantPrincipal, Depends(identity)]
    ) -> SessionSearchPage:
        return store.search_sessions(principal, body.query, limit=body.limit, offset=body.offset)

    @router.get("/sessions/{session_id}", response_model=SessionHistory)
    def history(session_id: ResourceId, principal: Annotated[TenantPrincipal, Depends(identity)]):
        return store.history(principal, session_id)

    @router.patch("/sessions/{session_id}", response_model=SessionView)
    def update_session(
        session_id: ResourceId,
        body: SessionPatch,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> SessionView:
        return store.update_session(principal, session_id, title=body.title, archived=body.archived)

    @router.get("/sessions/{session_id}/versions", response_model=list[SessionVersion])
    def versions(session_id: ResourceId, principal: Annotated[TenantPrincipal, Depends(identity)]):
        return store.versions(principal, session_id)

    @router.get("/sessions/{session_id}/versions/{version}", response_model=SessionHistory)
    def version_history(
        session_id: ResourceId,
        version: Annotated[int, Path(ge=0)],
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ):
        return store.history(principal, session_id, version)

    @router.post("/sessions/{session_id}/branch", status_code=201, response_model=SessionView)
    def branch(
        session_id: ResourceId,
        body: BranchRequest,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ):
        return store.branch(principal, session_id, body.version, body.title, body.before_message)

    @router.get("/sessions/{session_id}/runs/{run_id}/steps", response_model=list[StepView])
    def steps(
        session_id: ResourceId,
        run_id: ResourceId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ):
        return store.steps(principal, session_id, run_id)

    @router.post(
        "/sessions/{session_id}/runs/{run_id}/steps/{turn}/branch",
        status_code=201,
        response_model=SessionView,
    )
    def branch_step(
        session_id: ResourceId,
        run_id: ResourceId,
        turn: Annotated[int, Path(ge=0)],
        body: TitleRequest,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ):
        return store.branch_step(principal, session_id, run_id, turn, body.title)

    @router.delete("/sessions/{session_id}", status_code=204)
    async def delete(
        session_id: ResourceId, principal: Annotated[TenantPrincipal, Depends(identity)]
    ):
        await store.delete_session(principal, session_id)
        return Response(status_code=204)

    return router
