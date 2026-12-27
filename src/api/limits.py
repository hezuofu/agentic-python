from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass

from anyio import create_task_group, fail_after
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CHAT_PATHS = frozenset({"/v1/chat", "/v1/chat/stream"})
APPROVAL_PATH = "/v1/runs/{run_id}/approval"
RUN_PATH = "/v1/runs/{run_id}"
_RUN_READ = re.compile(r"/v1/runs/[^/]+(?:/approval)?/?")
_RUN_WRITE = re.compile(r"/v1/runs/[^/]+/approval(?:/stream)?/?")
_RUN_CONTROL = re.compile(r"/v1/runs/[^/]+/(?:steer|stop)/?")
_KNOWLEDGE_CONTENT = re.compile(r"/v1/knowledge/documents/[^/]+/content")


class _BodyTooLarge(Exception):
    pass


@dataclass(frozen=True, slots=True)
class ChatLimits:
    max_body_bytes: int = 131_072
    max_in_flight: int = 64
    body_timeout: float = 15.0
    run_timeout: float = 120.0
    max_knowledge_body_bytes: int = 2_700_000

    def __post_init__(self) -> None:
        for value in (self.max_body_bytes, self.max_in_flight, self.max_knowledge_body_bytes):
            if type(value) is not int or value < 1:
                raise ValueError("HTTP capacity limits must be positive integers")
        for value in (self.body_timeout, self.run_timeout):
            if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
                raise ValueError("HTTP timeouts must be finite positive seconds")

    @classmethod
    def from_env(cls) -> ChatLimits:
        defaults = cls()
        values = {}
        for field in cls.__dataclass_fields__:
            name = f"AGENTIC_HTTP_{field.upper()}"
            raw = os.getenv(name, "").strip()
            if not raw:
                continue
            try:
                values[field] = type(getattr(defaults, field))(raw)
                cls(**{field: values[field]})
            except (ValueError, OverflowError):
                raise ValueError(f"Invalid {name}") from None
        return cls(**values)


class ChatAdmissionMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        limits: ChatLimits,
        *,
        approvals: bool = False,
        workspace: bool = False,
        controls: bool = False,
        knowledge: bool = False,
        schedules: bool = False,
    ) -> None:
        self.app = app
        self.limits = limits
        self.in_flight = 0
        self.approvals = approvals
        self.workspace = workspace
        self.controls = controls
        self.knowledge = knowledge
        self.schedules = schedules

    def _body_limit(self, method: str, path: str) -> int:
        path = path.rstrip("/")
        if self.knowledge and (
            (
                method == "POST"
                and path in {"/v1/knowledge/documents", "/v1/knowledge/documents/upload"}
            )
            or (method == "PUT" and _KNOWLEDGE_CONTENT.fullmatch(path))
        ):
            return self.limits.max_knowledge_body_bytes
        return self.limits.max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, root = scope["path"], scope.get("root_path", "").rstrip("/")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        method = scope["method"]
        chat = method == "POST" and path in CHAT_PATHS
        approval = self.approvals and (
            (method == "GET" and _RUN_READ.fullmatch(path))
            or (method == "POST" and _RUN_WRITE.fullmatch(path))
        )
        workspace = self.workspace and path.startswith(("/v1/projects", "/v1/sessions/"))
        control = self.controls and method == "POST" and _RUN_CONTROL.fullmatch(path)
        task = self.controls and (path == "/v1/tasks" or path.startswith("/v1/tasks/"))
        artifact = self.controls and method == "GET" and "/artifacts" in path
        knowledge = self.knowledge and (
            path == "/v1/knowledge" or path.startswith("/v1/knowledge/")
        )
        schedules = self.schedules and (
            path == "/v1/schedules" or path.startswith("/v1/schedules/")
        )
        if not any((chat, approval, workspace, control, task, artifact, knowledge, schedules)):
            await self.app(scope, receive, send)
            return
        if self.in_flight >= self.limits.max_in_flight + (4 if control else 0):
            response = JSONResponse({"code": "overloaded"}, 503, headers={"Retry-After": "1"})
            await response(scope, receive, send)
            return
        self.in_flight += 1
        try:
            if method in ("GET", "DELETE"):
                await self.app(scope, receive, send)
            else:
                await self._handle(
                    scope,
                    receive,
                    send,
                    max_body_bytes=self._body_limit(method, path),
                    streaming=path.rstrip("/").endswith("/stream"),
                )
        finally:
            self.in_flight -= 1

    async def _handle(
        self, scope: Scope, receive: Receive, send: Send, *, max_body_bytes: int, streaming: bool
    ) -> None:
        body = bytearray()
        try:
            with fail_after(self.limits.body_timeout):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    if len(body) + len(chunk) > max_body_bytes:
                        raise _BodyTooLarge
                    body.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except _BodyTooLarge:
            await JSONResponse({"code": "body_too_large"}, 413)(scope, receive, send)
            return
        except TimeoutError:
            await JSONResponse({"code": "body_timeout"}, 408)(scope, receive, send)
            return

        buffered: Message | None = {"type": "http.request", "body": bytes(body)}
        del body

        async def replay() -> Message:
            nonlocal buffered
            if buffered is None:
                return await receive()
            message, buffered = buffered, None
            return message

        if streaming:
            await self.app(scope, replay, send)
            return

        async with create_task_group() as tasks:

            async def watch_disconnect() -> None:
                while (await receive())["type"] != "http.disconnect":
                    pass
                tasks.cancel_scope.cancel()

            tasks.start_soon(watch_disconnect)
            try:
                await self.app(scope, replay, send)
            finally:
                tasks.cancel_scope.cancel()
