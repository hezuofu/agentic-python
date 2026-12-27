"""Serve the built frontend with live FastAPI routes and a deterministic model."""

from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.staticfiles import StaticFiles

from agentic import Agent, AgentRuntime, ModelResponse, ModelTextDelta, ToolCall, function_tool
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.mcp import MCPRegistry, MCPTool
from agentic.tenancy import TenantPrincipal
from api.main import create_app
from api.services.artifacts import ArtifactStore
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore


@function_tool(needs_approval=True)
def record(value: str) -> str:
    return value


class TestModel:
    async def generate(self, messages, tools, *, system):
        last = messages[-1].content
        if last == "plan this":
            assert not tools
            return ModelResponse(text='{"steps":["Draft a reply"]}')
        if last == "review this":
            return ModelResponse(tool_calls=[ToolCall("record", {"value": "recorded"}, "1")])
        return ModelResponse(text=f"echo: {last}", usage={"input_tokens": 4, "output_tokens": 3})

    async def stream(self, messages, tools, *, system):
        output = await self.generate(messages, tools, system=system)
        if output.text:
            yield ModelTextDelta(output.text)
        yield output


def app_for(root: Path):
    user = TenantPrincipal(
        "local",
        "operator",
        {"chat": ("record", "lookup"), "researcher": (), "writer": ()},
        True,
    )
    registry = MCPRegistry().register(
        MCPTool(
            "lookup", "Look up a value", {"type": "object", "properties": {}}, lambda args: "ok"
        )
    )
    agents = {
        "chat": Agent("chat", model=TestModel(), tools=[record]),
        "researcher": Agent("researcher", model=TestModel(), instructions="Finds facts."),
        "writer": Agent("writer", model=TestModel(), instructions="Writes summaries."),
    }
    app = create_app(
        lambda: AgentRuntime(agents["chat"].for_run()),
        authenticate={"workspace-test-token": user}.get,
        checkpoint_store=SQLiteRunCheckpointStore(root / "runs.db", revision="browser-test"),
        workspace_store=WorkspaceStore(root / "workspace.db"),
        artifact_store=ArtifactStore(root / "artifacts.db"),
        task_store=SQLiteTaskStore(root / "tasks.db"),
        capability_memory_db=str(root / "memory.db"),
        capability_agents=agents,
        capability_mcp=registry,
        direct_connector_tools=("lookup",),
        available_models=["agnes-3.0-flash", "fast-mini"],
    )

    @app.get("/v1/local-session")
    async def local_session():
        return {"token": "workspace-test-token"}

    app.mount("/", StaticFiles(directory="frontend/dist", html=True), name="workspace")
    return app


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        uvicorn.run(app_for(Path(directory)), host="127.0.0.1", port=8194, log_level="warning")
