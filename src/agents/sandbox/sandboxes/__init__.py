from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...util import _alias_modules
from .. import CommandResult as ExecResult, LocalSandbox


@dataclass(slots=True)
class PlatformLocalSandboxClientOptions:
    workspace_root: str | None = None


@dataclass(slots=True)
class PlatformLocalSandboxSessionState:
    workspace_root: str


class PlatformLocalSandboxSession(LocalSandbox):
    def __init__(self, *, workspace_root: str):
        super().__init__(workspace_root)
        self.workspace_root = self.root

    async def exec(
        self, command: str, *, cwd: str | None = None, timeout: float | None = None
    ) -> ExecResult:
        try:
            return await self.execute(command, cwd or ".", timeout)
        except TimeoutError:
            raise TimeoutError(f"command timed out: {command}") from None

    def _path(self, relative: str) -> Path:
        return self.path(relative)

    def write_text(self, path: str, content: str) -> None:
        super().write_text(path, content)

    def list_files(self, path: str = ".") -> list[str]:
        return [p.relative_to(self.workspace_root).as_posix() for p in self._path(path).rglob("*")]

    def remove(self, path: str) -> None:
        target = self._path(path)
        if target == self.root:
            raise ValueError("Cannot remove workspace root")
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()

    def state(self) -> PlatformLocalSandboxSessionState:
        return PlatformLocalSandboxSessionState(str(self.workspace_root))

    @classmethod
    def from_state(cls, state: PlatformLocalSandboxSessionState) -> PlatformLocalSandboxSession:
        return cls(workspace_root=state.workspace_root)


class PlatformLocalSandboxClient:
    backend_id = "windows_local" if sys.platform == "win32" else "unix_local"

    def __init__(self, options: PlatformLocalSandboxClientOptions | None = None):
        self.options = options or PlatformLocalSandboxClientOptions()
        self._session: PlatformLocalSandboxSession | None = None

    async def create(self, **kwargs: Any) -> PlatformLocalSandboxSession:
        root = kwargs.get("workspace_root") or self.options.workspace_root or ".sandbox"
        self._session = PlatformLocalSandboxSession(workspace_root=root)
        return self._session

    async def resume(self, state: PlatformLocalSandboxSessionState) -> PlatformLocalSandboxSession:
        self._session = PlatformLocalSandboxSession.from_state(state)
        return self._session

    async def delete(self, session: PlatformLocalSandboxSession) -> None:
        self._session = None


WindowsLocalSandboxSession = PlatformLocalSandboxSession
WindowsLocalSandboxClient = PlatformLocalSandboxClient
WindowsLocalSandboxClientOptions = PlatformLocalSandboxClientOptions
WindowsLocalSandboxSessionState = PlatformLocalSandboxSessionState
_alias_modules(__name__, "windows_local")
if sys.platform != "win32":
    UnixLocalSandboxSession = PlatformLocalSandboxSession
    UnixLocalSandboxClient = PlatformLocalSandboxClient
    UnixLocalSandboxClientOptions = PlatformLocalSandboxClientOptions
    UnixLocalSandboxSessionState = PlatformLocalSandboxSessionState
    _alias_modules(__name__, "unix_local")
