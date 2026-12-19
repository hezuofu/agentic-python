from types import SimpleNamespace

import pytest

from agentic import (
    Agent,
    ModelResponse,
    Runner,
    ToolCall,
    WorkspaceToolProvider,
)
from agentic.sandbox import DockerSandboxOptions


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
