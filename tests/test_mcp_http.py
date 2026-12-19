import asyncio
import socket
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    MCPRemoteToolError,
    MCPToolProvider,
    ToolPlugin,
    streamable_http_mcp_client,
)
from agentic.models import CallableModel
from agentic.protocol import ModelResponse, ToolCall


@asynccontextmanager
async def mcp_test_server(server, *, json_response):
    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = server.streamable_http_app(json_response=json_response)
        transport = uvicorn.Server(
            uvicorn.Config(app, log_level="error", lifespan="on", timeout_graceful_shutdown=2)
        )
        task = asyncio.create_task(transport.serve(sockets=[sock]))
        try:

            async def wait_started():
                while not transport.started:
                    if task.done():
                        await task
                        raise RuntimeError("Test MCP server exited before startup")
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_started(), timeout=5)
            yield f"http://127.0.0.1:{port}/mcp"
        finally:
            transport.should_exit = True
            await asyncio.wait_for(task, timeout=5)


@pytest.mark.parametrize("json_response", [True, False])
async def test_sdk_http_runner_round_trip(json_response):
    MCPServer = pytest.importorskip("mcp.server.mcpserver").MCPServer

    server = MCPServer("Test tools", log_level="CRITICAL")
    calls = []

    @server.tool()
    def double(n: int) -> dict[str, int]:
        calls.append(n)
        if n == 0:
            raise ValueError("test failure")
        return {"doubled": n * 2}

    @server.tool()
    def hidden() -> str:
        return "hidden"

    def generate(messages, tools, *, system):
        assert [tool["name"] for tool in tools] == ["double"]
        if messages[-1].role == "user":
            return ModelResponse(tool_calls=[ToolCall("double", {"n": 3}, "abc")])
        output = messages[-1].content
        assert output["structuredContent"] == {"doubled": 6}
        assert output["content"][0]["type"] == "text"
        return ModelResponse(text="6")

    async with mcp_test_server(server, json_response=json_response) as url:
        async with streamable_http_mcp_client(url, allowed_tools={"double"}) as client:
            provider = MCPToolProvider(client)
            (tool,) = await provider.as_function_tools()
            with pytest.raises(ValueError, match="Invalid arguments"):
                await tool.invoke({"n": "bad"})
            with pytest.raises(PermissionError, match="not allowed"):
                await client.call_tool("hidden", {})
            assert calls == []
            async with AgentRuntime(
                Agent("test", model=CallableModel(generate)), plugins=[ToolPlugin(provider)]
            ) as runtime:
                result = await runtime.run("double three")
            assert result.final_output == "6"
            with pytest.raises(MCPRemoteToolError, match="Remote MCP tool failed: double"):
                await tool.invoke({"n": 0})
            assert calls == [3, 0]
        with pytest.raises(RuntimeError):
            await client.list_tools()


async def test_mcp_example_calls_trusted_loopback_server(monkeypatch):
    server_type = pytest.importorskip("mcp.server.mcpserver").MCPServer
    server = server_type("Example tools", log_level="CRITICAL")

    @server.tool()
    def lookup_order(order_id: int) -> dict[str, int]:
        return {"found": order_id}

    monkeypatch.delenv("MCP_TOKEN", raising=False)
    async with mcp_test_server(server, json_response=True) as url:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "examples/mcp_client.py",
            url,
            "lookup_order",
            "--arguments",
            '{"order_id": 123}',
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            output, errors = await asyncio.wait_for(process.communicate(), 15)
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    assert process.returncode == 0, errors.decode(errors="replace")
    assert b'"found": 123' in output


@pytest.mark.parametrize("failure", [None, "cursor", "limit", "duplicate"])
async def test_sdk_listing_pagination(failure):
    from agentic.mcp.http import _SDKClient

    attempts = []
    schema = {"type": "object"}

    class Client:
        async def list_tools(self, *, cursor):
            attempts.append(cursor)
            name = "first" if cursor is None or failure == "duplicate" else "second"
            tool = SimpleNamespace(
                name=name, description=None, input_schema=schema, annotations=None
            )
            next_cursor = "next" if cursor is None or failure == "cursor" else None
            return SimpleNamespace(tools=[tool], next_cursor=next_cursor)

    adapter = _SDKClient(Client(), None, max_pages=1 if failure == "limit" else 2)
    if failure:
        match = {"cursor": "repeated", "limit": "max_pages", "duplicate": "Duplicate"}[failure]
        with pytest.raises(ValueError, match=match):
            await adapter.list_tools()
    else:
        first, second = await adapter.list_tools()
        assert (first.name, second.name) == ("first", "second")
        first.input_schema["properties"] = {}
        assert "properties" not in schema
    assert attempts == ([None] if failure == "limit" else [None, "next"])
