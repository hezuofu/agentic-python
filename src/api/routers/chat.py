from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, StreamingResponse

from agentic.tenancy import TenantPrincipal
from api.dependencies import PrincipalDependency
from api.schemas.chat import (
    ChatError,
    ChatRequest,
    ChatResult,
)
from api.services.runs import _SSE, RunService


def router_for(
    service: RunService, identity: PrincipalDependency, *, authenticated: bool
) -> APIRouter:
    router = APIRouter()
    statuses = (408, 413, 503, 401, 403) if authenticated else (408, 413, 503)
    common_responses: dict[int | str, dict[str, Any]] = {
        status: {"model": ChatError} for status in statuses
    }

    @router.post(
        "/v1/chat",
        response_model=ChatResult,
        response_model_exclude_unset=True,
        responses={
            **dict.fromkeys((409, 422, 500, 504), {"model": ChatError}),
            **common_responses,
        },
    )
    async def chat(
        body: ChatRequest,
        principal: Annotated[TenantPrincipal | None, Depends(identity)],
        events: Literal["activity"] | None = None,
    ) -> ChatResult | JSONResponse:
        return await service.execute_chat(body, events, principal, uuid4().hex)

    @router.post(
        "/v1/chat/stream",
        response_class=_SSE,
        responses={422: {"model": ChatError}, **common_responses},
    )
    async def chat_stream(
        body: ChatRequest,
        principal: Annotated[TenantPrincipal | None, Depends(identity)],
        events: Literal["activity"] | None = None,
    ) -> StreamingResponse:
        return service.stream_run(
            body.run_input(),
            uuid4().hex,
            principal,
            activity=events == "activity",
            session_id=body.session_id,
            planning=body.mode == "plan_only",
            continuing=body.mode == "continue",
        )

    return router
