import asyncio

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ApprovalDecision,
    InMemorySession,
    ModelResponse,
    RunCheckpointError,
    Runner,
    ScriptedModel,
    SQLiteRunCheckpointStore,
    SQLiteSession,
    ToolCall,
    function_tool,
    handoff,
)
from agentic.tenancy import (
    TenantAccessDenied,
    TenantPrincipal,
    TenantSession,
    current_principal,
    tenant_scope,
)


async def test_sessions_and_scope_isolate_concurrent_tenants(tmp_path):
    first = TenantPrincipal("first", "user", {"a": ()})
    second = TenantPrincipal("second", "user", {"a": ()})
    database = tmp_path / "sessions.sqlite"

    def factory(key):
        return SQLiteSession(key, database)

    async def run(principal, text):
        with tenant_scope(principal):
            session = TenantSession("conversation", factory)
            try:
                assert await session.get_items() == []
                await asyncio.sleep(0)
                assert current_principal() is principal
                agent = Agent("a", model=ScriptedModel([ModelResponse(text=text)]))
                assert (await Runner.run(agent, text, session=session)).final_output == text
                return [item.content for item in await session.get_items()]
            finally:
                await session.aclose()

    assert await asyncio.gather(run(first, "alpha"), run(second, "beta")) == [
        ["alpha", "alpha"],
        ["beta", "beta"],
    ]
    assert current_principal() is None
    with tenant_scope(first):
        bound = TenantSession("conversation", factory)
        with pytest.raises(TenantAccessDenied):
            with tenant_scope(second):
                pytest.fail("Replaced the active tenant")
    with tenant_scope(second):
        with pytest.raises(TenantAccessDenied):
            await bound.get_items()
        with pytest.raises(TenantAccessDenied):
            await Runner.run(Agent("a"), "task", session=InMemorySession())
    await bound.aclose()


@pytest.mark.parametrize("parallel", [1, 2])
async def test_tools_are_filtered_and_denied_even_if_model_requests_them(parallel):
    effects = []

    @function_tool
    def allowed():
        effects.append("allowed")

    @function_tool
    def hidden():
        effects.append("hidden")

    class Model:
        async def generate(self, messages, tools, *, system=None):
            assert [tool["name"] for tool in tools] == ["allowed"]
            return ModelResponse(tool_calls=[ToolCall("allowed", {}), ToolCall("hidden", {})])

    with tenant_scope(TenantPrincipal("first", "user", {"a": {"allowed"}})):
        with pytest.raises(TenantAccessDenied):
            await Runner.run(
                Agent("a", model=Model(), tools=[allowed, hidden]), max_parallel_tools=parallel
            )
    assert not effects


@pytest.mark.parametrize("delegate", [True, False])
async def test_handoff_and_subagent_require_target_grant(delegate):
    effects = []

    class ChildModel:
        async def generate(self, messages, tools, *, system=None):
            effects.append("child")
            return ModelResponse(text="child output")

    child = Agent("child", model=ChildModel())

    def root():
        response = (
            ModelResponse(tool_calls=[ToolCall("delegate", {"task": "check"})])
            if delegate
            else ModelResponse(handoff="child")
        )
        return Agent(
            "root",
            model=ScriptedModel([response, ModelResponse(text="parent output")]),
            tools=[child.as_tool("delegate", context_factory=lambda: effects.append("factory"))],
            handoffs=[handoff(child)],
        )

    with tenant_scope(TenantPrincipal("first", "user", {"root": {"delegate"}})):
        with pytest.raises(TenantAccessDenied):
            await Runner.run(root(), "start")
    assert not effects
    with tenant_scope(TenantPrincipal("first", "user", {"root": {"delegate"}, "child": ()})):
        result = await Runner.run(root(), "start")
    assert result.final_output == ("parent output" if delegate else "child output")
    assert effects == (["factory", "child"] if delegate else ["child"])


async def test_sqlite_and_in_memory_approvals_bind_tenant_and_recheck_grants(tmp_path):
    effects = []

    @function_tool(needs_approval=True)
    def publish(value: str):
        effects.append(value)

    def agent():
        return Agent(
            "a",
            model=ScriptedModel(
                [
                    ModelResponse(tool_calls=[ToolCall("publish", {"value": "A"}, "request")]),
                    ModelResponse(text="done"),
                ]
            ),
            tools=[publish],
        )

    owner = TenantPrincipal("first", "owner", {"a": {"publish"}})
    reviewer = TenantPrincipal("first", "reviewer", {"a": {"publish"}}, True)
    outsider = TenantPrincipal("second", "reviewer", {"a": {"publish"}}, True)
    revoked = TenantPrincipal("first", "reviewer", {"a": ()}, True)
    db = SQLiteRunCheckpointStore(tmp_path / "run.db", revision="v1")
    options = {"run_id": "same", "checkpoint_store": db}
    decision = ApprovalDecision("request", True)

    with tenant_scope(owner):
        memory_agent = agent()
        state = (await Runner.run(memory_agent, "start")).state
        assert state.paused and (await Runner.run(agent(), "start", **options)).state.paused
        with pytest.raises(TenantAccessDenied):
            await db.get("same")
        with pytest.raises(TenantAccessDenied):
            await Runner.run(agent(), decision, **options)
    assert await db.get("same") is None
    with tenant_scope(outsider):
        assert await db.get("same") is None
        with pytest.raises(RunCheckpointError):
            await Runner.run(agent(), decision, **options)
        with pytest.raises(TenantAccessDenied):
            await Runner.run(memory_agent, decision, state=state)
    with tenant_scope(revoked):
        with pytest.raises(TenantAccessDenied):
            await Runner.run(memory_agent, decision, state=state)
        with pytest.raises(TenantAccessDenied):
            await Runner.run(agent(), decision, **options)
        assert (await db.get("same")).status == "paused"
    assert not effects
    with tenant_scope(reviewer):
        assert (await db.get("same")).pending_approval.arguments == {"value": "A"}
        continuation = Agent(
            "a", model=ScriptedModel([ModelResponse(text="done")]), tools=[publish]
        )
        assert (await Runner.run(continuation, decision, **options)).final_output == "done"
        with pytest.raises(RunCheckpointError):
            await Runner.run(continuation, decision, **options)
    assert effects == ["A"]


async def test_tenant_runtime_rejects_nonstandard_engine():
    class Engine:
        async def run(self, *args, **kwargs):
            pytest.fail("Custom engine bypassed tenant policy")

    with tenant_scope(TenantPrincipal("first", "user", {"a": ()})):
        with pytest.raises(TenantAccessDenied):
            await AgentRuntime(Agent("a"), engine=Engine()).run("task")
