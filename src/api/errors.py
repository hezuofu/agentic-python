from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agentic import (
    ContextBudgetExceeded,
)
from agentic.checkpoints import RunCheckpointError
from agentic.control import RunStopped
from agentic.governance import ApprovalRejected
from agentic.tenancy import TenantAccessDenied
from api.schemas.chat import (
    ChatError,
)
from api.services.capabilities import CapabilityError
from api.services.workspace import WorkspaceError
from api.services.workspace_files import FilesError

logger = logging.getLogger(__name__)


class _ApprovalUnsupported(RuntimeError):
    pass


class ModelUnavailable(ValueError):
    """The requested model is not configured for this server."""


class _ChatAccessError(Exception):
    def __init__(self, status: int):
        self.status = status


def _error(exc: Exception, run_id: str) -> tuple[int, ChatError]:
    if isinstance(exc, RunStopped):
        return 409, ChatError(code="run_stopped", run_id=run_id)
    if isinstance(exc, WorkspaceError):
        return exc.status, ChatError(code=exc.code, run_id=run_id)
    if isinstance(exc, TenantAccessDenied):
        return 403, ChatError(code="forbidden", run_id=run_id)
    if isinstance(exc, _ApprovalUnsupported):
        return 409, ChatError(code="approval_unsupported", run_id=run_id)
    if isinstance(exc, ApprovalRejected):
        return 409, ChatError(code="approval_rejected", run_id=run_id)
    if isinstance(exc, RunCheckpointError):
        return 409, ChatError(code="checkpoint_conflict", run_id=run_id)
    if isinstance(exc, ContextBudgetExceeded):
        return 422, ChatError(code="context_budget_exceeded", run_id=run_id)
    if isinstance(exc, ModelUnavailable):
        return 422, ChatError(code="model_unavailable", run_id=run_id)
    if isinstance(exc, TimeoutError | asyncio.TimeoutError):
        return 504, ChatError(code="run_timeout", run_id=run_id)
    logger.warning("Chat run %s failed (%s)", run_id, type(exc).__name__)
    return 500, ChatError(code="run_failed", run_id=run_id)


def _approval_response(run_id: str, code: str, status: int) -> JSONResponse:
    return JSONResponse(
        {"run_id": run_id, "code": code}, status_code=status, headers={"Cache-Control": "no-store"}
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(WorkspaceError)
    async def workspace_error(request: Request, exc: WorkspaceError) -> JSONResponse:
        return JSONResponse({"code": exc.code}, exc.status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(CapabilityError)
    async def capability_error(request: Request, exc: CapabilityError) -> JSONResponse:
        return JSONResponse({"code": exc.code}, exc.status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(FilesError)
    async def files_error(request: Request, exc: FilesError) -> JSONResponse:
        return JSONResponse({"code": exc.code}, exc.status, headers={"Cache-Control": "no-store"})

    @app.exception_handler(_ChatAccessError)
    async def access_error(request: Request, exc: _ChatAccessError) -> JSONResponse:
        status = exc.status
        code = {401: "unauthorized", 403: "forbidden", 503: "auth_unavailable"}[status]
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return JSONResponse({"code": code}, status_code=status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"code": "invalid_request"}, status_code=422)
