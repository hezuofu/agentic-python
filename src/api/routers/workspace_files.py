from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.workspace_files import FileContent, FileTree, GitDiff, GitStatus

from ..services.workspace_files import WorkspaceFiles

PathQuery = Annotated[
    str | None, Query(max_length=4096, description="Path relative to the workspace root")
]


def workspace_files_router(files: WorkspaceFiles, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/workspace")

    @router.get("/tree", response_model=FileTree)
    def tree(
        principal: Annotated[TenantPrincipal, Depends(identity)],
        path: PathQuery = None,
    ) -> FileTree:
        del principal
        return files.tree(path)

    @router.get("/file", response_model=FileContent)
    def file(
        principal: Annotated[TenantPrincipal, Depends(identity)],
        path: Annotated[str, Query(min_length=1, max_length=4096)],
    ) -> FileContent:
        del principal
        return files.read(path)

    @router.get("/git/status", response_model=GitStatus)
    def git_status(principal: Annotated[TenantPrincipal, Depends(identity)]) -> GitStatus:
        del principal
        return files.git_status()

    @router.get("/git/diff", response_model=GitDiff)
    def git_diff(
        principal: Annotated[TenantPrincipal, Depends(identity)],
        path: PathQuery = None,
        scope: Annotated[Literal["all", "staged", "unstaged"], Query()] = "all",
    ) -> GitDiff:
        del principal
        return files.git_diff(path, scope)

    return router
