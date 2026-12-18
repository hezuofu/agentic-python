from __future__ import annotations

import json
import math
import re
from collections.abc import AsyncIterator, Callable, Collection, Mapping
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, TypeVar
from urllib.parse import urlsplit
from uuid import uuid4

from ..agent import Message

if TYPE_CHECKING:
    import httpx
    from a2a import types
    from google.protobuf.message import Message as ProtoMessage

    from ..tools import FunctionTool

_T = TypeVar("_T", bound="ProtoMessage")
_REQUEST_LIMIT = 64 * 1024
_RESPONSE_LIMIT = 1024 * 1024


class A2AProtocolError(RuntimeError):
    """An A2A operation failed without exposing peer-controlled error text."""

    def __init__(self, message: str, *, rpc_code: int | None = None):
        super().__init__(message)
        self.rpc_code = rpc_code


def _origin(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"https", "http"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError("A2A URL must be HTTP(S) without credentials or a fragment")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("A2A requires HTTPS outside loopback")
    return parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def _identifier(value: str) -> str:
    if not value.strip():
        raise ValueError("A2A identifier must not be blank")
    return value


def _parse(data: Any, target: _T) -> _T:
    from google.protobuf.json_format import ParseDict, ParseError

    if not isinstance(data, dict):
        raise A2AProtocolError("Invalid A2A response object")
    try:
        return ParseDict(data, target, max_recursion_depth=32)
    except (ParseError, RecursionError, TypeError, ValueError):
        raise A2AProtocolError("Invalid A2A response schema") from None


def _envelope(data: Any, request_id: str) -> Any:
    if (
        not isinstance(data, dict)
        or data.get("id") != request_id
        or data.get("jsonrpc") != "2.0"
        or ("result" in data) == ("error" in data)
    ):
        raise A2AProtocolError("Invalid A2A JSON-RPC envelope")
    if "error" in data:
        error = data["error"]
        code = error.get("code") if isinstance(error, dict) else None
        if type(code) is not int:
            raise A2AProtocolError("Invalid A2A JSON-RPC error")
        raise A2AProtocolError("A2A peer returned an RPC error", rpc_code=code)
    return data["result"]


def _request(method: str, params: ProtoMessage) -> tuple[str, bytes]:
    from google.protobuf.json_format import MessageToDict

    request_id = uuid4().hex
    body = json.dumps(
        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": MessageToDict(params)},
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    if len(body) > _REQUEST_LIMIT:
        raise ValueError("A2A request exceeds 64 KiB")
    return request_id, body


def _decode(data: bytes | str) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        raise A2AProtocolError("Invalid A2A JSON response") from None


def _validate_card(
    card: types.AgentCard,
    rpc_url: str,
    verify_card: Callable[[types.AgentCard], None] | None,
) -> None:
    if (
        not card.name
        or any(ext.required for ext in card.capabilities.extensions)
        or not any(
            interface.protocol_binding == "JSONRPC"
            and re.fullmatch(r"1\.0(?:\.\d+)?", interface.protocol_version)
            and interface.url == rpc_url
            and not interface.tenant
            for interface in card.supported_interfaces
        )
    ):
        raise A2AProtocolError("Card does not offer the approved A2A 1.0 JSON-RPC endpoint")
    if verify_card is not None:
        try:
            verify_card(card)
        except Exception:
            raise A2AProtocolError("A2A card signature verification failed") from None


async def _fetch_json(http: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> Any:
    import httpx
    from anyio import fail_after

    try:
        with fail_after(http.timeout.read):
            async with http.stream(method, url, **kwargs) as response:
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise A2AProtocolError("Unexpected A2A content encoding")
                data = bytearray()
                async for chunk in response.aiter_raw():
                    if len(data) + len(chunk) > _RESPONSE_LIMIT:
                        raise A2AProtocolError("A2A response exceeds 1 MiB")
                    data.extend(chunk)
    except (httpx.HTTPError, TimeoutError):
        raise A2AProtocolError("A2A HTTP request failed") from None
    return _decode(bytes(data))


class A2AClient:
    """A connected A2A 1.0 client. Construct it with connect_a2a()."""

    def __init__(self, http, sdk, url, card, verifier, callbacks):
        self._http, self._sdk, self._url = http, sdk, url
        self._card, self._verifier, self._callbacks = card, verifier, callbacks

    @property
    def card(self) -> types.AgentCard:
        card = self._sdk.AgentCard()
        card.CopyFrom(self._card)
        return card

    def as_agent(self, name: str) -> A2AV1Agent:
        return A2AV1Agent(name, self)

    async def _rpc_result(self, method: str, params: ProtoMessage) -> Any:
        request_id, data = _request(method, params)
        return _envelope(await _fetch_json(self._http, "POST", self._url, content=data), request_id)

    async def _rpc(self, method: str, params: ProtoMessage, target: _T) -> _T:
        return _parse(await self._rpc_result(method, params), target)

    def _message(self, text, *, context_id, task_id, return_immediately):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("A2A message requires nonblank text")
        if len(text) > _REQUEST_LIMIT:
            raise ValueError("A2A request exceeds 64 KiB")
        if task_id is not None and context_id is None:
            raise ValueError("Continuing an A2A task requires its context ID")
        sdk = self._sdk
        message = sdk.Message(
            message_id=uuid4().hex, role=sdk.Role.ROLE_USER, parts=[sdk.Part(text=text)]
        )
        if context_id is not None:
            message.context_id = _identifier(context_id)
        if task_id is not None:
            message.task_id = _identifier(task_id)
        configuration = sdk.SendMessageConfiguration(return_immediately=return_immediately)
        return sdk.SendMessageRequest(message=message, configuration=configuration)

    async def send_message(
        self,
        text: str,
        *,
        context_id: str | None = None,
        task_id: str | None = None,
        return_immediately: bool = False,
    ) -> types.Message | types.Task:
        request = self._message(
            text, context_id=context_id, task_id=task_id, return_immediately=return_immediately
        )
        response = await self._rpc("SendMessage", request, self._sdk.SendMessageResponse())
        kind = response.WhichOneof("payload")
        if kind == "task":
            return self._task(response.task, task_id, context_id)
        if kind == "message" and response.message.message_id and response.message.parts:
            if (task_id is None or response.message.task_id == task_id) and (
                context_id is None or response.message.context_id == context_id
            ):
                return response.message
        raise A2AProtocolError("Invalid or mismatched A2A message result")

    @staticmethod
    def _task(task, task_id=None, context_id=None):
        if (
            not task.id
            or not task.context_id
            or not task.status.state
            or (task_id is not None and task.id != task_id)
            or (context_id is not None and task.context_id != context_id)
        ):
            raise A2AProtocolError("Invalid or mismatched A2A task")
        return task

    async def get_task(self, task_id: str, *, context_id: str | None = None) -> types.Task:
        sdk = self._sdk
        result = await self._rpc("GetTask", sdk.GetTaskRequest(id=_identifier(task_id)), sdk.Task())
        return self._task(result, task_id, context_id)

    async def list_tasks(self, request: types.ListTasksRequest) -> types.ListTasksResponse:
        result = await self._rpc("ListTasks", request, self._sdk.ListTasksResponse())
        for task in result.tasks:
            self._task(task, context_id=request.context_id or None)
        return result

    async def cancel_task(self, task_id: str) -> types.Task:
        sdk = self._sdk
        result = await self._rpc(
            "CancelTask", sdk.CancelTaskRequest(id=_identifier(task_id)), sdk.Task()
        )
        return self._task(result, task_id)

    async def _stream(self, method, params, *, task_id=None, context_id=None):
        import httpx
        from httpx_sse import SSEError, aconnect_sse

        if not self._card.capabilities.streaming:
            raise A2AProtocolError("A2A peer does not advertise streaming")
        request_id, body = _request(method, params)
        received = False
        try:
            async with aconnect_sse(self._http, "POST", self._url, content=body) as source:
                source.response.raise_for_status()
                async for event in source.aiter_sse():
                    if len(event.data.encode()) > _RESPONSE_LIMIT:
                        raise A2AProtocolError("A2A stream event exceeds 1 MiB")
                    data = _envelope(_decode(event.data), request_id)
                    response = _parse(data, self._sdk.StreamResponse())
                    kind = response.WhichOneof("payload")
                    if kind == "task":
                        self._task(response.task, task_id, context_id)
                        task_id, context_id = response.task.id, response.task.context_id
                    elif kind not in {"message", "status_update", "artifact_update"}:
                        raise A2AProtocolError("Invalid A2A stream event")
                    else:
                        item = getattr(response, kind)
                        if (task_id is not None and item.task_id != task_id) or (
                            context_id is not None and item.context_id != context_id
                        ):
                            raise A2AProtocolError("Mismatched A2A stream event")
                        if kind != "message":
                            if not item.task_id or not item.context_id:
                                raise A2AProtocolError(
                                    "A2A task update omitted its task or context ID"
                                )
                            task_id, context_id = item.task_id, item.context_id
                        elif not item.message_id or not item.parts:
                            raise A2AProtocolError("Invalid A2A stream message")
                    received = True
                    yield response
        except (httpx.HTTPError, SSEError):
            raise A2AProtocolError("A2A HTTP stream failed") from None
        if not received:
            raise A2AProtocolError("A2A stream ended without any result")

    def subscribe_to_task(
        self,
        task_id: str,
        *,
        context_id: str | None = None,
    ) -> AsyncIterator[types.StreamResponse]:
        request = self._sdk.SubscribeToTaskRequest(id=_identifier(task_id))
        return self._stream("SubscribeToTask", request, task_id=task_id, context_id=context_id)

    def send_streaming_message(
        self,
        text: str,
        *,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> AsyncIterator[types.StreamResponse]:
        request = self._message(
            text, context_id=context_id, task_id=task_id, return_immediately=False
        )
        return self._stream("SendStreamingMessage", request, task_id=task_id, context_id=context_id)

    async def create_push_config(
        self,
        config: types.TaskPushNotificationConfig,
    ) -> types.TaskPushNotificationConfig:
        if config.url not in self._callbacks:
            raise PermissionError("A2A callback URL is not allowed")
        if not self._card.capabilities.push_notifications:
            raise A2AProtocolError("A2A peer does not advertise push notifications")
        _identifier(config.task_id)
        result = await self._rpc(
            "CreateTaskPushNotificationConfig", config, self._sdk.TaskPushNotificationConfig()
        )
        return self._check_push_config(result, config.task_id, config.id or None, config.url)

    @staticmethod
    def _check_push_config(config, task_id, config_id=None, url=None):
        if (
            config.task_id != task_id
            or not config.id
            or (config_id is not None and config.id != config_id)
            or (url is not None and config.url != url)
        ):
            raise A2AProtocolError("Invalid or mismatched A2A push configuration")
        return config

    async def get_push_config(
        self, task_id: str, config_id: str
    ) -> types.TaskPushNotificationConfig:
        sdk = self._sdk
        request = sdk.GetTaskPushNotificationConfigRequest(
            task_id=_identifier(task_id), id=_identifier(config_id)
        )
        result = await self._rpc(
            "GetTaskPushNotificationConfig", request, sdk.TaskPushNotificationConfig()
        )
        return self._check_push_config(result, task_id, config_id)

    async def list_push_configs(
        self,
        request: types.ListTaskPushNotificationConfigsRequest,
    ) -> types.ListTaskPushNotificationConfigsResponse:
        _identifier(request.task_id)
        result = await self._rpc(
            "ListTaskPushNotificationConfigs",
            request,
            self._sdk.ListTaskPushNotificationConfigsResponse(),
        )
        for config in result.configs:
            self._check_push_config(config, request.task_id)
        return result

    async def delete_push_config(self, task_id: str, config_id: str) -> None:
        request = self._sdk.DeleteTaskPushNotificationConfigRequest(
            task_id=_identifier(task_id), id=_identifier(config_id)
        )
        result = await self._rpc_result("DeleteTaskPushNotificationConfig", request)
        if result is not None and result != {}:
            raise A2AProtocolError("Invalid A2A push deletion response")

    async def get_extended_card(self) -> types.AgentCard:
        sdk = self._sdk
        if not self._card.capabilities.extended_agent_card:
            raise A2AProtocolError("A2A peer does not advertise an extended card")
        card = await self._rpc(
            "GetExtendedAgentCard", sdk.GetExtendedAgentCardRequest(), sdk.AgentCard()
        )
        _validate_card(card, self._url, self._verifier)
        return card


class A2AV1Agent:
    """Expose only text delegation to the existing A2A tool provider."""

    def __init__(self, name: str, client: A2AClient):
        self.name, self._client = _identifier(name), client

    @property
    def card(self) -> types.AgentCard:
        return self._client.card

    def to_function_tool(self) -> FunctionTool:
        from . import A2ARegistry, A2AToolProvider

        return A2AToolProvider(A2ARegistry().register(self)).tool(self.name)

    async def invoke(
        self,
        message: str | Message,
        *,
        context_id: str | None = None,
        task_id: str | None = None,
    ) -> dict[str, Any]:
        from google.protobuf.json_format import MessageToDict

        text = message.content if isinstance(message, Message) else message
        result = await self._client.send_message(text, context_id=context_id, task_id=task_id)
        return MessageToDict(result)


@asynccontextmanager
async def connect_a2a(
    rpc_url: str,
    *,
    card_url: str | None = None,
    headers: Mapping[str, str] | None = None,
    verify_card: Callable[[types.AgentCard], None] | None = None,
    allowed_callbacks: Collection[str] = (),
    timeout: float = 30,
) -> AsyncIterator[A2AClient]:
    """Discover a card without RPC credentials and connect to one approved JSON-RPC URL."""
    origin = _origin(rpc_url)
    if card_url is None:
        parsed = urlsplit(rpc_url)
        card_url = f"{parsed.scheme}://{parsed.netloc}/.well-known/agent-card.json"
    if _origin(card_url) != origin:
        raise ValueError("A2A card and RPC URL must share an origin")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("A2A timeout must be finite and positive")
    if isinstance(allowed_callbacks, str):
        raise TypeError("allowed_callbacks must be a collection of configured URLs")
    callbacks = frozenset(allowed_callbacks)
    for callback in callbacks:
        if _origin(callback)[0] != "https":
            raise ValueError("A2A callbacks must use HTTPS")

    try:
        import httpx
        from a2a import types
    except ImportError as exc:
        raise ImportError("A2A 1.0 requires agentic-framework[a2a]") from exc

    base_headers = {"A2A-Version": "1.0", "Accept-Encoding": "identity"}
    async with httpx.AsyncClient(
        timeout=timeout,
        headers=base_headers,
        trust_env=False,
    ) as card_http:
        card = _parse(await _fetch_json(card_http, "GET", card_url), types.AgentCard())
    _validate_card(card, rpc_url, verify_card)
    reserved = {
        "host",
        "a2a-version",
        "accept-encoding",
        "accept",
        "content-type",
        "content-length",
    }
    rpc_headers = {k: v for k, v in (headers or {}).items() if k.lower() not in reserved}
    rpc_headers.update(base_headers, **{"Content-Type": "application/json"})
    async with httpx.AsyncClient(timeout=timeout, headers=rpc_headers, trust_env=False) as rpc:
        yield A2AClient(rpc, types, rpc_url, card, verify_card, callbacks)
