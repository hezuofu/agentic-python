from typing import Annotated

from fastapi import APIRouter, Depends, Path
from fastapi.responses import Response

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.limits import RUN_PATH
from api.schemas.runs import (
    SteeringSubmission,
)
from api.services.runs import RunService
from api.services.workspace import WorkspaceError


def router_for(service: RunService, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter()
    controls = service.controls

    @router.post(RUN_PATH + "/steer", status_code=202)
    async def steer_run(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        body: SteeringSubmission,
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        if not controls.get(principal, run_id).steer(body.input):
            raise WorkspaceError("steering_unavailable", 409)
        return Response(status_code=202)

    @router.post(RUN_PATH + "/stop", status_code=202)
    async def stop_run(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        principal: Annotated[TenantPrincipal, Depends(identity)],
    ) -> Response:
        controls.get(principal, run_id).stop()
        return Response(status_code=202)

    return router
