from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from agentic.control import RunControl
from agentic.tenancy import TenantPrincipal

from .workspace import WorkspaceError


class RunControls:
    def __init__(self) -> None:
        self._entries: dict[tuple[str, str, str], RunControl] = {}

    @contextmanager
    def attach(
        self, principal: TenantPrincipal | None, run_id: str
    ) -> Iterator[dict[str, RunControl]]:
        if principal is None:
            yield {}
            return
        key = (principal.tenant_id, principal.subject, run_id)
        if key in self._entries:
            raise WorkspaceError("run_already_active", 409)
        control = self._entries[key] = RunControl()
        try:
            yield {"run_control": control}
        finally:
            self._entries.pop(key)

    def get(self, principal: TenantPrincipal, run_id: str) -> RunControl:
        control = self._entries.get((principal.tenant_id, principal.subject, run_id))
        if control is None:
            raise WorkspaceError("active_run_not_found", 404)
        return control
