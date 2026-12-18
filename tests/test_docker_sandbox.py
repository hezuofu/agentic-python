import asyncio
import os
from types import SimpleNamespace

import pytest

from agentic import (
    Agent,
    ApprovalDecision,
    ModelResponse,
    Runner,
    ScriptedModel,
    ToolCall,
    WorkspaceToolProvider,
)
from agentic.sandbox import DockerSandbox, DockerSandboxOptions, SandboxOutputLimit
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope


@pytest.mark.parametrize("option", [{"timeout": float("inf")}, {"pids_limit": 0}, {"image": ""}])
def test_invalid_docker_sandbox_limits(option):
    with pytest.raises(ValueError):
        DockerSandboxOptions(**option)


async def test_async_workspace_is_a_runner_tool_source():
    class Workspace:
        async def read_text(self, path):
            assert path == "note.txt"
            return "from async workspace"

    class Model:
        async def generate(self, messages, tools, *, system=None):
            if messages[-1].role == "tool":
                return ModelResponse(text=messages[-1].content)
            return ModelResponse(tool_calls=[ToolCall("workspace_read", {"path": "note.txt"})])

    agent = Agent("reader", model=Model(), tool_sets=[WorkspaceToolProvider(Workspace())])
    result = await Runner.run(
        agent, "read note.txt", context=SimpleNamespace(permissions={"workspace:read"})
    )
    assert result.final_output == "from async workspace"


@pytest.fixture
def docker_engine():
    if not (image := os.getenv("AGENTIC_TEST_DOCKER_IMAGE")):
        pytest.skip("Set AGENTIC_TEST_DOCKER_IMAGE to a locally available Python image")
    import docker

    client = docker.from_env(timeout=10)
    try:
        client.images.get(image)
        yield client, DockerSandboxOptions(image=image)
    finally:
        client.close()


async def test_real_docker_isolation_and_runner_file_tools(docker_engine):
    from docker.errors import NotFound

    client, options = docker_engine
    async with DockerSandbox(options) as first, DockerSandbox(options) as second:
        cid = first.container_id
        attributes = client.containers.get(cid).attrs
        config = attributes["HostConfig"]
        assert config["NetworkMode"] == "none"
        assert config["ReadonlyRootfs"] and not config["Privileged"]
        assert config["CapDrop"] == ["ALL"]
        assert config["Binds"] is None and config["PidsLimit"] == options.pids_limit
        assert config["Memory"] == options.memory_bytes
        assert all(mount["Type"] == "tmpfs" for mount in attributes["Mounts"])
        assert (await first.execute("id -u")).output.strip() == "65532"
        assert (await first.execute("touch /root/agentic-test")).returncode != 0
        assert (await first.execute("printf error >&2; exit 7")).returncode == 7

        await first.write_text("nested/note.txt", "one")
        await first.write_text("nested/note.txt", "x")
        assert await first.read_text("nested/note.txt") == "x"
        assert (await first.execute("pwd", cwd="nested")).output.strip() == "/workspace/nested"
        with pytest.raises(FileNotFoundError):
            await second.read_text("nested/note.txt")
        for path in ("/etc/passwd", "../etc/passwd", r"C:\Windows", "."):
            with pytest.raises(ValueError):
                await first.read_text(path)
        assert (await first.execute("ln -s /etc outside; mkfifo fifo")).returncode == 0
        with pytest.raises(OSError):
            await first.read_text("outside/passwd")
        with pytest.raises(OSError):
            await first.write_text("outside/new", "not allowed")
        with pytest.raises(OSError):
            await first.read_text("fifo")

        model = ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("workspace_read", {"path": "nested/note.txt"})]),
                ModelResponse(text="done"),
            ]
        )
        agent = Agent("reader", model=model, tool_sets=[WorkspaceToolProvider(first)])
        result = await Runner.run(
            agent, "read file", context=SimpleNamespace(permissions={"workspace:read"})
        )
        assert [message.content for message in result.state.history if message.role == "tool"] == [
            "x"
        ]
    with pytest.raises(NotFound):
        client.containers.get(cid)


@pytest.mark.parametrize("failure", ["timeout", "cancel", "output"])
async def test_real_docker_termination_destroys_the_container(docker_engine, failure):
    from docker.errors import NotFound

    client, options = docker_engine
    async with DockerSandbox(options) as sandbox:
        cid = sandbox.container_id
        if failure == "timeout":
            with pytest.raises(TimeoutError):
                await sandbox.execute("sleep 60", timeout=0.5)
        elif failure == "cancel":
            task = asyncio.create_task(sandbox.execute("sleep 60"))
            await asyncio.sleep(0.5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(SandboxOutputLimit):
                await sandbox.execute("yes")
        with pytest.raises(NotFound):
            client.containers.get(cid)
        with pytest.raises(RuntimeError, match="not open"):
            await sandbox.execute("echo closed")


async def test_real_docker_tool_write_waits_for_approval_and_enforces_tenant(docker_engine):
    _, options = docker_engine
    owner = TenantPrincipal("one", "reviewer", {"writer": {"workspace_write"}}, True)
    outsider = TenantPrincipal("two", "reviewer", {"writer": {"workspace_write"}}, True)
    sandbox = DockerSandbox(options)
    with tenant_scope(owner):
        await sandbox.__aenter__()
    try:
        with tenant_scope(outsider):
            with pytest.raises(TenantAccessDenied):
                await sandbox.read_text("note.txt")
            with pytest.raises(TenantAccessDenied):
                await sandbox.aclose()
        with tenant_scope(owner):
            agent = Agent(
                "writer",
                model=ScriptedModel(
                    [
                        ModelResponse(
                            tool_calls=[
                                ToolCall(
                                    "workspace_write",
                                    {"path": "note.txt", "text": "approved"},
                                    "write-id",
                                )
                            ]
                        ),
                        ModelResponse(text="done"),
                    ]
                ),
                tool_sets=[WorkspaceToolProvider(sandbox, writable=True)],
            )
            context = SimpleNamespace(permissions={"workspace:write"})
            result = await Runner.run(agent, "write file", context=context)
            assert result.state.paused
            with pytest.raises(FileNotFoundError):
                await sandbox.read_text("note.txt")
            result = await Runner.run(
                agent, ApprovalDecision("write-id", True), state=result.state, context=context
            )
            assert result.final_output == "done"
            assert await sandbox.read_text("note.txt") == "approved"
    finally:
        with tenant_scope(owner):
            await sandbox.aclose()
