import json

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    ApprovalDecision,
    ChatCompletionsHTTPModel,
    ContextBudget,
    ContextBudgetExceeded,
    JsonOutput,
    Message,
    ModelResponse,
    RunItemStreamEvent,
    Runner,
    RuntimeComponents,
    ScriptedModel,
    SQLiteRunCheckpointStore,
    ToolCall,
    Tracer,
    function_tool,
)
from agentic.memory import InMemorySession


class RecordingModel(ScriptedModel):
    def __init__(self, responses):
        super().__init__(responses)
        self.requests = []

    async def generate(self, messages, tools=(), *, system=None):
        self.requests.append((messages, tools, system))
        return await super().generate(messages, tools, system=system)

    async def stream(self, messages, tools=(), *, system=None):
        yield await self.generate(messages, tools, system=system)


@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
async def test_context_manifest_describes_final_request_without_content(streamed, enabled):
    @function_tool
    def tool() -> str:
        return "private output"

    @function_tool(enabled=False)
    def hidden() -> str:
        return "private hidden output"

    session = InMemorySession()
    await session.add_items(
        [
            Message("user", "private old"),
            Message("assistant", "private answer"),
            Message("user", "private reference", metadata={"context_memory": True}),
        ]
    )
    tracer = Tracer()
    model = RecordingModel([ModelResponse(text="7")])
    agent = Agent(
        "a",
        model=model,
        tools=[tool, hidden],
        instructions="private instructions",
        output_codec=JsonOutput(int),
    )
    options = {
        "session": session,
        "tracer": tracer,
        "tracing_config": {"include_model_spans": True, "include_context_manifest": enabled},
        "context_budget": ContextBudget(
            2, count_tokens=lambda _, messages, *a, **kw: len(messages)
        ),
    }
    if streamed:
        run = Runner.run_streamed(agent, "private current", **options)
        async for _ in run.stream_events():
            pass
        result = run.final
    else:
        result = await Runner.run(agent, "private current", **options)
    assert result.final_output == 7
    (request,) = model.requests
    assert [message.content for message in request[0]] == ["private reference", "private current"]
    (span,) = [span for span in tracer.spans if span.name == "chat"]
    manifest = {k: v for k, v in span.attributes.items() if k.startswith("agentic.context.")}
    if enabled:
        assert manifest == {
            "agentic.context.messages": 2,
            "agentic.context.messages.before_budget": 4,
            "agentic.context.messages.repair": 0,
            "agentic.context.tools": 1,
            "agentic.context.instructions.builder": True,
            "agentic.context.instructions.codec": True,
            "agentic.context.messages.role.system": 0,
            "agentic.context.messages.role.user": 1,
            "agentic.context.messages.role.assistant": 0,
            "agentic.context.messages.role.tool": 0,
            "agentic.context.messages.role.context": 1,
            "agentic.context.messages.role.other": 0,
        }
    else:
        assert manifest == {}
    assert "private" not in repr(tracer.export())


@pytest.mark.parametrize("streamed", [False, True])
async def test_context_budget_trims_requests_but_keeps_original_outputs(streamed):
    original = {"payload": "\u4e2d\u6587\U0001f680" * 500}
    text = json.dumps(original, ensure_ascii=False)

    @function_tool
    def structured() -> dict:
        return original

    @function_tool
    def serialized() -> str:
        return text

    @function_tool
    def small() -> int:
        return 7

    calls = [
        ToolCall(tool.name, {}, f"call-{i}")
        for i, tool in enumerate([structured, serialized, small])
    ]
    model = RecordingModel([ModelResponse(tool_calls=calls), ModelResponse(text="ok")])
    session = InMemorySession()
    agent = Agent("a", model=model, tools=[structured, serialized, small])
    budget = ContextBudget(2400, reserve_output_tokens=100)
    async with AgentRuntime(
        agent, session=session, components=RuntimeComponents(context_budget=budget)
    ) as runtime:
        if streamed:
            run = runtime.run_streamed("latest")
            events = [event async for event in run.stream_events()]
            assert [
                event.item.data["output"]
                for event in events
                if isinstance(event, RunItemStreamEvent) and event.name == "tool_output"
            ] == [original, text, 7]
            result = run.final
        else:
            result = await runtime.run("latest")

    assert result.final_output == "ok"
    messages, tools, system = model.requests[1]
    assert budget.count_tokens(model, messages, tools, system=system) <= budget.input_limit
    assert messages[0].content == "latest"
    assert messages[1].metadata["tool_calls"] == calls
    assert [m.tool_call_id for m in messages[2:]] == [call.id for call in calls]
    marker = {"_context_budget": "tool result omitted"}
    assert messages[2].content == marker
    assert json.loads(messages[3].content) == marker
    assert messages[4].content == 7
    http_model = ChatCompletionsHTTPModel(
        base_url="http://localhost/v1", api_key="test", model="test"
    )
    wire = http_model._payload(messages, tools, system)["messages"]
    assert [item["id"] for item in wire[1]["tool_calls"]] == [
        item["tool_call_id"] for item in wire[2:]
    ]
    assert [json.loads(item["content"]) for item in wire[2:]] == [marker, marker, 7]
    for history in [result.state.history, await session.get_items()]:
        assert [m.content for m in history if m.role == "tool"] == [original, text, 7]
    assert result.new_items[1::2][:3] == [original, text, 7]


async def test_removes_old_exchange_as_group_and_keeps_pinned_messages_in_order():
    session = InMemorySession()
    model = RecordingModel([ModelResponse(text="ok")])
    system = Message("system", "pinned system")
    memory = Message("user", "pinned memory", metadata={"context_memory": True})
    await session.add_items(
        [
            Message("user", "old" * 1500),
            system,
            Message("assistant", "", metadata={"tool_calls": [ToolCall("lookup", {}, "old-id")]}),
            Message("tool", "old output", tool_call_id="old-id"),
            memory,
        ]
    )
    await Runner.run(
        Agent("a", model=model), "latest", session=session, context_budget=ContextBudget(800)
    )
    assert model.requests[0][0] == [system, memory, Message("user", "latest")]
    assert len(await session.get_items()) == 7


@pytest.mark.parametrize("streamed", [False, True])
async def test_required_system_schema_and_reservation_are_counted_before_dispatch(streamed):
    seen = []

    @function_tool
    def available(query: str) -> str:
        return query

    @function_tool(enabled=False)
    def hidden() -> str:
        return "hidden"

    def count(model, messages, tools, *, system):
        seen.append((model, system, tools, messages))
        return 90

    model = RecordingModel([])
    agent = Agent(
        "a",
        instructions="system",
        model=model,
        tools=[available, hidden],
        output_codec=JsonOutput(int),
    )
    options = {"context_budget": ContextBudget(100, 20, count)}
    with pytest.raises(ContextBudgetExceeded) as raised:
        if streamed:
            run = Runner.run_streamed(agent, "latest", **options)
            async for _ in run.stream_events():
                pass
        else:
            await Runner.run(agent, "latest", **options)

    assert (raised.value.input_tokens, raised.value.input_limit) == (90, 80)
    assert not model.requests
    assert len(seen) == 1
    counted_model, system, tools, messages = seen[0]
    assert counted_model is model
    assert system.startswith("system\nReturn the final answer as JSON")
    assert len(tools) == 1 and "available" in json.dumps(tools)
    assert messages == [Message("user", "latest")]


async def test_repair_messages_are_counted_and_not_mistaken_for_a_new_exchange():
    model = RecordingModel([ModelResponse(text="invalid"), ModelResponse(text="1")])

    def count(model, messages, tools, *, system):
        return sum(len(message.content) for message in messages)

    with pytest.raises(ContextBudgetExceeded) as raised:
        await Runner.run(
            Agent("a", model=model, output_codec=JsonOutput(int)),
            "original " * 12,
            context_budget=ContextBudget(120, count_tokens=count),
        )
    assert raised.value.input_tokens > 120
    assert len(model.requests) == 1


async def test_checkpoint_resume_recovers_full_results_then_reapplies_context_budget(tmp_path):
    large = {"detail": "x" * 5000}

    @function_tool
    def fetch() -> dict:
        return large

    @function_tool(needs_approval=True)
    def review() -> str:
        return "reviewed"

    model = RecordingModel(
        [
            ModelResponse(tool_calls=[ToolCall("fetch", {}, "fetch-id")]),
            ModelResponse(tool_calls=[ToolCall("review", {}, "review-id")]),
            ModelResponse(text="ok"),
        ]
    )
    agent = Agent("a", model=model, tools=[fetch, review])
    store = SQLiteRunCheckpointStore(tmp_path / "runs.db", revision="v1")
    options = {
        "checkpoint_store": store,
        "context_budget": ContextBudget(2400),
        "run_id": "budget-resume",
    }
    first = await Runner.run(agent, "start", **options)
    assert first.state.paused
    result = await Runner.run(agent, ApprovalDecision("review-id", True), **options)
    assert result.final_output == "ok"
    assert [m.content for m in result.state.history if m.role == "tool"] == [large, "reviewed"]
    model_reply = next(m for m in model.requests[-1][0] if m.tool_call_id == "fetch-id")
    assert model_reply.content == {"_context_budget": "tool result omitted"}


async def test_subagent_applies_its_own_configured_context_budget():
    model = RecordingModel([])
    child = Agent("child", model=model).as_tool(context_budget=ContextBudget(1))
    parent_model = RecordingModel(
        [
            ModelResponse(tool_calls=[ToolCall("child", {"task": "go"}, "delegate")]),
            ModelResponse(text="handled"),
        ]
    )
    with pytest.raises(ContextBudgetExceeded, match="limit: 1"):
        await Runner.run(Agent("parent", model=parent_model, tools=[child]), "delegate")
    assert not model.requests
    assert len(parent_model.requests) == 1


@pytest.mark.parametrize(
    "options",
    [
        {"max_tokens": True},
        {"max_tokens": 0},
        {"max_tokens": 3, "reserve_output_tokens": -1},
        {"max_tokens": 3, "reserve_output_tokens": 3},
    ],
)
def test_invalid_context_budget_configuration(options):
    with pytest.raises(ValueError):
        ContextBudget(**options)


def test_invalid_counter_return_value_does_not_disable_budget():
    budget = ContextBudget(100, count_tokens=lambda *args, **kwargs: False)
    with pytest.raises(ValueError, match="non-negative integer"):
        budget.fit(RecordingModel([]), [], [], system=None)
