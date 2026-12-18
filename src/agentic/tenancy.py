"""Request-local tenant identity and deny-by-default agent authorization."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from hashlib import sha256
from types import MappingProxyType

from .memory import Session


class TenantAccessDenied(PermissionError):
    """The authenticated caller is not authorized for this operation."""


def _name(value: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Expected a non-empty identifier of at most 256 characters")


@dataclass(frozen=True, slots=True)
class TenantPrincipal:
    tenant_id: str
    subject: str
    agents: Mapping[str, frozenset[str]] = field(default_factory=dict)
    review_approvals: bool = False

    def __post_init__(self) -> None:
        _name(self.tenant_id)
        _name(self.subject)
        if type(self.review_approvals) is not bool:
            raise TypeError("review_approvals must be a bool")
        grants = {}
        for agent, tools in self.agents.items():
            _name(agent)
            if isinstance(tools, str):
                raise TypeError("Tool grants must be a collection of tool names")
            grants[agent] = frozenset(tools)
            for tool in grants[agent]:
                _name(tool)
        object.__setattr__(self, "agents", MappingProxyType(grants))


_principal: ContextVar[TenantPrincipal | None] = ContextVar("tenant_principal", default=None)
_reviewer: ContextVar[TenantPrincipal | None] = ContextVar("tenant_reviewer", default=None)


def current_principal() -> TenantPrincipal | None:
    return _principal.get()


@contextmanager
def tenant_scope(principal: TenantPrincipal) -> Iterator[None]:
    """Bind a server-authenticated principal for the lifetime of a run."""
    if not isinstance(principal, TenantPrincipal):
        raise TypeError("Expected a TenantPrincipal")
    active = current_principal()
    if active is not None and active is not principal:
        raise TenantAccessDenied("Cannot replace the active principal")
    token = _principal.set(principal)
    try:
        yield
    finally:
        _principal.reset(token)


def _check_agent(name: str) -> None:
    principal = current_principal()
    if principal is not None and name not in principal.agents:
        raise TenantAccessDenied("Agent access denied")


def _tool_allowed(agent: str, tool: str) -> bool:
    principal = current_principal()
    return principal is None or tool in principal.agents.get(agent, ())


def _check_review() -> None:
    principal = current_principal()
    if principal is None or principal.review_approvals:
        return
    reviewer = _reviewer.get()
    if (
        reviewer is None
        or reviewer.tenant_id != principal.tenant_id
        or not reviewer.review_approvals
    ):
        raise TenantAccessDenied("Approval review denied")


def _tenant_id() -> str | None:
    principal = current_principal()
    return principal.tenant_id if principal is not None else None


_KEY_PREFIX = "agentic-tenant:"


def _resource_key(resource: str, key: str) -> str:
    if not isinstance(key, str) or not key.strip():
        raise ValueError("A non-empty resource identifier is required")
    if key.startswith(_KEY_PREFIX):
        raise ValueError("Resource identifier uses a reserved prefix")
    tenant = _tenant_id()
    if tenant is None:
        return key
    payload = json.dumps([tenant, resource, key]).encode("ascii")
    return _KEY_PREFIX + sha256(payload).hexdigest()


class TenantSession:
    """Wrap a trusted Session factory that stores by the supplied session ID."""

    def __init__(self, session_id: str, factory: Callable[[str], Session]):
        _name(session_id)
        self._owner = _tenant_id()
        if self._owner is None:
            raise TenantAccessDenied("An authenticated tenant is required")
        self.session_id = _resource_key("session", session_id)
        self._session = factory(self.session_id)
        if self._session.session_id != self.session_id:
            raise ValueError("Session factory did not use the provided session ID")
        self.session_settings = getattr(self._session, "session_settings", None)

    def _check(self) -> None:
        if self._owner != _tenant_id():
            raise TenantAccessDenied("Session access denied")

    async def get_items(self, limit=None):
        self._check()
        return await self._session.get_items(limit)

    async def add_items(self, items):
        self._check()
        await self._session.add_items(items)

    async def pop_item(self):
        self._check()
        return await self._session.pop_item()

    async def clear_session(self):
        self._check()
        await self._session.clear_session()

    async def aclose(self):
        close = getattr(self._session, "aclose", None) or getattr(self._session, "close", None)
        if close is not None:
            result = close()
            if inspect.isawaitable(result):
                await result
