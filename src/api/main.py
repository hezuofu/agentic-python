from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, nullcontext
from functools import partial
from typing import Annotated
from uuid import uuid4

from anyio import CancelScope, create_task_group, current_time, fail_after
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator
from starlette.types import Receive, Scope, Send

from agentic import (
    Agent,
    AgentRuntime,
    ContextBudget,
    ContextBudgetExceeded,
    ModelTextDelta,
    RawResponsesStreamEvent,
    RunResult,
    RuntimeComponents,
)
from agentic.memory import MemoryPlugin, SQLiteLongTermMemory
from agentic.models import ChatCompletionsHTTPModel
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope

from .auth import Authenticator, valid_bearer
from .limits import ChatAdmissionMiddleware, ChatLimits

logger = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input: str = Field(min_length=1, max_length=16_000)

    @field_validator("input")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("input must not be blank")
        return value


class ChatResult(BaseModel):
    run_id: str
    output: JsonValue
    usage: dict[str, int]


class ChatError(BaseModel):
    code: str
    run_id: str | None = None


class _ApprovalUnsupported(RuntimeError):
    pass


class _ChatAccessError(Exception):
    def __init__(self, status: int):
        self.status = status


class _SSE(StreamingResponse):
    media_type = "text/event-stream"

    def __init__(self, events: AsyncGenerator[str, None], status_code: int = 200):
        self._events = events
        super().__init__(
            events,
            status_code=status_code,
            headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Watch for disconnects even when an upstream model is not sending events.
        async with create_task_group() as tasks:

            async def transmit() -> None:
                try:
                    await self.stream_response(send)
                except OSError:
                    pass  # The peer disconnected during a send.
                finally:
                    with CancelScope(shield=True):
                        await self._events.aclose()
                    tasks.cancel_scope.cancel()

            tasks.start_soon(transmit)
            await self.listen_for_disconnect(receive)
            tasks.cancel_scope.cancel()


def _result(result: RunResult, run_id: str) -> ChatResult:
    if result.state is not None and result.state.paused:
        raise _ApprovalUnsupported
    output = result.final_output
    if isinstance(output, BaseModel):
        output = output.model_dump(mode="json")
    return ChatResult(run_id=run_id, output=output, usage=result.usage)


def _error(exc: Exception, run_id: str) -> tuple[int, ChatError]:
    if isinstance(exc, TenantAccessDenied):
        return 403, ChatError(code="forbidden", run_id=run_id)
    if isinstance(exc, _ApprovalUnsupported):
        return 409, ChatError(code="approval_unsupported", run_id=run_id)
    if isinstance(exc, ContextBudgetExceeded):
        return 422, ChatError(code="context_budget_exceeded", run_id=run_id)
    if isinstance(exc, TimeoutError | asyncio.TimeoutError):
        return 504, ChatError(code="run_timeout", run_id=run_id)
    logger.warning("Chat run %s failed (%s)", run_id, type(exc).__name__)
    return 500, ChatError(code="run_failed", run_id=run_id)


def _frame(event: str, data: BaseModel | dict[str, object]) -> str:
    payload = data.model_dump_json() if isinstance(data, BaseModel) else json.dumps(data)
    return f"event: {event}\ndata: {payload}\n\n"


def _context_budget_from_env() -> ContextBudget | None:
    max_name = "AGENTIC_CONTEXT_MAX_TOKENS"
    reserve_name = "AGENTIC_CONTEXT_RESERVE_OUTPUT_TOKENS"
    maximum = os.getenv(max_name, "").strip()
    reserve = os.getenv(reserve_name, "").strip()
    if not maximum:
        if reserve:
            raise ValueError(f"{reserve_name} requires {max_name}")
        return None
    try:
        return ContextBudget(max_tokens=int(maximum), reserve_output_tokens=int(reserve or "0"))
    except ValueError:
        raise ValueError(
            f"{max_name} must be a positive integer and {reserve_name} a non-negative "
            "integer smaller than the maximum"
        ) from None


def _default_runtime(context_budget: ContextBudget | None) -> AgentRuntime:
    db_path = os.getenv("AGENTIC_MEMORY_DB_PATH", "").strip()
    plugins = [MemoryPlugin(SQLiteLongTermMemory(db_path))] if db_path else []
    return AgentRuntime(
        Agent("chat", model=ChatCompletionsHTTPModel.from_env()),
        plugins=plugins,
        components=RuntimeComponents(context_budget=context_budget),
    )


def create_app(
    runtime_factory: Callable[[], AgentRuntime] | None = None,
    *,
    authenticate: Authenticator | None = None,
    tenant_agent: str = "chat",
    tenant_runtime_factory: Callable[[TenantPrincipal], AgentRuntime] | None = None,
    limits: ChatLimits | None = None,
) -> FastAPI:
    """Create the stateless HTTP service. A factory must return a fresh runtime per request."""
    if authenticate is None and tenant_runtime_factory is not None:
        raise ValueError("A tenant runtime factory requires authentication")
    if tenant_runtime_factory is not None and runtime_factory is not None:
        raise ValueError("Configure only one runtime factory")
    if authenticate is not None and (not callable(authenticate) or not tenant_agent.strip()):
        raise ValueError("Configure an authenticator and an entry agent")
    factory = runtime_factory
    if factory is None and tenant_runtime_factory is None:
        factory = partial(_default_runtime, _context_budget_from_env())
    app = FastAPI(title="Agentic Chat")
    limits = ChatLimits.from_env() if limits is None else limits
    app.add_middleware(ChatAdmissionMiddleware, limits=limits)
    admission_responses = dict.fromkeys((408, 413, 503), {"model": ChatError})

    async def anonymous() -> TenantPrincipal | None:
        return None

    async def authenticated(
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> TenantPrincipal:
        assert authenticate is not None
        if (
            len(request.headers.getlist("authorization")) != 1
            or credentials is None
            or not valid_bearer(credentials.credentials)
        ):
            raise _ChatAccessError(401)
        try:
            with fail_after(limits.run_timeout):
                principal = authenticate(credentials.credentials)
                if inspect.isawaitable(principal):
                    principal = await principal
            if principal is not None and not isinstance(principal, TenantPrincipal):
                raise TypeError("Authenticator must return a TenantPrincipal or None")
        except Exception as exc:
            logger.warning("Chat authentication failed (%s)", type(exc).__name__)
            raise _ChatAccessError(503) from None
        if principal is None:
            raise _ChatAccessError(401)
        if tenant_agent not in principal.agents:
            raise _ChatAccessError(403)
        return principal

    identity = Depends(authenticated if authenticate is not None else anonymous)
    access_responses = (
        dict.fromkeys((401, 403, 503), {"model": ChatError}) if authenticate is not None else {}
    )

    @asynccontextmanager
    async def open_runtime(principal: TenantPrincipal | None):
        with tenant_scope(principal) if principal is not None else nullcontext():
            if tenant_runtime_factory is None:
                assert factory is not None
                runtime = factory()
            else:
                assert principal is not None
                runtime = tenant_runtime_factory(principal)
            try:
                if principal is not None and runtime.agent.name != tenant_agent:
                    raise ValueError("Runtime factory returned the wrong entry agent")
                yield runtime
            finally:
                with CancelScope(shield=True):
                    await runtime.aclose()

    @app.exception_handler(_ChatAccessError)
    async def access_error(request: Request, exc: _ChatAccessError) -> JSONResponse:
        status = exc.status
        code = {401: "unauthorized", 403: "forbidden", 503: "auth_unavailable"}[status]
        headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
        return JSONResponse({"code": code}, status_code=status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"code": "invalid_request"}, status_code=422)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/v1/chat",
        response_model=ChatResult,
        responses={
            **dict.fromkeys((409, 422, 500, 504), {"model": ChatError}),
            **admission_responses,
            **access_responses,
        },
    )
    async def chat(
        body: ChatRequest, principal: TenantPrincipal | None = identity
    ) -> ChatResult | JSONResponse:
        run_id = uuid4().hex
        try:
            with fail_after(limits.run_timeout):
                async with open_runtime(principal) as runtime:
                    return _result(await runtime.run(body.input, run_id=run_id), run_id)
        except Exception as exc:
            status, error = _error(exc, run_id)
            return JSONResponse(error.model_dump(), status_code=status)

    @app.post(
        "/v1/chat/stream",
        response_class=_SSE,
        responses={422: {"model": ChatError}, **admission_responses, **access_responses},
    )
    async def chat_stream(
        body: ChatRequest, principal: TenantPrincipal | None = identity
    ) -> StreamingResponse:
        run_id = uuid4().hex

        async def events() -> AsyncGenerator[str, None]:
            deadline = current_time() + limits.run_timeout
            try:
                async with open_runtime(principal) as runtime:
                    run = runtime.run_streamed(body.input, run_id=run_id)
                    try:
                        stream = run.stream_events()
                        while True:
                            try:
                                with fail_after(deadline - current_time()):
                                    event = await anext(stream)
                            except StopAsyncIteration:
                                break
                            if isinstance(event, RawResponsesStreamEvent) and isinstance(
                                event.data, ModelTextDelta
                            ):
                                yield _frame(
                                    "delta",
                                    {"run_id": run_id, "turn": event.turn, "text": event.data.text},
                                )
                    finally:
                        with CancelScope(shield=True):
                            await run.aclose()
                    if run.final is None:
                        raise RuntimeError("Stream completed without a result")
                    result = _result(run.final, run_id)
                yield _frame("completed", result)
            except Exception as exc:
                _, error = _error(exc, run_id)
                yield _frame("error", error)

        return _SSE(events())

    return app
