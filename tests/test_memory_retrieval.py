import json

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ContextPlugin,
    ContextWindow,
    InMemorySession,
    MemoryRetrieval,
    ModelResponse,
    SQLiteLongTermMemory,
    ToolCall,
    function_tool,
)
from agentic.tenancy import TenantPrincipal, TenantSession, tenant_scope


@pytest.mark.parametrize("streamed", [False, True])
async def test_retrieval_after_tool_uses_scoped_sqlite_and_stays_out_of_history(tmp_path, streamed):
    @function_tool
    def lookup() -> str:
        return "parcel"

    class Model:
        async def generate(self, messages, tools, *, system):
            assert system == "system guidance"
            if len(messages) == 1:
                assert messages[0].content == "find delivery policy"
                return ModelResponse(tool_calls=[ToolCall("lookup", {}, "call")])
            reference, user, assistant, tool = messages
            assert reference.metadata == {"context_memory": True}
            assert len(reference.content) <= 70
            assert json.loads(reference.content.removeprefix("Reference data: ")) == [
                "parcel arrives tomorrow"
            ]
            assert user.content == "find delivery policy"
            assert assistant.metadata["tool_calls"][0].id == tool.tool_call_id == "call"
            return ModelResponse(text="tomorrow")

        async def stream(self, messages, tools, *, system):
            yield await self.generate(messages, tools, system=system)

    async def query(scope, messages):
        return "parcel" if messages[-1].role == "tool" else None

    path = tmp_path / "reference.sqlite"
    with tenant_scope(TenantPrincipal("other", "reader")):
        await SQLiteLongTermMemory(path).store("0-other", "parcel arrives next year")

    with tenant_scope(TenantPrincipal("tenant", "reader", {"chat": {"lookup"}})):
        memory = SQLiteLongTermMemory(path)
        await memory.store("0-large", "parcel " + "x" * 100)
        await memory.store("1-allowed", "parcel arrives tomorrow", source="private metadata")
        session = TenantSession("chat", InMemorySession)
        retrieval = MemoryRetrieval(memory, query, ContextWindow(1), max_chars=70)
        agent = Agent("chat", model=Model(), instructions="system guidance", tools=[lookup])
        async with AgentRuntime(agent, session=session, plugins=[ContextPlugin(retrieval)]) as app:
            if streamed:
                run = app.run_streamed("find delivery policy")
                async for _ in run.stream_events():
                    pass
                result = run.final
            else:
                result = await app.run("find delivery policy")
            assert result.final_output == "tomorrow"
            assert all(not m.metadata.get("context_memory") for m in await session.get_items())


@pytest.mark.parametrize("failure", ["query", "store"])
async def test_retrieval_failure_stops_model_dispatch(failure):
    class Store:
        async def search(self, query, *, limit):
            assert (query, limit) == ("query", 2)
            raise RuntimeError("store unavailable")

    class Model:
        async def generate(self, *args, **kwargs):
            pytest.fail("Model must not run after retrieval fails")

    def query(scope, messages):
        return 7 if failure == "query" else " query "

    retrieval = MemoryRetrieval(Store(), query, limit=2)
    error = TypeError if failure == "query" else RuntimeError
    expected = "query must return text or None" if failure == "query" else "store unavailable"
    async with AgentRuntime(
        Agent("chat", model=Model()), plugins=[ContextPlugin(retrieval)]
    ) as app:
        with pytest.raises(error, match=expected):
            await app.run("question")
