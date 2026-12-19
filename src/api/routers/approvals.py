import asyncio
from typing import Annotated, Literal

from anyio import fail_after
from fastapi import APIRouter, Depends, Path, Response
from fastapi.responses import JSONResponse, StreamingResponse

from agentic.tenancy import TenantPrincipal, tenant_scope
from api.dependencies import PrincipalDependency
from api.errors import _approval_response, _error
from api.limits import APPROVAL_PATH, RUN_PATH
from api.schemas.chat import ChatResult
from api.schemas.runs import ApprovalSubmission, ApprovalView, RunView
from api.services.runs import _SSE, RunService


def router_for(service: RunService, identity: PrincipalDependency) -> APIRouter:
    router = APIRouter()
    approvals = service.checkpoint_store
    assert approvals is not None
    limits, tenant_agent, workspace_store = (
        service.limits,
        service.tenant_agent,
        service.workspace_store,
    )

    @router.get(RUN_PATH, response_model=RunView)
    async def run_status(
        response: Response,
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        principal: Annotated[TenantPrincipal | None, Depends(identity)],
    ) -> RunView | JSONResponse:
        assert principal is not None
        try:
            with fail_after(limits.run_timeout), tenant_scope(principal):
                if workspace_store is not None:
                    await asyncio.to_thread(workspace_store.run_session, principal, run_id)
                status = await approvals.get_status(run_id, root_agent=tenant_agent)
            if status is None:
                return _approval_response(run_id, "run_not_found", 404)
            response.headers["Cache-Control"] = "no-store"
            return RunView.model_validate(
                {"run_id": run_id, "status": status, "approval_required": status == "paused"}
            )
        except Exception as exc:
            status_code, error = _error(exc, run_id)
            return _approval_response(run_id, error.code, status_code)

    @router.get(APPROVAL_PATH, response_model=ApprovalView)
    async def get_approval(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        principal: Annotated[TenantPrincipal | None, Depends(identity)],
    ) -> JSONResponse | StreamingResponse:
        return await service.review(run_id, principal, None)

    @router.post(APPROVAL_PATH, response_model=ChatResult, response_model_exclude_unset=True)
    async def submit_approval(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        body: ApprovalSubmission,
        principal: Annotated[TenantPrincipal | None, Depends(identity)],
        events: Literal["activity"] | None = None,
    ) -> JSONResponse | StreamingResponse:
        return await service.review(run_id, principal, body, activity=events == "activity")

    @router.post(APPROVAL_PATH + "/stream", response_class=_SSE, response_model=None)
    async def stream_approval(
        run_id: Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")],
        body: ApprovalSubmission,
        principal: Annotated[TenantPrincipal | None, Depends(identity)],
    ) -> JSONResponse | StreamingResponse:
        return await service.review(run_id, principal, body, stream=True)

    return router
