"""Bearer authentication adapters for the optional HTTP service."""

from collections.abc import Awaitable, Callable, Mapping
from hashlib import sha256
from re import fullmatch

from agentic.tenancy import TenantPrincipal

Authenticator = Callable[[str], TenantPrincipal | None | Awaitable[TenantPrincipal | None]]


def valid_bearer(token: str) -> bool:
    return 0 < len(token) <= 8192 and fullmatch(r"[A-Za-z0-9._~+/-]+=*", token) is not None


class BearerTokens:
    """Map server-provisioned, high-entropy opaque bearer tokens to principals."""

    def __init__(self, tokens: Mapping[str, TenantPrincipal]):
        self._principals = {}
        for token, principal in tokens.items():
            if not valid_bearer(token) or len(token) < 32:
                raise ValueError("Provision a random bearer token of at least 32 characters")
            if not isinstance(principal, TenantPrincipal):
                raise TypeError("Bearer credentials require a TenantPrincipal")
            self._principals[sha256(token.encode("ascii")).digest()] = principal

    def __call__(self, token: str) -> TenantPrincipal | None:
        if not valid_bearer(token):
            return None
        return self._principals.get(sha256(token.encode("ascii")).digest())
