"""Local workspace operations and opt-in file tools."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..tools import FunctionTool, function_tool
from ..util import _alias_modules

__all__ = [
    "CommandResult",
    "DockerSandbox",
    "DockerSandboxOptions",
    "SandboxOutputLimit",
    "LocalSandbox",
    "Workspace",
    "WorkspaceToolProvider",
    "PlatformLocalSandboxClient",
    "PlatformLocalSandboxSession",
    "WindowsLocalSandboxClient",
    "WindowsLocalSandboxSession",
]


@dataclass(slots=True)
class CommandResult:
    command: str
    output: str
    returncode: int


class Workspace(Protocol):
    def read_text(self, path: str) -> str | Awaitable[str]: ...
    def write_text(self, path: str, text: str, /) -> None | Awaitable[None]: ...


class LocalSandbox:
    """Path-checked file access. Commands run with the host user's privileges."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, relative: str | Path) -> Path:
        candidate = (self.root / relative).resolve()
        if not candidate.is_relative_to(self.root):
            raise ValueError("path escapes sandbox root")
        return candidate

    async def execute(
        self, command: str, cwd: str = ".", timeout: float | None = 30
    ) -> CommandResult:
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=self.path(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.communicate()
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise TimeoutError(command) from None
        return CommandResult(command, output.decode(errors="replace"), process.returncode)

    def read_text(self, path: str) -> str:
        return self.path(path).read_text(encoding="utf-8")

    def write_text(self, path: str, text: str) -> None:
        target = self.path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


@dataclass(frozen=True, slots=True)
class WorkspaceToolProvider:
    workspace: Workspace
    writable: bool = False

    def __post_init__(self) -> None:
        if not callable(getattr(self.workspace, "read_text", None)):
            raise TypeError("Workspace requires read_text")
        if self.writable and not callable(getattr(self.workspace, "write_text", None)):
            raise TypeError("Writable workspace requires write_text")

    def as_function_tools(self) -> list[FunctionTool]:
        @function_tool(name="workspace_read", permissions={"workspace:read"})
        async def read(path: str) -> str:
            """Read a UTF-8 file from the workspace."""
            result = await asyncio.to_thread(self.workspace.read_text, path)
            return await result if inspect.isawaitable(result) else result

        @function_tool(name="workspace_write", permissions={"workspace:write"}, needs_approval=True)
        async def write(path: str, text: str) -> str:
            """Replace a workspace file with UTF-8 text."""
            result = await asyncio.to_thread(self.workspace.write_text, path, text)
            if inspect.isawaitable(result):
                await result
            return path

        return [read, write] if self.writable else [read]


def __getattr__(name: str):
    if name in {"DockerSandbox", "DockerSandboxOptions", "SandboxOutputLimit"}:
        from .sandboxes import docker

        return getattr(docker, name)
    if name in {
        "PlatformLocalSandboxClient",
        "PlatformLocalSandboxSession",
        "WindowsLocalSandboxClient",
        "WindowsLocalSandboxSession",
    }:
        from . import sandboxes

        return getattr(sandboxes, name)
    raise AttributeError(name)


_alias_modules(__name__, "core", "local_simple")
