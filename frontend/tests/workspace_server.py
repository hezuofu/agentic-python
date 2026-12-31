"""Serve the built frontend with live FastAPI routes and a deterministic model."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi.staticfiles import StaticFiles

from agentic import (
    Agent,
    AgentRuntime,
    Message,
    ModelResponse,
    ModelTextDelta,
    ToolCall,
    function_tool,
)
from agentic.checkpoints import SQLiteRunCheckpointStore
from agentic.mcp import MCPRegistry, MCPTool
from agentic.tenancy import TenantPrincipal
from api.main import create_app
from api.services.artifacts import ArtifactStore
from api.services.config import ConfigStore
from api.services.knowledge import KnowledgeService
from api.services.models import ModelStore
from api.services.plugins import PluginCatalog
from api.services.schedules import ScheduleService
from api.services.storage import default_registry
from api.services.task_store import SQLiteTaskStore
from api.services.workspace import WorkspaceStore
from api.services.workspace_files import WorkspaceFiles


@function_tool(needs_approval=True)
def record(value: str) -> str:
    return value


@function_tool
def write_file(path: str, content: str) -> dict:
    return {"path": path, "content": content}


def seed_workspace(root: Path) -> None:
    """Create a small demo workspace with one committed and one pending change."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "notes").mkdir(exist_ok=True)
    readme = root / "README.md"
    if not readme.exists():
        readme.write_text("# Demo workspace\n", encoding="utf-8")
    (root / "notes" / "todo.txt").write_text("整理周报\n", encoding="utf-8")
    if (root / ".git").exists():
        return
    git = ["git", "-c", "user.name=demo", "-c", "user.email=demo@example.com"]
    try:
        subprocess.run([*git, "init"], cwd=root, check=True, capture_output=True, timeout=20)
        subprocess.run(
            [*git, "add", "README.md"], cwd=root, check=True, capture_output=True, timeout=20
        )
        subprocess.run(
            [*git, "commit", "-m", "seed"], cwd=root, check=True, capture_output=True, timeout=20
        )
    except (OSError, subprocess.SubprocessError):  # pragma: no cover - depends on the host
        return
    readme.write_text("# Demo workspace\n\n这是本地演示改动。\n", encoding="utf-8")
    (root / "draft.txt").write_text("草稿内容\n", encoding="utf-8")


class TestModel:
    async def generate(self, messages, tools, *, system):
        if any(
            isinstance(item, Message) and item.role == "tool" and item.name == "write_file"
            for item in messages
        ):
            return ModelResponse(text="Done", usage={"input_tokens": 4, "output_tokens": 3})
        last = messages[-1].content
        if "approved_plan" in last:
            return ModelResponse(
                tool_calls=[
                    ToolCall("write_file", {"path": "output.txt", "content": "Edited step"}, "1")
                ]
            )
        if last == "plan this":
            assert not tools
            return ModelResponse(text='{"steps":["Draft a reply"]}')
        if last == "review this":
            return ModelResponse(tool_calls=[ToolCall("record", {"value": "recorded"}, "1")])
        if "build page" in last:
            return ModelResponse(
                tool_calls=[
                    ToolCall(
                        "write_file",
                        {
                            "path": "index.html",
                            "content": "<!doctype html><html><body><h1>沙箱页面</h1></body></html>",
                        },
                        "1",
                    )
                ]
            )
        if "build table" in last:
            return ModelResponse(
                tool_calls=[
                    ToolCall(
                        "write_file",
                        {"path": "rows.csv", "content": "name,qty\n铅笔,3\n笔记本,1\n"},
                        "1",
                    )
                ]
            )
        return ModelResponse(text=f"echo: {last}", usage={"input_tokens": 4, "output_tokens": 3})

    async def stream(self, messages, tools, *, system):
        output = await self.generate(messages, tools, system=system)
        if output.text:
            yield ModelTextDelta(output.text)
        yield output


def app_for(root: Path):
    files_root = root / "workspace_files"
    seed_workspace(files_root)
    user = TenantPrincipal(
        "local",
        "operator",
        {"chat": ("load_skill", "record", "lookup", "write_file"), "researcher": (), "writer": ()},
        True,
    )
    registry = MCPRegistry().register(
        MCPTool(
            "lookup", "Look up a value", {"type": "object", "properties": {}}, lambda args: "ok"
        )
    )
    agents = {
        "chat": Agent("chat", model=TestModel(), tools=[record, write_file]),
        "researcher": Agent("researcher", model=TestModel(), instructions="Finds facts."),
        "writer": Agent("writer", model=TestModel(), instructions="Writes summaries."),
    }
    models = ModelStore(root / "models.db")
    models.seed_from_env()
    if not models.list_models():
        for index, name in enumerate(["agnes-3.0-flash", "fast-mini"]):
            models.upsert(
                {
                    "name": name,
                    "base_url": "https://local.example/v1",
                    "api_key": "local-test-key",
                    "is_default": index == 0,
                }
            )
    storage = default_registry(root / "artifacts.db", local_root=root / "local_files")
    config = ConfigStore(root / "config.db")
    plugins_root = root / "plugins"
    demo = plugins_root / "demo-kit"
    if not demo.exists():
        (demo / "skills" / "report-writer").mkdir(parents=True, exist_ok=True)
        (demo / "plugin.json").write_text(
            json.dumps(
                {
                    "name": "演示套件",
                    "description": "捆绑技能与 MCP 连接的本地插件包",
                    "version": "1.0.0",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (demo / "skills" / "report-writer" / "SKILL.md").write_text(
            "---\n"
            "name: report-writer\n"
            "description: 按固定结构整理周报\n"
            "version: 1.0.0\n"
            "author: demo-kit\n"
            "---\n"
            "\n# 周报整理\n\n按「进展 / 风险 / 下周计划」三段输出。\n",
            encoding="utf-8",
        )
        (demo / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "demo-mcp": {
                            "url": "https://mcp.example.com/mcp",
                            "allowed_tools": ["search"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
    plugins = PluginCatalog(plugins_root, config_store=config)
    workspace = WorkspaceStore(root / "workspace.db")
    artifacts = ArtifactStore(root / "artifacts.db", registry=storage)
    app = create_app(
        lambda: AgentRuntime(agents["chat"].for_run()),
        authenticate={"workspace-test-token": user}.get,
        checkpoint_store=SQLiteRunCheckpointStore(root / "runs.db", revision="browser-test"),
        workspace_store=workspace,
        artifact_store=artifacts,
        task_store=SQLiteTaskStore(root / "tasks.db"),
        capability_memory_db=str(root / "memory.db"),
        capability_agents=agents,
        capability_mcp=registry,
        direct_connector_tools=("lookup",),
        available_models=["agnes-3.0-flash", "fast-mini"],
        config_store=config,
        plugin_catalog=plugins,
        model_store=models,
        workspace_operator=(user.tenant_id, user.subject),
        storage_registry=storage,
        knowledge_service=KnowledgeService(
            root / "knowledge.db", registry=storage, artifacts=artifacts, workspace=workspace
        ),
        schedule_service=ScheduleService(
            root / "schedules.db",
            principal_for=lambda tenant, subject: (
                user if (tenant, subject) == (user.tenant_id, user.subject) else None
            ),
        ),
        workspace_files=WorkspaceFiles(files_root),
    )

    @app.get("/v1/local-session")
    async def local_session():
        return {"token": "workspace-test-token"}

    app.mount("/", StaticFiles(directory="frontend/dist", html=True), name="workspace")
    return app


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        uvicorn.run(
            app_for(Path(directory)),
            host="127.0.0.1",
            port=int(os.environ.get("AGENTIC_TEST_PORT", "8194")),
            log_level="warning",
        )
