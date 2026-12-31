from typing import Annotated

from anyio import CancelScope, current_time
from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import Response

from agentic.checkpoints import RunCheckpointError
from agentic.memory.session import await_session_mutation
from agentic.tenancy import TenantPrincipal, tenant_scope
from api.dependencies import PrincipalDependency
from api.schemas.chat import ChatRequest
from api.schemas.tasks import TaskView
from api.services.runs import RunService
from api.services.workspace import WorkspaceError


def router_for(service: RunService, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter()
    jobs, limits = service.jobs, service.limits
    checkpoint_store, tenant_agent = service.checkpoint_store, service.tenant_agent

    @router.post("/v1/tasks", status_code=202, response_model_exclude_unset=True)
    async def submit_task(
        body: ChatRequest, principal: Annotated[TenantPrincipal, Depends(identity)]
    ) -> TaskView:
        return service.submit_task(principal, body).view()

    @router.get("/v1/tasks", response_model_exclude_unset=True)
    async def list_tasks(
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[TaskView]:
        return jobs.list_tasks(principal)

    @router.get("/v1/tasks/{run_id}", response_model_exclude_unset=True)
    async def task_status(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        principal: Annotated[TenantPrincipal, Depends(identity)],
        after: Annotated[int | None, Query(ge=0)] = None,
    ) -> TaskView:
        job = jobs.get(principal, run_id)
        if after == job.revision and job.status in ("queued", "running", "paused"):
            with CancelScope(deadline=current_time() + min(15, limits.run_timeout)):
                await job.changed.wait()
        return job.view()

    @router.post("/v1/tasks/{run_id}/cancel", status_code=202)
    async def cancel_task(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        job = jobs.get(principal, run_id)
        if job.cancel_resume is not None:
            job.cancel_resume()
            return Response(status_code=202)
        if job.status == "paused" and checkpoint_store is not None:
            try:
                with tenant_scope(principal):
                    await await_session_mutation(
                        checkpoint_store.cancel_paused(run_id, root_agent=tenant_agent)
                    )
            except RunCheckpointError as exc:
                raise WorkspaceError("task_not_active", 409) from exc
            job.update("cancelled")
            return Response(status_code=202)
        if job.task is None or job.task.done() or job.status not in ("queued", "running"):
            raise WorkspaceError("task_not_active", 409)
        job.task.cancel()
        return Response(status_code=202)

    return router
