import asyncio

import pytest

from agentic import AgentRuntime, RunResult
from agentic.agent import Agent, ModelRouter, handoff
from agentic.audit import AuditLogger
from agentic.budget import BudgetExceeded, TokenBudget
from agentic.hitl import ApprovalDecision
from agentic.models import CallableModel, SpecProvider
from agentic.protocol import ModelResponse, ModelUsage, ScriptedModel, ToolCall
from agentic.runner import Runner
from agentic.session import InMemorySession
from agentic.tools import function_tool
from agentic.tracing.core import Tracer


def run(coro):
    return asyncio.run(coro)


def test_tool_round_trip_and_session_audit_tracing():
    @function_tool
    def add(a: int, b: int = 1) -> int:
        return a + b

    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[ToolCall("add", {"a": 4, "b": 3}, "c1")]),
            ModelResponse(text="7", usage=ModelUsage(input_tokens=2, output_tokens=1)),
        ]
    )
    agent = Agent("math", tools=[add], model=model)
    session, audit, tracer = InMemorySession(), AuditLogger(), Tracer()
    result = run(Runner.run(agent, "compute", session=session, audit=audit, tracer=tracer))
    assert result.final_output == "7"
    assert result.usage["tool_calls"] == 1
    assert [m.role for m in run(session.get_items())] == ["user", "assistant", "tool", "assistant"]
    assert any(e.name == "run.completed" for e in audit.events)
    assert all(s.ended for s in tracer.spans)
    model.assert_complete()


def test_router_and_handoff():
    second = Agent("second", model=ScriptedModel([ModelResponse(text="done")]))
    first = Agent(
        "first", model=ScriptedModel([ModelResponse(handoff="second")]), handoffs=[handoff(second)]
    )
    result = run(Runner.run(first, "go"))
    assert result.last_agent is second
    assert result.final_output == "done"


def test_hitl_pause_resume_and_reject():
    called = []

    @function_tool(needs_approval=True)
    def dangerous(value: str) -> str:
        called.append(value)
        return "ok:" + value

    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[ToolCall("dangerous", {"value": "x"}, "call-1")]),
            ModelResponse(text="finished"),
        ]
    )
    agent = Agent("reviewed", tools=[dangerous], model=model)
    paused = run(Runner.run(agent, "start"))
    assert paused.state.paused and not called
    result = run(Runner.run(agent, state=paused.state, input=ApprovalDecision("call-1", True)))
    assert result.final_output == "finished" and called == ["x"]

    called.clear()
    model2 = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("dangerous", {"value": "y"}, "call-2")])]
    )
    agent2 = Agent("reviewed", tools=[dangerous], model=model2)
    paused2 = run(Runner.run(agent2, "start"))
    with pytest.raises(PermissionError):
        run(Runner.run(agent2, state=paused2.state, input=ApprovalDecision("call-2", False)))
    assert not called


def test_tool_schema_validation_and_permissions():
    @function_tool(permissions={"write"})
    def save(value: int) -> int:
        return value

    agent = Agent(
        "a",
        tools=[save],
        model=ScriptedModel(
            [
                ModelResponse(tool_calls=[ToolCall("save", {"value": "bad", "extra": 1}, "x")]),
            ]
        ),
    )
    with pytest.raises(PermissionError):
        run(Runner.run(agent, "x"))
    assert save.schema()["parameters"]["properties"]["value"]["type"] == "integer"
    with pytest.raises(ValueError):
        run(save.invoke({"value": "bad", "extra": 1}))


def test_token_budget_enforced():
    agent = Agent(
        "a",
        model=ScriptedModel(
            [
                ModelResponse(text="x", usage=ModelUsage(input_tokens=6)),
            ]
        ),
    )
    with pytest.raises(BudgetExceeded):
        run(Runner.run(agent, "x", token_budget=TokenBudget(max_total=5)))


def test_model_failure_closes_error_span():
    class Broken:
        async def generate(self, *args, **kwargs):
            raise RuntimeError("broken")

    tracer = Tracer()
    with pytest.raises(RuntimeError):
        run(Runner.run(Agent("a", model=Broken()), "x", tracer=tracer))
    assert tracer.spans[0].ended and tracer.spans[0].error == "broken"


def test_evaluation_runner():
    from agentic.evaluation import EvaluationCase, EvaluationRunner

    agent = Agent("eval", model=ScriptedModel([ModelResponse(text="yes")]))
    report = run(EvaluationRunner().run(agent, [EvaluationCase("c1", "q", "yes")]))
    assert report.metrics["pass_rate"] == 1.0


def test_windows_style_sandbox_contract(tmp_path):
    from agentic.sandbox.sandboxes.windows_local import WindowsLocalSandboxSession

    async def check():
        sandbox = WindowsLocalSandboxSession(workspace_root=str(tmp_path))
        sandbox.write_text("x.txt", "ok")
        assert sandbox.read_text("x.txt") == "ok"
        with pytest.raises(ValueError):
            sandbox.read_text("../x.txt")
        result = await sandbox.exec('python -c "print(42)"')
        assert result.returncode == 0 and "42" in result.output

    run(check())


def test_mcp_registry_and_a2a_transport():
    from agentic.a2a import A2AAgent
    from agentic.mcp import MCPRegistry, MCPTool

    registry = MCPRegistry().register(
        MCPTool("echo", "echo", {"type": "object"}, lambda a: a["value"])
    )
    assert run(registry.call_tool("echo", {"value": "x"})) == "x"
    assert registry.as_function_tools()[0].name == "echo"

    class Transport:
        async def send(self, url, payload):
            assert payload["method"] == "message/send"
            return {"result": {"status": "completed"}}

    result = run(A2AAgent("remote", "local://remote", Transport()).invoke("hello"))
    assert result["status"] == "completed"


def test_object_oriented_runtime_facade():
    from agentic.runtime import AgentRuntime, RuntimeConfig

    agent = Agent("runtime", model=ScriptedModel([ModelResponse(text="ok")]))
    runtime = AgentRuntime.in_memory(agent, config=RuntimeConfig(run_id="oo"))
    result = run(runtime.run("hello"))
    assert result.final_output == "ok"
    assert len(run(runtime.session.get_items())) == 2


def test_object_oriented_runtime_closes_resources_once():
    class ResourceModel(ScriptedModel):
        def __init__(self):
            super().__init__([ModelResponse(text="ok")])
            self.closed = 0

        async def close(self):
            self.closed += 1

    async def check():
        from agentic.runtime import AgentRuntime

        model = ResourceModel()
        runtime = AgentRuntime.in_memory(Agent("close", model=model))
        async with runtime:
            result = await runtime.run("hello")
            assert result.final_output == "ok"
        await runtime.aclose()
        assert model.closed == 1
        with pytest.raises(RuntimeError):
            await runtime.run("again")

    run(check())


def test_runtime_closes_router_provider_and_shared_models_once():
    class ResourceModel(ScriptedModel):
        def __init__(self):
            super().__init__([])
            self.closed = 0

        async def aclose(self):
            self.closed += 1

    model = ResourceModel()
    provider = SpecProvider()
    provider._models["shared"] = model
    router = ModelRouter(default=model, provider=provider)
    runtime = AgentRuntime(Agent("close-graph", model=model), model_router=router)

    run(runtime.aclose())

    assert model.closed == 1
    assert not provider._models


def test_runtime_closes_router_owned_provider():
    class Provider:
        def __init__(self):
            self.closed = 0

        async def aclose(self):
            self.closed += 1

    provider = Provider()
    runtime = AgentRuntime(
        Agent("close-provider", model=ScriptedModel([])),
        model_router=ModelRouter(provider=provider),
    )

    run(runtime.aclose())

    assert provider.closed == 1


def test_runtime_leaves_borrowed_resources_open():
    class ResourceModel(ScriptedModel):
        def __init__(self):
            super().__init__([])
            self.closed = 0

        async def aclose(self):
            self.closed += 1

    class Provider:
        def __init__(self):
            self.closed = 0

        async def aclose(self):
            self.closed += 1

    model = ResourceModel()
    provider = Provider()
    runtime = AgentRuntime(
        Agent("borrowed", model=model),
        model_router=ModelRouter(default=model, provider=provider),
        borrowed_resources=(model, provider),
    )

    run(runtime.aclose())

    assert model.closed == 0
    assert provider.closed == 0


def test_plugin_pipeline():
    events = []

    class Plugin:
        def __init__(self, name):
            self.name = name

        async def invoke(self, request, call_next):
            events.append(self.name)
            if self.name == "tools":

                @function_tool
                def echo() -> str:
                    return request.input

                request.agent.add_tool(echo)
            try:
                return await call_next(request)
            finally:
                events.append("/" + self.name)

    async def generate(messages, tools, *, system):
        await asyncio.sleep(0)
        assert len(tools) == 1
        if messages[-1].role == "tool":
            return ModelResponse(text=messages[-1].content)
        if messages[-1].content == "fail":
            raise RuntimeError("model failed")
        return ModelResponse(tool_calls=[ToolCall("echo", {}, "id")])

    agent = Agent("child", model=CallableModel(generate))
    runtime = AgentRuntime(Agent("parent"), plugins=[Plugin("outer"), Plugin("tools")]).with_agent(
        agent
    )

    async def run():
        with pytest.raises(RuntimeError, match="model failed"):
            await runtime.run("fail")
        assert events == ["outer", "tools", "/tools", "/outer"]
        results = await asyncio.gather(runtime.run("one"), runtime.run("two"))
        assert all(isinstance(r, RunResult) for r in results)
        assert [r.final_output for r in results] == ["one", "two"]
        assert not agent.tools

    asyncio.run(run())
    with pytest.raises(ValueError, match="Duplicate plugin"):
        AgentRuntime(agent, plugins=[Plugin("a"), Plugin("a")])


def test_governance_plugin():
    from agentic import GovernancePlugin, HITLController
    from agentic.governance import AuditLogger as Logger

    assert Logger is AuditLogger
    log = Logger()
    calls = []

    @function_tool(needs_approval=True)
    def save(value: str):
        calls.append(value)

    plugin = GovernancePlugin(
        audit=log, hitl=HITLController(lambda req: True), token_budget=TokenBudget(max_total=1)
    )
    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[ToolCall("save", {"value": "ok"}, "c")]),
            ModelResponse(text="done"),
            ModelResponse(text="over", usage=ModelUsage(input_tokens=2)),
            ModelResponse(text="override", usage=ModelUsage(input_tokens=2)),
        ]
    )
    runtime = AgentRuntime(Agent("test", model=model, tools=[save]), plugins=[plugin])
    assert run(runtime.run("save")).final_output == "done"
    assert calls == ["ok"] and any(e.name == "run.completed" for e in log.events)
    with pytest.raises(BudgetExceeded):
        run(runtime.run("over"))
    assert (
        run(runtime.run("override", token_budget=TokenBudget(max_total=2))).final_output
        == "override"
    )


def test_memory_plugin_history():
    from agentic.memory import ContextCompressor, InMemoryLongTermMemory, MemoryPlugin, Session
    from agentic.protocol import Message

    session = InMemorySession()
    assert isinstance(session, Session)
    store = InMemoryLongTermMemory()
    history = [
        Message("user", "old"),
        Message("assistant", "old answer"),
        Message("user", "recent"),
        Message("assistant", "last"),
    ]
    run(session.add_items(history))
    run(store.store("a", "blue bicycle"))
    run(store.store("b", "unrelated"))

    def generate(messages, tools, *, system):
        summary, recent, last, reference, query = messages
        assert "Conversation summary (2 messages)" in summary.content
        assert "old answer" in summary.content
        assert [recent, last] == history[2:]
        assert "blue bicycle" in reference.content and "unrelated" not in reference.content
        assert query.content == "bicycle"
        return ModelResponse(text="blue")

    agent = Agent("memory", model=CallableModel(generate))
    runtime = AgentRuntime(
        agent, session=session, plugins=[MemoryPlugin(store, ContextCompressor(3))]
    )
    assert run(runtime.run("bicycle")).final_output == "blue"
    assert run(session.get_items()) == history + [
        Message("user", "bicycle"),
        Message("assistant", "blue"),
    ]
    assert run(session.get_items(0)) == []
    assert run(session.pop_item()).content == "blue"


def test_policy_checks_follow_handoff_and_prevent_session_writes():
    from agentic import GuardrailFunctionOutput, PolicyPlugin
    from agentic.guardrails import (
        InputGuardrailTripwireTriggered,
        OutputGuardrailTripwireTriggered,
    )

    seen = []

    class Check:
        async def __call__(self, context, agent, value):
            seen.append((agent.name, value))
            return GuardrailFunctionOutput(value, value == "blocked")

    target = Agent("target", model=ScriptedModel([ModelResponse(text="blocked")]))
    entry = Agent(
        "entry", model=ScriptedModel([ModelResponse(handoff="target")]), handoffs=[handoff(target)]
    )
    session = InMemorySession()
    runtime = AgentRuntime(entry, session=session, plugins=[PolicyPlugin((Check(),), (Check(),))])
    with pytest.raises(InputGuardrailTripwireTriggered, match="Check: blocked"):
        run(runtime.run("blocked"))
    with pytest.raises(OutputGuardrailTripwireTriggered, match="Check: blocked"):
        run(runtime.run("ok"))
    assert seen == [("entry", "blocked"), ("entry", "ok"), ("target", "blocked")]
    assert [m.content for m in run(session.get_items())] == ["ok"]
    assert not entry.input_guardrails and not target.output_guardrails


def test_retry_plugin_counts_attempts_and_respects_run_override():
    from agentic import PolicyPlugin
    from agentic.retry import RetryPolicy
    from agentic.state import RunState

    calls = []

    def generate(*args, **kwargs):
        calls.append(1)
        if len(calls) < 3:
            raise TimeoutError
        return ModelResponse(text="done")

    runtime = AgentRuntime(
        Agent("test", model=CallableModel(generate)),
        plugins=[
            PolicyPlugin(retry_policy=RetryPolicy(1)),
        ],
    )
    with pytest.raises(TimeoutError):
        run(runtime.run("first", retry_policy=RetryPolicy(0)))
    assert len(calls) == 1
    result = run(runtime.run("second"))
    assert isinstance(result.state, RunState)
    assert result.usage["retries"] == 1
    assert run(runtime.run("third")).usage["retries"] == 0


def test_invalid_policies_fail_before_execution():
    from agentic import PolicyPlugin, RetryPolicy

    with pytest.raises(ValueError, match="max_retries"):
        RetryPolicy(-1)
    with pytest.raises(TypeError, match="input_guardrails"):
        PolicyPlugin(input_guardrails=(None,))


def test_tool_batch_resumes_twice_without_replaying_or_skipping_calls():
    from agentic import ToolPlugin

    seen = []

    async def review(context, agent, call):
        return call.id in {"2", "3"}

    @function_tool(needs_approval=review)
    def echo(value: int):
        return value

    class Executor:
        async def execute(self, tool, arguments, *, context):
            seen.append(arguments["value"])
            return await tool.invoke(arguments, context=context)

    calls = [ToolCall("echo", {"value": n}, str(n)) for n in range(1, 5)]
    model = ScriptedModel([ModelResponse(tool_calls=calls), ModelResponse(text="ok")])
    session = InMemorySession()
    runtime = AgentRuntime(
        Agent("a", model=model), session=session, plugins=[ToolPlugin(echo, executor=Executor())]
    )
    state = run(runtime.run("start")).state
    assert state.paused and seen == [1]
    with pytest.raises(ValueError, match="does not match"):
        run(runtime.run(ApprovalDecision("3", True), state=state))
    assert state.paused and seen == [1]
    run(runtime.run(ApprovalDecision("2", True), state=state))
    assert state.paused and seen == [1, 2]
    result = run(runtime.run(ApprovalDecision("3", True), state=state))
    assert result.final_output == "ok" and result.usage["tool_calls"] == 4
    assert seen == [1, 2, 3, 4]
    history = run(session.get_items())
    assert history == state.history
    assert [m.role for m in history] == [
        "user",
        "assistant",
        "tool",
        "tool",
        "tool",
        "tool",
        "assistant",
    ]
    assert [m.tool_call_id for m in history[2:-1]] == ["1", "2", "3", "4"]


def test_resumed_tool_checks_permissions_before_executor_override():
    from types import SimpleNamespace

    from agentic import ToolPlugin

    @function_tool(needs_approval=True, permissions={"write"})
    def save():
        raise AssertionError("should use override")

    class Executor:
        async def execute(self, tool, arguments, *, context):
            return "stored"

    context = SimpleNamespace(permissions={"write"})
    model = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("save", {}, "s")]), ModelResponse(text="ok")]
    )
    runtime = AgentRuntime(Agent("a", model=model), plugins=[ToolPlugin(save)])
    state = run(runtime.run("start", context=context)).state
    approval = ApprovalDecision("s", True)
    with pytest.raises(PermissionError, match="write"):
        run(runtime.run(approval, state=state, tool_executor=Executor()))
    assert state.paused and state.usage["tool_calls"] == 0
    run(runtime.run(approval, state=state, context=context, tool_executor=Executor()))
    assert state.history[-2].content == "stored"


def test_model_plugin_registry_handoff_and_explicit_overrides():
    from agentic import ModelPlugin, ModelRouter
    from agentic.models.registry import ModelRegistry

    registry = ModelRegistry()
    registry.register("entry", ScriptedModel([ModelResponse(handoff="b")]))
    registry.register("special", ScriptedModel([ModelResponse(text="routed")]))
    target = Agent("b", metadata={"model_route": "special"})
    agent = Agent("a", handoffs=[handoff(target)])
    runtime = AgentRuntime(agent, plugins=[ModelPlugin(registry, "entry")])
    assert run(runtime.run("go")).final_output == "routed"
    explicit = ScriptedModel([ModelResponse(text="direct")])
    assert run(runtime.run("go", model=explicit)).final_output == "direct"
    router = ModelRouter(default=ScriptedModel([ModelResponse(text="router")]))
    assert run(runtime.run("go", model_router=router)).final_output == "router"
    assert agent.metadata == {} and target.model is None


def test_async_model_provider_and_handoff_limit_across_approval():
    from agentic import ModelPlugin, RuntimeConfig

    @function_tool(needs_approval=True)
    def confirm():
        return "ok"

    a = Agent("a")
    b = Agent("b", tools=[confirm], metadata={"model_route": "b"})
    a.add_handoff(b)
    b.add_handoff(a)
    models = {
        "a": ScriptedModel([ModelResponse(handoff="b")]),
        "b": ScriptedModel(
            [ModelResponse(tool_calls=[ToolCall("confirm", {}, "id")]), ModelResponse(handoff="a")]
        ),
    }
    seen = []

    class Provider:
        async def get_model(self, name):
            seen.append(name)
            return models[name]

    runtime = AgentRuntime(
        a, plugins=[ModelPlugin(Provider(), "a")], config=RuntimeConfig(max_handoffs=1)
    )
    state = run(runtime.run("go")).state
    assert state.paused and state.to_dict()["handoffs"] == 1
    with pytest.raises(RuntimeError, match="Maximum handoffs"):
        run(runtime.run(ApprovalDecision("id", True), state=state))
    assert seen == ["a", "b", "b"] and state.handoffs == 1


def test_model_resolution_error_recorded_without_turn_or_fallback():
    from agentic import ModelPlugin, ModelRegistry, RunState

    audit = AuditLogger()
    agent = Agent("a", model=ScriptedModel([]), metadata={"model_route": "missing"})
    runtime = AgentRuntime(agent, audit=audit, plugins=[ModelPlugin(ModelRegistry())])
    state = RunState("go")
    with pytest.raises(LookupError, match="missing") as error:
        run(runtime.run("go", state=state))
    assert state.error is error.value and state.turn == 0
    assert audit.events[-1].name == "run.error"
    with pytest.raises(TypeError, match="generate"):
        run(runtime.run("go", model=object()))


def test_sqlite_session_plugin_round_trip_and_isolation(tmp_path):
    from agentic import SessionPlugin, SQLiteSession
    from agentic.memory.session_settings import SessionSettings

    @function_tool
    def echo(value: str):
        return value

    db = tmp_path / "history.sqlite"
    plugin = SessionPlugin.sqlite(db, lambda req: req.options["context"])
    call = ToolCall("echo", {"value": "hello"}, "c1")
    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[call]),
            ModelResponse(text="done"),
            ModelResponse(text="other"),
            ModelResponse(text="again"),
        ]
    )
    runtime = AgentRuntime(Agent("a", tools=[echo], model=model), plugins=[plugin])
    first = run(runtime.run("start", context="a"))
    other = run(runtime.run("second", context="b"))
    assert [m.content for m in other.state.history] == ["second", "other"]
    again = run(runtime.run("next", context="a"))
    assert again.state.history[:-2] == first.state.history
    assert again.state.history[1].metadata["tool_calls"] == [call]
    session = SQLiteSession("a", db, session_settings=SessionSettings(limit=2))
    try:
        assert run(session.get_items()) == again.state.history[-2:]
        assert run(session.get_items(0)) == []
        assert run(session.pop_item()) == again.state.history[-1]
        run(session.clear_session())
        legacy = {"role": "user", "content": "old"}
        run(session.add_items([legacy]))
        assert run(session.get_items()) == [legacy]
    finally:
        session.close()
    db.unlink()


def test_session_plugin_error_cleanup_and_override():
    from contextlib import asynccontextmanager

    from agentic import SessionPlugin

    events = []

    @asynccontextmanager
    async def open_session(request):
        events.append("open")
        try:
            yield InMemorySession()
        finally:
            events.append("closed")

    runtime = AgentRuntime(Agent("a"), plugins=[SessionPlugin(open_session)])
    with pytest.raises(ValueError, match="No model"):
        run(runtime.run("failed"))
    explicit = InMemorySession(session_settings={"limit": 1})
    run(runtime.run("ok", session=explicit, model=ScriptedModel([ModelResponse(text="yes")])))
    assert events == ["open", "closed"]
    assert [m.content for m in run(explicit.get_items())] == ["yes"]
    with pytest.raises(ValueError, match="persistent"):
        SessionPlugin.sqlite(":memory:", lambda req: "x")


def test_tracing_plugin_overrides_and_legacy_imports():
    from agentic import TracingPlugin
    from agentic.tracing import TracingConfig
    from agentic.tracing.config import TracingConfig as LegacyConfig

    assert LegacyConfig is TracingConfig
    plugin = TracingPlugin()
    runtime_tracer, override = Tracer(), Tracer()
    agent = Agent("a", model=ScriptedModel([ModelResponse(text="ok") for _ in range(4)]))
    runtime = AgentRuntime(agent, plugins=[plugin])
    run(runtime.run("one", run_id="r1"))
    run(runtime.run("two", tracing_config={"include_task_and_turn_spans": False}))
    configured = AgentRuntime(agent, tracer=runtime_tracer, plugins=[plugin])
    run(configured.run("three"))
    run(configured.run("four", tracer=override))
    assert plugin.tracer.spans[0].attributes == {"agent": "a", "turn": 1, "run_id": "r1"}
    for tracer in (plugin.tracer, runtime_tracer, override):
        assert len(tracer.spans) == 1 and tracer.spans[0].ended


def test_trace_processors_isolate_failures_and_end_once(caplog):
    from agentic import TracingPlugin

    events = []

    class Broken:
        def on_span_start(self, span):
            raise RuntimeError("start failed")

        def on_span_end(self, span):
            raise RuntimeError("end failed")

    class Recorder:
        def on_span_start(self, span):
            events.append("started")

        def on_span_end(self, span):
            events.append(span.error)

    def fail(*args, **kwargs):
        raise ValueError("model failed")

    tracer = Tracer([Broken(), Recorder()])
    runtime = AgentRuntime(Agent("a", model=CallableModel(fail)), plugins=[TracingPlugin(tracer)])
    with pytest.raises(ValueError, match="model failed"):
        run(runtime.run("x"))
    tracer.end(tracer.spans[0])
    assert events == ["started", "model failed"]
    assert "start failed" in caplog.text and "end failed" in caplog.text


def test_cancelled_turn_closes_trace_and_propagates_cancellation():
    from agentic import TracingPlugin

    async def scenario():
        started = asyncio.Event()

        async def wait(*args, **kwargs):
            started.set()
            await asyncio.Future()

        plugin = TracingPlugin()
        runtime = AgentRuntime(Agent("a", model=CallableModel(wait)), plugins=[plugin])
        task = asyncio.create_task(runtime.run("x"))
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        (span,) = plugin.tracer.spans
        assert span.ended and span.error == "CancelledError"

    run(scenario())


def test_evaluation_plugin_waits_for_approval_and_keeps_cases_local():
    from agentic import EvaluationCase, EvaluationPlugin

    @function_tool(needs_approval=True)
    def confirm():
        return "ok"

    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[ToolCall("confirm", {}, "id")]),
            ModelResponse(text="done"),
            ModelResponse(text="next"),
        ]
    )
    runtime = AgentRuntime(Agent("a", tools=[confirm], model=model), plugins=[EvaluationPlugin()])
    case = EvaluationCase("approval", "start", "done")
    paused = run(runtime.run(case.input, evaluation_case=case))
    assert paused.evaluation is None and paused.state.paused
    assert "evaluation_case" not in paused.state.to_dict()["pending_approvals"][0]
    result = run(runtime.run(ApprovalDecision("id", True), state=paused.state))
    assert result.evaluation.passed and result.evaluation.case_name == "approval"
    assert run(runtime.run("next")).evaluation is None


def test_evaluation_batch_uses_runtime_and_preserves_partial_scores():
    from agentic import ModelPlugin, ModelRegistry
    from agentic.evaluation import EvaluationRunner as LegacyRunner
    from agentic.testing import CallableEvaluator, EvaluationCase, EvaluationRunner

    assert LegacyRunner is EvaluationRunner
    models = ModelRegistry()
    models.register("test", ScriptedModel([ModelResponse(text="a"), ModelResponse(text="b")]))
    runtime = AgentRuntime(Agent("a"), plugins=[ModelPlugin(models, "test")])

    async def quality(case, actual, result):
        return 0.8 if actual == "b" else float("nan")

    scoring = EvaluationRunner(
        [
            CallableEvaluator("quality", quality),
            CallableEvaluator("valid", lambda case, actual, result: bool(actual)),
        ],
        threshold=0.8,
    )
    report = run(
        scoring.run(runtime, [EvaluationCase("first", "x"), EvaluationCase("second", "y")])
    )
    first, second = report.results
    assert first.actual == "a" and "quality" in first.error and not first.passed
    assert first.scores == {"valid": 1.0} and second.passed
    assert report.metrics == {"cases": 2.0, "pass_rate": 0.5, "valid": 1.0, "quality": 0.4}
    with pytest.raises(ValueError, match="reserved"):
        EvaluationRunner([CallableEvaluator("cases", quality)])
    with pytest.raises(ValueError, match="Duplicate"):
        EvaluationRunner([CallableEvaluator("q", quality), CallableEvaluator("q", quality)])


def test_named_handoff_resolves_each_hop_without_mutation():
    from agentic import HandoffPlugin

    seen = []
    agents = {
        "middle": Agent("middle", model=ScriptedModel([ModelResponse(handoff="last")])).add_handoff(
            "last"
        ),
        "last": Agent("last", model=ScriptedModel([ModelResponse(text="done")])),
    }

    class Registry:
        async def get(self, name):
            seen.append(name)
            return agents[name]

    entry = Agent(
        "entry",
        model=ScriptedModel([ModelResponse(handoff="middle"), ModelResponse(handoff="last")]),
    ).add_handoff("middle")
    runtime = AgentRuntime(entry, plugins=[HandoffPlugin(Registry())])
    assert run(runtime.run("go")).last_agent is agents["last"]
    with pytest.raises(ValueError, match="Unknown handoff"):
        run(runtime.run("forbidden"))
    assert seen == ["middle", "last"]
    assert entry.handoffs[0].agent == "middle" and agents["middle"].handoffs[0].agent == "last"


def test_workspace_tools_require_permission_and_approval(tmp_path):
    from types import SimpleNamespace

    from agentic import LocalSandbox, ToolPlugin, WorkspaceToolProvider

    workspace = LocalSandbox(tmp_path)
    workspace.write_text("folder/note.txt", "before")
    readonly = WorkspaceToolProvider(workspace)
    assert [tool.name for tool in readonly.as_function_tools()] == ["workspace_read"]
    args = {"path": "folder/note.txt", "text": "after 文"}
    calls = [
        ToolCall("workspace_write", args, "w"),
        ToolCall("workspace_read", {"path": args["path"]}, "r"),
    ]
    model = ScriptedModel([ModelResponse(tool_calls=calls), ModelResponse(text="done")])
    agent = Agent("editor", model=model)
    runtime = AgentRuntime(
        agent, plugins=[ToolPlugin(WorkspaceToolProvider(workspace, writable=True))]
    )
    context = SimpleNamespace(permissions={"workspace:read", "workspace:write"})
    paused = run(runtime.run("edit", context=context))
    assert paused.state.paused and workspace.read_text(args["path"]) == "before"
    decision = ApprovalDecision("w", True)
    with pytest.raises(PermissionError, match="workspace:write"):
        run(runtime.run(decision, state=paused.state))
    assert workspace.read_text(args["path"]) == "before"
    result = run(runtime.run(decision, state=paused.state, context=context))
    assert result.state.history[-2].content == "after 文"
    assert result.usage["tool_calls"] == 2 and not agent.tools
    with pytest.raises(ValueError, match="escapes"):
        run(readonly.as_function_tools()[0].invoke({"path": "../outside"}))


def test_workspace_legacy_types_process_and_resume(tmp_path):
    import sys

    from agentic import CommandResult, LocalSandbox
    from agentic.sandbox import WindowsLocalSandboxSession
    from agentic.sandbox.core import LocalSandbox as Core
    from agentic.sandbox.local_simple import LocalSandbox as Simple
    from agentic.sandbox.sandboxes.windows_local import ExecResult

    assert LocalSandbox is Core is Simple and ExecResult is CommandResult
    session = WindowsLocalSandboxSession(workspace_root=str(tmp_path))
    session.write_text("work/note.txt", content="hello")
    resumed = WindowsLocalSandboxSession.from_state(session.state())
    command = f'"{sys.executable}" -c "print(open(\'note.txt\').read()); raise SystemExit(7)"'
    result = run(resumed.exec(command, cwd="work"))
    assert result.output.strip() == "hello" and result.returncode == 7
    with pytest.raises(ValueError, match="escapes"):
        run(resumed.exec(command, cwd=".."))
    with pytest.raises(ValueError, match="root"):
        resumed.remove(".")


def test_buffered_sessions_legacy_keywords_and_drain():
    from agentic import RealtimeSession, VoiceSession
    from agentic.realtime.core import RealtimeEvent, RealtimeSession as LegacyRealtime
    from agentic.voice.core import AudioFrame, VoiceSession as LegacyVoice

    assert LegacyVoice is VoiceSession and LegacyRealtime is RealtimeSession

    async def scenario():
        async with VoiceSession() as voice, RealtimeSession() as events:
            await voice.send(frame=AudioFrame(b"a"))
            await voice.send(frame=AudioFrame(b"b"))
            await events.send(event=RealtimeEvent("ready"))
        assert voice.closed and events.closed and len(voice.frames) == 2
        assert (await voice.receive()).data == b"a"
        assert (await voice.receive()).data == b"b"
        assert await voice.receive() is None
        assert (await events.receive()).type == "ready"
        with pytest.raises(RuntimeError, match="session closed"):
            await events.send(RealtimeEvent("late"))
        with pytest.raises(RuntimeError, match="session closed"):
            await voice.send(AudioFrame(b"late"))

    run(scenario())


def test_voice_and_realtime_plugins_resume_once():
    from agentic import AudioFrame, RealtimePlugin, RealtimeSession, VoicePlugin, VoiceSession

    @function_tool(needs_approval=True)
    def approve():
        return "ok"

    async def transcribe(frame):
        assert frame.data == b"input"
        return "transcript"

    events, output, history = RealtimeSession(), VoiceSession(), InMemorySession()
    model = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("approve", {}, "c")]), ModelResponse(text="answer")]
    )
    runtime = AgentRuntime(
        Agent("a", tools=[approve], model=model),
        session=history,
        plugins=[
            RealtimePlugin(events),
            VoicePlugin(transcribe, lambda text: AudioFrame(text.encode()), output),
        ],
    )
    paused = run(runtime.run(AudioFrame(b"input"), run_id="voice1"))
    assert paused.state.paused and not output.frames
    assert run(history.get_items())[0].content == "transcript"
    result = run(runtime.run(ApprovalDecision("c", True), state=paused.state, run_id="voice1"))
    assert result.final_output == "answer" and output.frames == [AudioFrame(b"answer")]
    assert [e.type for e in events.events] == [
        "run.started",
        "run.paused",
        "run.resumed",
        "run.completed",
    ]
    assert all(e.data["run_id"] == "voice1" for e in events.events)
    assert events.events[-1].data["usage"]["tool_calls"] == 1


def test_voice_errors_and_realtime_cancellation():
    from agentic import AudioFrame, RealtimePlugin, RealtimeSession, VoicePlugin

    events = RealtimeSession()
    runtime = AgentRuntime(
        Agent("a"), plugins=[RealtimePlugin(events), VoicePlugin(lambda frame: None)]
    )
    with pytest.raises(TypeError, match="transcribe"):
        run(runtime.run(AudioFrame(b"x")))
    assert events.events[-1].data["error"] == "TypeError"

    async def cancel(frame):
        raise asyncio.CancelledError

    runtime = AgentRuntime(Agent("a"), plugins=[RealtimePlugin(events), VoicePlugin(cancel)])
    with pytest.raises(asyncio.CancelledError):
        run(runtime.run(AudioFrame(b"x")))
    assert events.events[-1].type == "run.cancelled"
    run(events.close())
    result = run(runtime.run("text", model=ScriptedModel([ModelResponse(text="ok")])))
    assert result.final_output == "ok"


def test_result_plugin_approval_replay_and_listener_isolation(caplog):
    from agentic import ResultPlugin, RunResultBase
    from agentic.items import ToolCallItem
    from agentic.result import RunResult as CanonicalResult
    from agentic.stream_events import RunItemStreamEvent

    seen = []
    attempts = []

    def broken(event):
        if isinstance(event.item, ToolCallItem):
            event.item.data.arguments["value"] = 999
            raise ValueError("observer failed")

    async def record(event):
        seen.append(event)

    @function_tool(needs_approval=True)
    def echo(value: int):
        attempts.append(value)
        return value

    call = ToolCall("echo", {"value": 7}, "c")
    model = ScriptedModel([ModelResponse(tool_calls=[call]), ModelResponse(text="done")])
    runtime = AgentRuntime(
        Agent("a", tools=[echo], model=model), plugins=[ResultPlugin((broken, record))]
    )
    paused = run(runtime.run("go"))
    assert not paused.events and not seen
    result = run(runtime.run(ApprovalDecision("c", True), state=paused.state, run_id="resume"))
    assert CanonicalResult is RunResult and isinstance(result, RunResultBase)
    assert attempts == [7] and result.new_items == [call, 7]
    assert [event.name for event in seen] == [
        "tool_called",
        "tool_output",
        "message_output_created",
    ]
    assert all(isinstance(e, RunItemStreamEvent) and e.run_id == "resume" for e in seen)
    assert "observer failed" in caplog.text

    async def replay():
        return [event async for event in result.stream_events()]

    assert run(replay()) == seen == list(result.events)


def test_result_plugin_handoff_and_request_isolation():
    from agentic import ResultPlugin

    target = Agent("target", model=ScriptedModel([ModelResponse(text="ok")]))
    agent = Agent(
        "start", model=ScriptedModel([ModelResponse(handoff="target"), ModelResponse(text="next")])
    ).add_handoff(target)
    runtime = AgentRuntime(agent, plugins=[ResultPlugin()])
    first = run(runtime.run("one"))
    second = run(runtime.run("two"))
    assert [event.name for event in first.events] == [
        "handoff_requested",
        "handoff_occured",
        "message_output_created",
    ]
    assert [event.item.data for event in second.events] == ["next"]
    assert first.new_items == [{"type": "handoff", "from": "start", "to": "target"}]


def test_registry_builds_isolated_plugins_in_selected_order():
    from agentic import PluginRegistry, ResultPlugin, TracingPlugin

    registry = PluginRegistry().register("tracing", TracingPlugin).register("results", ResultPlugin)
    agent = Agent("a", model=ScriptedModel([ModelResponse(text="ok")]))
    first = AgentRuntime(agent, plugins=registry)
    second = AgentRuntime(agent, plugins=registry)
    assert run(first.run("go")).events[0].item.data == "ok"
    assert len(first.pipeline.plugins[0].tracer.spans) == 1
    assert not second.pipeline.plugins[0].tracer.spans
    assert [p.name for p in registry.build("results", "tracing")] == ["results", "tracing"]
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register("results", ResultPlugin)
    with pytest.raises(LookupError, match="Unknown"):
        registry.build("missing")
    with pytest.raises(TypeError, match="Factory"):
        PluginRegistry().register("wrong", ResultPlugin).build()


def test_core_has_no_full_distribution_imports_or_duplicate_modules():
    import ast
    from pathlib import Path

    import agentic

    root = Path(agentic.__file__).parent
    definitions = {}
    for source in root.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(item.name.split(".")[0] == "agents" for item in node.names), source
            elif isinstance(node, ast.ImportFrom) and not node.level:
                assert node.module.split(".")[0] != "agents", source
        if tree.body and source.name != "__init__.py":
            signature = ast.dump(tree)
            assert signature not in definitions, (source, definitions.get(signature))
            definitions[signature] = source


def test_async_storage_and_trace_compatibility(tmp_path):
    from agentic import Message, SQLiteSession
    from agentic.extensions.memory.async_sqlite_session import AsyncSQLiteSession
    from agentic.tracing.util import gen_span_id, gen_trace_id

    db = tmp_path / "shared.sqlite"
    session = AsyncSQLiteSession("one", db)
    message = Message("user", "test")
    try:
        run(session.add_items([message]))
    finally:
        run(session.close())
    reopened = SQLiteSession("one", db)
    try:
        assert run(reopened.get_items()) == [message]
    finally:
        reopened.close()
    assert gen_span_id().startswith("span_") and gen_trace_id() != gen_trace_id()


def test_legacy_protocol_constructors_feed_current_runner():
    from agentic import Message, ModelUsage, protocols

    assert protocols.Message is Message and protocols.ModelUsage is ModelUsage
    call = protocols.ToolCall("call-1", "echo", {"value": "ok"})
    assert isinstance(call, ToolCall) and call.id == "call-1" and call.name == "echo"
    reply = protocols.ModelResponse(Message("assistant", "done"))
    agent = Agent("legacy", model=ScriptedModel([reply]))
    assert run(Runner.run(agent, "go")).final_output == "done"


def test_context_repair_and_concurrent_runs():
    from pydantic import BaseModel

    from agentic import RunContext, RuntimeComponents, ToolContext, current_tool_context

    class Amount(BaseModel):
        n: int

    @function_tool
    async def scale(ctx: ToolContext[int], amount: Amount, context: str):
        await asyncio.sleep(0)
        assert current_tool_context() is ctx and ctx.tool_call_id == "second"
        ctx.run.shared["label"] = context
        return amount.n * ctx.context

    async def instructions(scope):
        return scope.shared.get("label", "start")

    async def repair(scope, exc):
        assert isinstance(exc, ValueError) and scope.tool_call_id == "first"
        return "retry with an integer"

    class FeedbackModel:
        async def generate(self, messages, tools, *, system):
            assert set(tools[0]["parameters"]["properties"]) == {"context", "amount"}
            if messages[-1].role == "user":
                return ModelResponse(tool_calls=[ToolCall("scale", {"ctx": 42}, "first")])
            if messages[-1].content == "retry with an integer":
                assert system == "start"
                args = {"amount": {"n": "3"}, "context": messages[0].content}
                return ModelResponse(tool_calls=[ToolCall("scale", args, "second")])
            return ModelResponse(text=f"{system}:{messages[-1].content}")

    async def factory(**kwargs):
        return RunContext(**kwargs)

    runtime = AgentRuntime(
        Agent("a", instructions, [scale], model=FeedbackModel()),
        components=RuntimeComponents(context_factory=factory, tool_error_handler=repair),
    )

    async def both():
        return await asyncio.gather(runtime.run("a", context=2), runtime.run("b", context=5))

    assert [r.final_output for r in run(both())] == ["a:6", "b:15"]
    with pytest.raises(ValueError, match="Invalid arguments"):
        run(scale.invoke({"amount": {"n": 2}, "context": "ok", "ctx": 9}))


def test_context_handoff_approval_and_rebinding():
    from agentic import RunContext, ToolContext

    @function_tool
    def remember(ctx: RunContext):
        ctx.shared["marker"] = "private-marker"
        return "ready"

    @function_tool(needs_approval=True)
    def finish(ctx: ToolContext):
        assert ctx.run.shared["marker"] == "private-marker"
        assert (ctx.run.agent.name, ctx.run.turn, ctx.run.run_id) == ("b", 3, "original")
        return ctx.context

    b = Agent("b", tools=[finish])
    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[ToolCall("remember", {})]),
            ModelResponse(handoff="b"),
            ModelResponse(tool_calls=[ToolCall("finish", {}, "id")]),
            ModelResponse(text="done"),
        ]
    )
    runtime = AgentRuntime.in_memory(
        Agent("a", tools=[remember], handoffs=[handoff(b)]), model=model
    )
    state = run(runtime.run("go", context="old-secret", run_id="original")).state
    assert "old-secret" not in repr(state.to_dict())
    result = run(runtime.run(ApprovalDecision("id", True), state=state, context="new"))
    assert result.state.history[-2].content == "new"
    assert "private-marker" not in repr(run(runtime.session.get_items()))
    assert "private-marker" not in repr(state.to_dict())


def test_replace_engine_registry_protocol_tool_and_router():
    from agentic import RuntimeComponents, ToolPlugin, ToolRegistry, current_tool_context

    events = []

    class Echo:
        name = "echo"

        def schema(self):
            return {"name": self.name}

        async def invoke(self, arguments, *, context):
            events.append(current_tool_context().tool_call_id)
            return context

    class Registry(ToolRegistry):
        def resolve(self, name):
            events.append(name)
            return super().resolve(name)

    class Engine:
        async def run(self, agent, input, **options):
            events.append(agent.name)
            return await Runner.run(agent, input, **options)

        def close(self):
            events.append("closed")

    class Router:
        def resolve(self, agent, context):
            return model

    model = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("echo", {}, "cid")]), ModelResponse(text="ok")]
    )
    runtime = AgentRuntime(
        Agent("a"),
        model_router=Router(),
        plugins=[ToolPlugin(Echo())],
        components=RuntimeComponents(tool_registry_factory=Registry),
        engine=Engine(),
    ).with_agent(Agent("b"))
    result = run(runtime.run("start", context="value"))
    assert result.state.history[-2].content == "value"
    run(runtime.aclose())
    run(runtime.aclose())
    assert events == ["b", "echo", "cid", "closed"]


@pytest.mark.parametrize("failure", [PermissionError, asyncio.CancelledError])
def test_tool_scope_reset_on_abort(failure):
    from agentic import current_tool_context

    @function_tool
    def stop():
        assert current_tool_context().tool_name == "stop"
        raise failure()

    async def scenario():
        model = ScriptedModel([ModelResponse(tool_calls=[ToolCall("stop", {})])])
        with pytest.raises(failure):
            await Runner.run(
                Agent("a", tools=[stop], model=model),
                "go",
                tool_error_handler=lambda *_: pytest.fail("abort must propagate"),
            )
        assert current_tool_context() is None

    run(scenario())


def test_context_window_dynamic_tools_and_unknown_recovery():
    from agentic import ContextPlugin, ContextWindow, RunContext, UnknownToolError
    from agentic.agent import Message

    @function_tool(enabled=lambda scope: not scope.shared.get("ready", False))
    def prepare(ctx: RunContext):
        ctx.shared["ready"] = True
        return "prepared"

    @function_tool(enabled=lambda scope: scope.shared.get("ready", False))
    def finish():
        return 42

    class AdaptiveModel:
        async def generate(self, messages, tools, *, system):
            assert messages[0].content == "new"
            assert len(messages) % 2 == 1
            name = tools[0]["name"]
            last = messages[-1].content
            if last == 42:
                return ModelResponse(text=str(last))
            if last == "new":
                name = "typo"
            elif last == "choose again":
                assert name == "prepare"
            else:
                assert last == "prepared" and name == "finish"
            return ModelResponse(tool_calls=[ToolCall(name, {}, name)])

    def recover(scope, error):
        assert isinstance(error, UnknownToolError) and scope.tool_name == "typo"
        return "choose again"

    runtime = AgentRuntime.in_memory(
        Agent("a", tools=[prepare, finish], model=AdaptiveModel()),
        plugins=[ContextPlugin(ContextWindow(1))],
    )
    run(runtime.session.add_items([Message("user", "old"), Message("assistant", "prior")]))
    result = run(runtime.run("new", tool_error_handler=recover))
    assert result.final_output == "42" and result.usage["retries"] == 0
    assert len(run(runtime.session.get_items())) == 10
    assert result.state.history[0].content == "old"


def test_tool_visibility_snapshot_and_resume_policy():
    from agentic import RunContext, ToolPlugin

    @function_tool
    def unlock(ctx: RunContext):
        ctx.shared["open"] = True

    @function_tool(enabled=lambda scope: scope.shared.get("open", False))
    def restricted():
        pytest.fail("not offered this turn")

    model = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("unlock", {}), ToolCall("restricted", {})])]
    )
    with pytest.raises(PermissionError, match="disabled"):
        run(Runner.run(Agent("a", tools=[unlock, restricted], model=model), "go"))

    @function_tool(needs_approval=True)
    def save():
        return "saved"

    async def policy(scope, tool):
        return scope.context == "authorized"

    model = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("save", {}, "s")]), ModelResponse(text="ok")]
    )
    runtime = AgentRuntime(Agent("a", model=model), plugins=[ToolPlugin(save, policy=policy)])
    state = run(runtime.run("go", context="authorized")).state
    decision = ApprovalDecision("s", True)
    with pytest.raises(PermissionError, match="disabled"):
        run(runtime.run(decision, state=state))
    assert state.paused and not state.usage["tool_calls"]
    assert run(runtime.run(decision, state=state, context="authorized")).final_output == "ok"


def test_context_builder_override_and_validation():
    from agentic import ContextPlugin, ContextWindow, ModelInput

    class Builder:
        def build(self, scope, messages):
            messages.clear()
            return ModelInput(messages, scope.context)

    class Model:
        async def generate(self, messages, tools, *, system):
            assert not messages
            return ModelResponse(text=system)

    with pytest.raises(ValueError):
        ContextWindow(0)
    runtime = AgentRuntime(Agent("a", model=Model()), plugins=[ContextPlugin(ContextWindow())])
    result = run(runtime.run("input", context="custom", context_builder=Builder()))
    assert result.final_output == "custom" and result.state.history[0].content == "input"


def test_context_window_keeps_retrieval_and_summary_out_of_session():
    from agentic import ContextPlugin, ContextWindow
    from agentic.agent import Message
    from agentic.memory import ContextCompressor, InMemoryLongTermMemory, MemoryPlugin

    class Model:
        async def generate(self, messages, tools, *, system):
            summary, reference, query = messages
            assert "Conversation summary" in summary.content
            assert "tea 12" in reference.content
            return ModelResponse(text=query.content)

    memory = InMemoryLongTermMemory()
    run(memory.store("price", "tea 12"))
    runtime = AgentRuntime.in_memory(
        Agent("a", model=Model()),
        plugins=[MemoryPlugin(memory, ContextCompressor(2)), ContextPlugin(ContextWindow(1))],
    )
    run(
        runtime.session.add_items(
            [Message("user", "old"), Message("assistant", "ok"), Message("user", "prior")]
        )
    )
    assert run(runtime.run("tea")).final_output == "tea"
    assert [m.content for m in run(runtime.session.get_items())] == [
        "old",
        "ok",
        "prior",
        "tea",
        "tea",
    ]


def test_approved_tool_mapping_and_structured_answer_repair():
    from pydantic import BaseModel

    from agentic import JsonOutput, OutputPlugin, ResultPlugin, ToolPlugin

    class Invoice(BaseModel):
        total: int

    calls = []
    checked = []

    @function_tool(needs_approval=True)
    def charge():
        calls.append("charged")
        return {"amount": 17, "private": "internal-secret"}

    async def mapper(ctx, value):
        assert ctx.tool_call_id == "pay"
        return value["amount"]

    class Model:
        async def generate(self, messages, tools, *, system):
            assert "total" in system and "internal-secret" not in repr(messages)
            if len(messages) == 1:
                return ModelResponse(tool_calls=[ToolCall("charge", {}, "pay")])
            if messages[-1].role == "tool":
                assert messages[-1].content == 17
                return ModelResponse(text='{"total":"bad"}')
            assert not tools and "bad" in messages[-2].content
            return ModelResponse(text=f'{{"total":{messages[-3].content}}}')

    agent = Agent("cashier", model=Model(), output_guardrails=[lambda c, a, v: checked.append(v)])
    runtime = AgentRuntime.in_memory(
        agent,
        plugins=[
            ToolPlugin(charge, output_mapper=mapper),
            OutputPlugin(JsonOutput(Invoice)),
            ResultPlugin(),
        ],
    )
    paused = run(runtime.run("pay"))
    result = run(runtime.run(ApprovalDecision("pay", True), state=paused.state))
    assert result.final_output == Invoice(total=17) and checked == [result.final_output]
    assert result.usage["output_repairs"] == 1 and calls == ["charged"]
    history = run(runtime.session.get_items())
    assert history[-1].content == '{"total":17}' and len(history) == 4
    for data in (history, result.events, result.new_items, result.state.to_dict()):
        assert "internal-secret" not in repr(data) and "bad" not in repr(data)


def test_output_contract_limits_and_no_tool_replay():
    from agentic import JsonOutput, OutputValidationError

    @function_tool
    def forbidden():
        pytest.fail("repair must not execute a tool")

    for last in (
        ModelResponse(text="false"),
        ModelResponse(tool_calls=[ToolCall("forbidden", {})]),
        ModelResponse(handoff="other"),
    ):
        model = ScriptedModel([ModelResponse(text="oops"), last])
        agent = Agent("a", tools=[forbidden], model=model, output_codec=JsonOutput(int))
        runtime = AgentRuntime.in_memory(agent)
        with pytest.raises(OutputValidationError):
            run(runtime.run("start"))
        model.assert_complete()
        assert len(run(runtime.session.get_items())) == 1
    with pytest.raises(ValueError, match="max_output_repairs"):
        run(runtime.run("start", max_output_repairs=-1))


def test_async_output_codec_after_handoff_and_run_override():
    from agentic import JsonOutput, RuntimeComponents

    class Codec:
        async def instructions(self, scope):
            return scope.agent.name

        async def parse(self, scope, text):
            return scope.context + text

    target = Agent("b", output_codec=Codec(), model=ScriptedModel([ModelResponse(text="OK")]))
    agent = Agent(
        "a", handoffs=[handoff(target)], model=ScriptedModel([ModelResponse(handoff="b")])
    )
    assert run(Runner.run(agent, "go", context="value:")).final_output == "value:OK"
    runtime = AgentRuntime(
        Agent("a", model=ScriptedModel([ModelResponse(text="7")])),
        components=RuntimeComponents(output_codec=Codec()),
    )
    assert run(runtime.run("go", output_codec=JsonOutput(int))).final_output == 7


def test_custom_tool_access_and_exclusive_resume():
    from agentic import DefaultToolAccess, ToolPlugin

    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        writes = []

        class Access(DefaultToolAccess):
            async def authorize(self, scope, tool, call):
                return scope.context == call.arguments["owner"]

            def requires_approval(self, scope, tool, call):
                return True

        @function_tool
        async def save(owner: str):
            writes.append(owner)
            entered.set()
            await release.wait()
            return "ok"

        call = ToolCall("save", {"owner": "alice"}, "approve")
        model = ScriptedModel([ModelResponse(tool_calls=[call]), ModelResponse(text="done")])
        runtime = AgentRuntime(Agent("a", model=model), plugins=[ToolPlugin(save, access=Access())])
        state = (await runtime.run("go", context="alice")).state
        decision = ApprovalDecision("approve", True)
        with pytest.raises(PermissionError):
            await runtime.run(decision, state=state, context="bob")
        call.arguments["owner"] = "bob"
        with pytest.raises(ValueError, match="changed"):
            await runtime.run(decision, state=state, context="bob")
        call.arguments["owner"] = "alice"
        task = asyncio.create_task(runtime.run(decision, state=state, context="alice"))
        await asyncio.wait_for(entered.wait(), 2)
        try:
            with pytest.raises(RuntimeError, match="already executing"):
                await runtime.run(decision, state=state, context="bob")
        finally:
            release.set()
        assert (await task).final_output == "done"
        assert writes == ["alice"] and state.context == "alice"

    run(scenario())


@pytest.mark.parametrize("tool_retry", [False, True])
def test_approved_failure_consumes_decision_and_disables_tool_retries(tool_retry):
    from agentic import RetryPolicy, RuntimeComponents, ToolExecution

    effects = []

    @function_tool(needs_approval=True)
    def write():
        effects.append("written")
        raise OSError("lost receipt")

    async def execution(scope, tool, call):
        assert scope.agent.name == "a" and tool is write
        return ToolExecution(retry_policy=RetryPolicy(5))

    model = ScriptedModel([ModelResponse(tool_calls=[ToolCall("write", {}, "w")])])
    runtime = AgentRuntime(
        Agent("a", tools=[write], model=model),
        components=RuntimeComponents(
            tool_execution=execution if tool_retry else None, retry_policy=RetryPolicy(4)
        ),
    )
    state = run(runtime.run("go")).state
    approval = ApprovalDecision("w", True)
    with pytest.raises(OSError):
        run(runtime.run(approval, state=state))
    with pytest.raises(ValueError, match="No pending"):
        run(runtime.run(approval, state=state))
    assert effects == ["written"] and state.usage["retries"] == 0


def test_total_tool_timeout_cancels_once_then_returns_feedback():
    from agentic import ToolExecution, ToolPlugin

    calls = []

    @function_tool
    async def slow():
        calls.append("started")
        try:
            await asyncio.Event().wait()
        finally:
            calls.append("cancelled")

    def feedback(scope, exc):
        assert isinstance(exc, asyncio.TimeoutError)
        return "timed out"

    model = ScriptedModel(
        [ModelResponse(tool_calls=[ToolCall("slow", {})]), ModelResponse(text="fallback")]
    )
    runtime = AgentRuntime(
        Agent("a", model=model),
        plugins=[ToolPlugin(slow, execution=lambda *_: ToolExecution(timeout=0.05))],
    )
    result = run(runtime.run("go", tool_error_handler=feedback))
    assert calls == ["started", "cancelled"] and result.state.history[-2].content == "timed out"
    assert result.final_output == "fallback"
    for value in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            ToolExecution(timeout=value)


def test_component_registry_cross_module_replacement():
    from contextlib import contextmanager

    from agentic import ComponentRegistry, Model, PluginPipeline, ResultPlugin, RunState
    from agentic.agent import Model as AgentModel
    from agentic.result import ResultJournal

    assert Model is AgentModel
    seen = []
    target = Agent("target")
    model = ScriptedModel([ModelResponse(handoff="external"), ModelResponse(text="answer")])

    class Pipeline:
        def __init__(self, plugins):
            self.delegate = PluginPipeline(plugins)

        async def execute(self, request, engine):
            seen.append("pipeline")
            return await self.delegate.execute(request, engine)

    class Router:
        async def resolve(self, agent, context):
            seen.append(agent.name)
            return model

    class CustomState(RunState):
        pass

    class CustomResult(RunResult):
        pass

    async def resolve(source, name, registry):
        assert source.name == "entry" and name == "external"
        return target

    async def check(guardrails, context, agent, value, *, phase="input"):
        seen.append((phase, value))

    @contextmanager
    def trace(tracer, config, **data):
        seen.append(data["turn"])
        yield

    sink = ResultJournal("custom", ())
    registry = (
        ComponentRegistry().register("model_router", Router).register("session", InMemorySession)
    )
    components = registry.build(
        pipeline_factory=Pipeline,
        state_factory=CustomState,
        result_factory=CustomResult,
        handoff_resolver=resolve,
        guardrail_evaluator=check,
        trace_scope=trace,
        result_journal=sink,
    )
    runtime = AgentRuntime(Agent("entry"), components=components, plugins=[ResultPlugin()])
    result = run(runtime.run("go"))
    assert isinstance(result, CustomResult) and isinstance(result.state, CustomState)
    assert result.last_agent is target and result.final_output == "answer"
    assert seen == ["pipeline", ("input", "go"), "entry", 1, "target", 2, ("output", "answer")]
    assert (
        [e.name for e in sink.events]
        == [e.name for e in result.events]
        == ["handoff_requested", "handoff_occured", "message_output_created"]
    )
    assert [m.content for m in run(runtime.session.get_items())] == ["go", "answer"]


def test_component_factory_isolation_precedence_and_validation():
    from agentic import ComponentRegistry, RuntimeComponents

    registry = (
        ComponentRegistry()
        .register("session", InMemorySession)
        .register("model", lambda: ScriptedModel([ModelResponse(text="registry")]))
    )
    a = AgentRuntime(Agent("a"), components=registry)
    b = AgentRuntime(
        Agent("b"), components=registry, model=ScriptedModel([ModelResponse(text="explicit")])
    )
    assert a.session is not b.session
    assert run(a.run("go")).final_output == "registry"
    assert (
        run(b.run("go", model=ScriptedModel([ModelResponse(text="override")]))).final_output
        == "override"
    )
    assert run(b.run("go")).final_output == "explicit"
    assert len(run(a.session.get_items())) == 2
    with pytest.raises(LookupError, match="Unknown component"):
        registry.register("misspelt", object)
    with pytest.raises(ValueError, match="Duplicate component"):
        registry.register("model", object)
    with pytest.raises(TypeError, match="record"):
        RuntimeComponents(audit=object())
    with pytest.raises(TypeError, match="execute"):
        AgentRuntime(Agent("a"), components=RuntimeComponents(pipeline_factory=lambda _: object()))
    with pytest.raises(TypeError, match="returned None"):
        ComponentRegistry().register("model", lambda: None).build()


def test_close_continues_after_adapter_failure_and_deduplicates():
    from agentic import RuntimeComponents

    closed = []

    class Plugin:
        name = "failure"

        async def invoke(self, request, call_next):
            return await call_next(request)

        async def aclose(self):
            closed.append("plugin")
            raise RuntimeError("failed close")

    class Adapter:
        async def record(self, name, run_id, **attributes):
            pass

        async def request(self, req):
            return None

        def close(self):
            closed.append("adapter")

    adapter = Adapter()
    runtime = AgentRuntime(
        Agent("a"), plugins=[Plugin()], components=RuntimeComponents(audit=adapter, hitl=adapter)
    )
    with pytest.raises(RuntimeError, match="failed close"):
        run(runtime.aclose())
    run(runtime.aclose())
    assert closed == ["plugin", "adapter"]


def test_evaluation_accepts_independent_runtime_and_engine():
    from agentic import EvaluationCase, EvaluationRunner

    class ExternalRuntime:
        async def run(self, value):
            return RunResult(value.upper(), None)

    class Engine:
        async def run(self, agent, value, **options):
            return RunResult(agent.name + value, agent)

    evaluator = EvaluationRunner()
    first = run(evaluator.run(ExternalRuntime(), [EvaluationCase("upper", "a", "A")]))
    second = run(evaluator.run(Agent("b"), [EvaluationCase("name", "a", "ba")], runner=Engine()))
    assert first.results[0].passed and second.results[0].passed


def test_shared_registry_contract_across_modules():
    from agentic import (
        A2AAgent,
        A2ARegistry,
        ComponentRegistry,
        MCPRegistry,
        MCPTool,
        ModelRegistry,
        PluginRegistry,
        RegistryAPI,
        ResultPlugin,
        ToolRegistry,
        ToolSet,
        ToolSets,
    )

    class Transport:
        async def send(self, url, payload):
            return {}

    def tool():
        return function_tool(lambda: "ok", name="entry")

    for registry, key, create in [
        (ToolRegistry(), "entry", tool),
        (ToolSets(), "entry", lambda: ToolSet("entry", tool())),
        (ModelRegistry(), "entry", lambda: ScriptedModel([])),
        (MCPRegistry(), "entry", lambda: MCPTool("entry", handler=dict)),
        (A2ARegistry(), "entry", lambda: A2AAgent("entry", "local://entry", Transport())),
        (PluginRegistry(), "results", lambda: lambda: ResultPlugin()),
        (ComponentRegistry(), "session", lambda: lambda: InMemorySession()),
    ]:
        assert isinstance(registry, RegistryAPI)
        first, second = create(), create()
        assert registry.add(key, first) is registry
        assert registry.get(key) is first and key in registry
        with pytest.raises(ValueError):
            registry.add(key, second)
        snapshot = registry.items()
        assert registry.replace(key, second) is first
        assert registry.resolve(key) is second and registry.values() == (second,)
        assert snapshot == ((key, first),) and tuple(registry) == registry.names() == (key,)
        assert registry.unregister(key) is second and len(registry) == 0
        with pytest.raises(LookupError):
            registry.resolve(key)


def test_tool_sets_selection_discovery_and_handoff():
    from agentic import RuntimeComponents, ToolPlugin, ToolRegistry, ToolSet, ToolSets

    @function_tool
    def first():
        return "first"

    @function_tool
    def second():
        return "second"

    discoveries = []

    class Provider:
        async def as_function_tools(self):
            discoveries.append("loaded")
            return [second]

    groups = ToolSets(ToolSet("local", first), ToolSet("remote", Provider()))
    entry = Agent("entry", tool_sets=groups.select("local"))
    target = Agent("target").add_tool_set(groups.get("remote"))
    entry.add_handoff(target)
    observed = []

    class Model:
        async def generate(self, messages, tools, *, system):
            observed.append([t["name"] for t in tools])
            if len(observed) == 1:
                return ModelResponse(handoff="target")
            if len(observed) == 2:
                return ModelResponse(tool_calls=[ToolCall("second", {}, "s")])
            return ModelResponse(text=messages[-1].content)

    class Catalog(ToolRegistry):
        def register(self, tool):
            discoveries.append(tool.name)
            return super().register(tool)

    runtime = AgentRuntime(
        entry, model=Model(), components=RuntimeComponents(tool_registry_factory=Catalog)
    )
    assert run(runtime.run("go")).final_output == "second"
    assert observed == [["first"], ["second"], ["second"]]
    assert discoveries == ["first", "loaded", "second"]
    assert not entry.tools and not target.tools
    selected = groups.select("remote", "local")
    assert run(ToolRegistry.from_providers(selected)).names() == ("second", "first")
    runtime = AgentRuntime(
        Agent("a"), model=ScriptedModel([ModelResponse(text="ok")]), plugins=[ToolPlugin(selected)]
    )
    assert run(runtime.run("go")).final_output == "ok"


def test_tool_set_invalid_composition_fails_before_model():
    from agentic import ToolRegistry, ToolSet, ToolSets

    @function_tool
    def echo():
        pass

    groups = ToolSets(ToolSet("one", echo), ToolSet("two", echo))
    with pytest.raises(ValueError, match="Duplicate tool: echo"):
        run(Runner.run(Agent("a", model=ScriptedModel([]), tool_sets=[groups]), "go"))
    with pytest.raises(KeyError):
        groups.select("missing")
    with pytest.raises(ValueError, match="Mismatched"):
        groups.replace("one", ToolSet("wrong"))
    assert groups.get("one").name == "one"
    cycle = ToolSets()
    cycle.register(ToolSet("loop", cycle))
    with pytest.raises(ValueError, match="Cyclic"):
        run(ToolRegistry.from_providers(cycle))


def test_universal_registry_direct_sources_and_agent_execution(tmp_path):
    from types import SimpleNamespace

    from agentic import (
        A2AAgent,
        LocalSandbox,
        MCPTool,
        ToolRegistry,
        ToolSet,
        ToolSets,
        WorkspaceToolProvider,
    )

    async def double(n: int):
        return n * 2

    @function_tool
    def local():
        return "local"

    class Transport:
        async def send(self, url, payload):
            return {"result": "remote"}

    class Custom:
        name = "custom"

        def schema(self):
            return {"name": self.name}

        async def invoke(self, arguments, *, context):
            return "custom"

    registry = ToolRegistry().register(double, ToolSets(ToolSet("common", local, Custom())))
    registry.register(
        MCPTool("echo", handler=lambda args: args["value"]),
        A2AAgent("remote", "local://test", Transport()),
    )
    registry.register(WorkspaceToolProvider(LocalSandbox(tmp_path), writable=True))
    assert registry.names() == (
        "double",
        "local",
        "custom",
        "echo",
        "remote",
        "workspace_read",
        "workspace_write",
    )
    assert registry.resolve("local") is local
    calls = [
        ToolCall("double", {"n": 3}, "1"),
        ToolCall("echo", {"value": "ok"}, "2"),
        ToolCall("remote", {"message": "hello"}, "3"),
        ToolCall("custom", {}, "4"),
        ToolCall("workspace_write", {"path": "test.txt", "text": "written"}, "5"),
    ]
    model = ScriptedModel([ModelResponse(tool_calls=calls), ModelResponse(text="done")])
    runtime = AgentRuntime(Agent("a", tools=registry, model=model))
    context = SimpleNamespace(permissions={"workspace:write"})
    state = run(runtime.run("start", context=context)).state
    assert state.paused and not (tmp_path / "test.txt").exists()
    assert [m.content for m in state.history if m.role == "tool"] == [6, "ok", '"remote"', "custom"]
    decision = ApprovalDecision("5", True)
    with pytest.raises(PermissionError):
        run(runtime.run(decision, state=state))
    assert run(runtime.run(decision, state=state, context=context)).final_output == "done"
    assert (tmp_path / "test.txt").read_text() == "written"


def test_universal_registry_atomic_async_and_adapter():
    from agentic import ToolRegistry, ToolSet

    def first():
        return 1

    def second():
        return 2

    class Adapter:
        def to_function_tool(self):
            return function_tool(second)

    class Provider:
        async def as_function_tools(self):
            return [function_tool(first)]

    registry = ToolRegistry()
    group = ToolSet("mixed", Adapter(), Provider())
    with pytest.raises(TypeError, match="register_async"):
        registry.register(group)
    assert not registry
    with pytest.raises(ValueError, match="Duplicate tool"):
        run(registry.register_async(group, first))
    assert not registry
    assert run(registry.register_async(group)) is registry
    assert registry.names() == ("second", "first")
    assert run(registry.resolve("second").invoke({})) == 2
    with pytest.raises(TypeError):
        registry.register(function_tool(first, name="third"), object())
    assert "third" not in registry
