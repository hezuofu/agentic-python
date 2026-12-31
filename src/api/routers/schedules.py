from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.schedules import (
    ScheduleCreate,
    ScheduleDetail,
    ScheduleRunView,
    ScheduleUpdate,
    ScheduleView,
)
from api.services.schedules import ScheduleService


def schedules_router(service: ScheduleService, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter(prefix="/v1/schedules")
    ScheduleId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]

    @router.get("", response_model=list[ScheduleView])
    def list_schedules(
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[ScheduleView]:
        return service.list_schedules(principal)

    @router.post("", status_code=201, response_model=ScheduleView)
    def create_schedule(
        body: ScheduleCreate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> ScheduleView:
        return service.create(
            principal,
            name=body.name,
            prompt=body.prompt,
            trigger=body.trigger,
            model=body.model,
            enabled=body.enabled,
        )

    @router.get("/{schedule_id}", response_model=ScheduleDetail)
    def get_schedule(
        schedule_id: ScheduleId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> ScheduleDetail:
        return service.get(principal, schedule_id)

    @router.get("/{schedule_id}/runs", response_model=list[ScheduleRunView])
    def list_runs(
        schedule_id: ScheduleId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> list[ScheduleRunView]:
        return service.runs(principal, schedule_id)

    @router.post("/{schedule_id}/run", status_code=202, response_model=ScheduleRunView)
    async def run_schedule(
        schedule_id: ScheduleId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> ScheduleRunView:
        return await service.run_now(principal, schedule_id)

    @router.patch("/{schedule_id}", response_model=ScheduleView)
    def update_schedule(
        schedule_id: ScheduleId,
        body: ScheduleUpdate,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> ScheduleView:
        return service.update(principal, schedule_id, body.model_dump(exclude_unset=True))

    @router.delete("/{schedule_id}", status_code=204)
    def delete_schedule(
        schedule_id: ScheduleId,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        service.delete(principal, schedule_id)
        return Response(status_code=204)

    return router
