import asyncio

import pytest

from agents_core.agent import Agent
from agents_core.mcp import MCPRegistry, MCPTool
from agents_core.protocol import ModelResponse, ToolCall
from agents_core.runner import Runner

SCHEMA = {
    "type": "object",
    "properties": {"n": {"type": "integer"}},
    "required": ["n"],
    "additionalProperties": False,
}


@pytest.mark.parametrize("args", [{}, {"n": True}, {"n": "2"}, {"n": 1, "extra": 2}])
def test_invalid(args):
    calls = []
    reg = MCPRegistry().register(MCPTool("double", "", SCHEMA, calls.append))
    for coro in (reg.call_tool("double", args), reg.as_function_tools()[0].invoke(args)):
        with pytest.raises(ValueError, match="Invalid arguments"):
            asyncio.run(coro)
    assert not calls


def test_schema():
    with pytest.raises(ValueError, match="Invalid schema"):
        MCPTool("bad", "", {"required": 123}, dict).to_function_tool()
    tool = MCPTool("ref", "", {"$ref": "https://invalid.example/schema"}, dict).to_function_tool()
    with pytest.raises(ValueError, match="Invalid arguments"):
        asyncio.run(tool.invoke({}))


@pytest.mark.parametrize("use_async", [True, False])
def test_roundtrip(use_async):
    async def double(args):
        return args["n"] * 2

    reg = MCPRegistry().register(
        MCPTool("double", "", SCHEMA, double if use_async else lambda a: a["n"] * 2)
    )
    assert asyncio.run(reg.call_tool("double", {"n": 2})) == 4

    class Model:
        async def generate(self, messages, tools=(), *, system=None):
            assert tools[0]["parameters"] == SCHEMA
            if messages[-1].role == "user":
                return ModelResponse(tool_calls=[ToolCall("double", {"n": 3}, "abc")])
            assert messages[-1].role == "tool" and messages[-1].tool_call_id == "abc"
            return ModelResponse(text=str(messages[-1].content))

    agent = Agent("test", model=Model(), tools=reg.as_function_tools())
    assert asyncio.run(Runner.run(agent, "double")).final_output == "6"


def test_tool_plugin():
    from agents_core import AgentRuntime, ToolPlugin, function_tool
    from agents_core.models import CallableModel

    @function_tool
    def local() -> str:
        return "ok"

    class Provider:
        async def as_function_tools(self):
            return [local]

    registry = MCPRegistry().register(MCPTool("double", "", SCHEMA, lambda a: a["n"] * 2))

    def generate(messages, tools, *, system):
        assert [t["name"] for t in tools] == ["local", "double"]
        if messages[-1].role == "user":
            return ModelResponse(
                tool_calls=[ToolCall("local", {}, "a"), ToolCall("double", {"n": 4}, "b")]
            )
        return ModelResponse(text=",".join(str(m.content) for m in messages[-2:]))

    agent = Agent("test", model=CallableModel(generate))
    runtime = AgentRuntime(agent, plugins=[ToolPlugin(Provider(), registry)])
    assert asyncio.run(runtime.run("both")).final_output == "ok,8"
    assert not agent.tools
    registry.register(MCPTool("local", "", {}, dict))
    with pytest.raises(ValueError, match="Duplicate tool: local"):
        asyncio.run(runtime.run("conflict"))
    assert not agent.tools


def test_client_provider_preserves_descriptors_and_validates_before_dispatch():
    from agents_core import AgentRuntime, MCPToolProvider, ScriptedModel, ToolPlugin

    descriptors = [MCPTool("first", input_schema=SCHEMA), MCPTool("second", input_schema=SCHEMA)]
    calls = []

    class Client:
        async def list_tools(self):
            return descriptors

        async def call_tool(self, name, arguments):
            calls.append(name)
            return arguments["n"]

    provider = MCPToolProvider(Client())
    first, _ = asyncio.run(provider.as_function_tools())
    with pytest.raises(ValueError, match="Invalid arguments"):
        asyncio.run(first.invoke({"n": "invalid"}))
    model = ScriptedModel(
        [
            ModelResponse(
                tool_calls=[ToolCall(d.name, {"n": i}, d.name) for i, d in enumerate(descriptors)]
            ),
            ModelResponse(text="done"),
        ]
    )
    runtime = AgentRuntime(Agent("a", model=model), plugins=[ToolPlugin(provider)])
    result = asyncio.run(runtime.run("go"))
    assert calls == ["first", "second"] and result.final_output == "done"
    assert all(d.handler is None for d in descriptors)
