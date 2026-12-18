"""Ephemeral Linux Docker sessions without host mounts or container networking."""

from __future__ import annotations

import asyncio
import base64
import math
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from ...memory.session import await_session_mutation
from ...tenancy import TenantAccessDenied, current_principal
from .. import CommandResult

_ROOT = "/workspace"
_PYTHON = "/usr/local/bin/python3"
_TEXT_LIMIT = 64 * 1024
_OWNER_LABEL = "org.agentic-framework.sandbox"

# Use dirfd-relative operations inside the container so workspace paths cannot
# follow symlinks, including when another process changes a component mid-call.
_WORKSPACE = r"""
import base64, os, stat, sys

operation, path, *args = sys.argv[1:]
parts = [] if path == '.' else path.split('/')
limits = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
fd = os.open('/workspace', limits)
try:
    for name in parts if operation == 'exec' else parts[:-1]:
        if operation == 'write':
            try:
                os.mkdir(name, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
        child = os.open(name, limits, dir_fd=fd)
        os.close(fd)
        fd = child
    if operation == 'exec':
        os.fchdir(fd)
        os.execv('/bin/sh', ['/bin/sh', '-c', args[0]])
    flags = os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    flags |= os.O_RDONLY if operation == 'read' else os.O_WRONLY | os.O_CREAT
    with os.fdopen(os.open(parts[-1], flags, 0o600, dir_fd=fd),
                   'rb' if operation == 'read' else 'wb') as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError('Not a regular file')
        if operation == 'read':
            limit = int(args[0])
            data = file.read(limit + 1)
            if len(data) > limit:
                sys.exit(3)
            data.decode('utf-8')
            sys.stdout.buffer.write(data)
        else:
            file.truncate(0)
            file.write(base64.b64decode(args[0], validate=True))
except FileNotFoundError:
    sys.exit(2)
except (OSError, ValueError):
    sys.exit(1)
finally:
    os.close(fd)
"""


class SandboxOutputLimit(RuntimeError):
    """A sandbox operation exceeded its configured output limit."""


@dataclass(frozen=True, slots=True)
class DockerSandboxOptions:
    image: str = "python:3.12-alpine"
    timeout: float = 30
    api_timeout: float = 15
    max_output_bytes: int = 256 * 1024
    memory_bytes: int = 256 * 1024 * 1024
    workspace_bytes: int = 64 * 1024 * 1024
    pids_limit: int = 64
    cpu_limit: float = 1

    def __post_init__(self) -> None:
        if not isinstance(self.image, str) or not self.image.strip():
            raise ValueError("A locally available Python image is required")
        for value in (self.timeout, self.api_timeout, self.cpu_limit):
            _positive(value)
        for value in (
            self.max_output_bytes,
            self.memory_bytes,
            self.workspace_bytes,
            self.pids_limit,
        ):
            if type(value) is not int or value <= 0:
                raise ValueError("Sandbox resource limits must be positive integers")


def _positive(value: float) -> None:
    if type(value) not in (int, float) or value <= 0 or not math.isfinite(value):
        raise ValueError("Sandbox time and CPU limits must be finite and positive")


def _path(value: str, *, root_allowed: bool = False) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\0" in value:
        raise ValueError("Expected a relative POSIX workspace path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or (not root_allowed and not path.parts):
        raise ValueError("Expected a relative POSIX workspace path")
    return path.as_posix()


class DockerSandbox:
    """Use as an async context manager; a timed-out command destroys the session."""

    def __init__(self, options: DockerSandboxOptions | None = None):
        self.options = options or DockerSandboxOptions()
        self._client: Any = None
        self._container: Any = None
        self._lock = asyncio.Lock()
        self._closed = False
        self._owner: str | None = None

    def _check_owner(self) -> None:
        principal = current_principal()
        tenant = principal.tenant_id if principal is not None else None
        if self._owner != tenant:
            raise TenantAccessDenied("Docker sandbox belongs to another tenant scope")

    @property
    def container_id(self) -> str | None:
        if self._container is not None:
            self._check_owner()
        return self._container.id if self._container is not None else None

    async def __aenter__(self) -> DockerSandbox:
        async with self._lock:
            if self._closed or self._container is not None:
                raise RuntimeError("Docker sandbox cannot be opened twice")
            principal = current_principal()
            self._owner = principal.tenant_id if principal is not None else None
            try:
                await await_session_mutation(asyncio.to_thread(self._open))
            except BaseException:
                await self._close_locked()
                raise
        try:
            check = await self._execute("startup check", [_PYTHON, "-c", "pass"], None)
            if check.returncode != 0:
                raise RuntimeError("Docker sandbox requires /usr/local/bin/python3")
        except BaseException:
            await self.aclose()
            raise
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    def _open(self) -> None:
        try:
            import docker
        except ModuleNotFoundError as exc:
            if exc.name != "docker":
                raise
            raise ImportError("Install agentic-framework[docker] to use DockerSandbox") from exc

        options = self.options
        self._client = docker.from_env(timeout=options.api_timeout)
        if self._client.info().get("OSType") != "linux":
            raise RuntimeError("DockerSandbox requires a Linux Docker Engine")
        image = self._client.images.get(options.image)
        if (image.attrs.get("Config") or {}).get("Volumes"):
            raise ValueError("Sandbox images must not declare Docker VOLUME mounts")
        self._container = self._client.containers.create(
            image.id,
            ["3600"],
            entrypoint=["/bin/sleep"],
            detach=True,
            healthcheck={"test": ["NONE"]},
            working_dir=_ROOT,
            user="65532:65532",
            environment={"HOME": "/tmp"},
            labels={_OWNER_LABEL: "ephemeral"},
            read_only=True,
            tmpfs={
                _ROOT: f"rw,nosuid,nodev,size={options.workspace_bytes},mode=1777",
                "/tmp": "rw,nosuid,nodev,noexec,size=16777216,mode=1777",
            },
            network_mode="none",
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            pids_limit=options.pids_limit,
            mem_limit=options.memory_bytes,
            memswap_limit=options.memory_bytes,
            nano_cpus=int(options.cpu_limit * 1_000_000_000),
        )
        self._container.start()

    def _remove(self) -> None:
        if self._container is not None:
            from docker.errors import NotFound

            try:
                self._container.remove(force=True, v=True)
            except NotFound:
                pass
            self._container = None
        if self._client is not None:
            self._client.close()
            self._client = None

    async def _close_locked(self) -> None:
        self._closed = True
        await await_session_mutation(asyncio.to_thread(self._remove))

    async def aclose(self) -> None:
        async with self._lock:
            if self._client is not None:
                self._check_owner()
            await self._close_locked()

    def _run(self, command: str, argv: list[str]) -> CommandResult:
        api = self._client.api
        execution = api.exec_create(self._container.id, argv, user="65532:65532")["Id"]
        chunks = api.exec_start(execution, stream=True)
        output = bytearray()
        try:
            for chunk in chunks:
                if len(output) + len(chunk) > self.options.max_output_bytes:
                    raise SandboxOutputLimit("Docker command exceeded its output limit")
                output.extend(chunk)
        finally:
            chunks.close()
        code = api.exec_inspect(execution).get("ExitCode")
        if type(code) is not int:
            raise RuntimeError("Docker did not report a command exit code")
        return CommandResult(command, output.decode("utf-8", errors="replace"), code)

    async def _execute(self, command: str, argv: list[str], timeout: float | None) -> CommandResult:
        timeout = self.options.timeout if timeout is None else timeout
        _positive(timeout)
        async with self._lock:
            if self._closed or self._container is None:
                raise RuntimeError("Docker sandbox is not open")
            self._check_owner()
            task = asyncio.create_task(asyncio.to_thread(self._run, command, argv))
            try:
                return await asyncio.wait_for(asyncio.shield(task), timeout)
            except BaseException as exc:
                # Closing the HTTP stream alone does not stop a Docker exec.
                try:
                    await self._close_locked()
                finally:
                    await await_session_mutation(asyncio.gather(task, return_exceptions=True))
                if isinstance(exc, TimeoutError | asyncio.TimeoutError):
                    raise TimeoutError("Docker command exceeded its deadline") from None
                raise

    async def execute(
        self, command: str, cwd: str = ".", timeout: float | None = None
    ) -> CommandResult:
        if not isinstance(command, str) or not command.strip() or "\0" in command:
            raise ValueError("A non-empty shell command is required")
        return await self._execute(
            command,
            [_PYTHON, "-c", _WORKSPACE, "exec", _path(cwd, root_allowed=True), command],
            timeout,
        )

    async def read_text(self, path: str) -> str:
        result = await self._execute(
            "workspace read",
            [_PYTHON, "-c", _WORKSPACE, "read", _path(path), str(_TEXT_LIMIT)],
            None,
        )
        if result.returncode == 2:
            raise FileNotFoundError(path)
        if result.returncode == 3:
            raise SandboxOutputLimit("Workspace text exceeds 64 KiB")
        if result.returncode:
            raise OSError("Could not read regular workspace file without following symlinks")
        return result.output

    async def write_text(self, path: str, text: str) -> None:
        payload = text.encode("utf-8")
        if len(payload) > _TEXT_LIMIT:
            raise ValueError("Workspace text exceeds 64 KiB")
        result = await self._execute(
            "workspace write",
            [
                _PYTHON,
                "-c",
                _WORKSPACE,
                "write",
                _path(path),
                base64.b64encode(payload).decode("ascii"),
            ],
            None,
        )
        if result.returncode:
            raise OSError("Could not write regular workspace file without following symlinks")
