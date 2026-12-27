import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated

from anyio import fail_after
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agentic.tenancy import TenantPrincipal
from api.auth import Authenticator, valid_bearer
from api.errors import _ChatAccessError
from api.limits import ChatLimits

logger = logging.getLogger(__name__)
_bearer = HTTPBearer(auto_error=False)
PrincipalDependency = Callable[..., Awaitable[TenantPrincipal | None]]


def operator_dependency(
    identity: PrincipalDependency, owner: tuple[str, str]
) -> PrincipalDependency:
    async def operator(principal: Annotated[TenantPrincipal, Depends(identity)]) -> TenantPrincipal:
        if (principal.tenant_id, principal.subject) != owner:
            raise _ChatAccessError(403)
        return principal

    return operator


def principal_dependency(
    authenticate: Authenticator | None, tenant_agent: str, limits: ChatLimits
) -> PrincipalDependency:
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

    return authenticated if authenticate is not None else anonymous
