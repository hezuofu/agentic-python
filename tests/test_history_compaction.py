import pytest

from agentic import (
    Agent,
    AgentRuntime,
    CompactionEvent,
    ContextCompressor,
    InMemoryLongTermMemory,
    MemoryPlugin,
    Message,
    ModelResponse,
    SQLiteSession,
    ToolCall,
)


def exchange(label):
    return [
        Message("user", label),
        Message("assistant", None, metadata={"tool_calls": [ToolCall("lookup", {}, label)]}),
        Message("tool", f"{label} raw result", tool_call_id=label),
        Message("assistant", f"{label} answer"),
    ]


@pytest.mark.parametrize("limit", [1, 4])
async def test_compaction_noop_preserves_single_exchange(limit):
    history = exchange("only")

    def unexpected(_):
        pytest.fail("Nothing should be summarized")

    result = await ContextCompressor(limit, summarizer=unexpected).compress(history)
    assert result == history
    assert result is not history


async def test_compaction_keeps_as_many_whole_exchanges_as_fit():
    older = exchange("old")
    recent = exchange("recent") + exchange("latest")
    history = older + recent

    summary, *retained = await ContextCompressor(len(recent) + 1).compress(history)

    assert retained == recent
    assert summary.metadata == {"context_memory": True}
    assert summary.content.splitlines() == [
        "Conversation summary (4 messages):",
        "user: old",
        "tool: [tool output omitted]",
        "assistant: old answer",
    ]


async def test_soft_limit_preserves_pinned_messages_and_latest_tool_pair():
    system = Message("system", "policy")
    reference = Message("user", "reference", metadata={"context_memory": True})
    latest, old = exchange("latest"), exchange("old")
    history = [system, *old[:2], reference, *old[2:], *latest]

    first, second, summary, *retained = await ContextCompressor(1).compress(history)
    assert [first, second] == [system, reference]
    assert summary.content.startswith("Conversation summary (4 messages):")
    assert retained == latest
    assert retained[1].metadata["tool_calls"][0].id == retained[2].tool_call_id


async def test_default_summary_caps_aggregate_and_omits_non_text():
    old = [
        Message("user", {"payload": "should not appear"}),
        Message("assistant", "x" * 500),
        Message("assistant", "y" * 500),
    ]
    summary, *_ = await ContextCompressor(2, max_summary_chars=550).compress(
        [*old, Message("user", "current")]
    )

    body = summary.content.split("\n", 1)[1]
    assert body.splitlines()[0] == "user: [non-text content omitted]"
    assert len(body) == 550
    assert "should not appear" not in body


async def test_constructor_summarizer_and_async_per_call_override():
    old, latest = exchange("old"), exchange("latest")

    def summarize(messages):
        assert messages == old
        return "sync callback"

    async def override(messages):
        assert messages == old
        return "async callback"

    compressor = ContextCompressor(2, max_summary_chars=5, summarizer=summarize)
    first, *_ = await compressor.compress(old + latest)
    second, *_ = await compressor.compress(old + latest, summarizer=override)
    assert first.content.splitlines()[-1] == "sync "
    assert second.content.splitlines()[-1] == "async"


@pytest.mark.parametrize("options", [{"max_messages": 0}, {"max_summary_chars": True}])
def test_invalid_compactor_limits(options):
    with pytest.raises(ValueError, match="positive integer"):
        ContextCompressor(**options)


async def test_invalid_summarizer_and_callback_failure():
    history = exchange("old") + exchange("latest")
    compressor = ContextCompressor(2)
    with pytest.raises(TypeError, match="summarizer must be callable"):
        ContextCompressor(summarizer="summary")
    with pytest.raises(TypeError, match="summarizer must be callable"):
        await compressor.compress(history, summarizer="summary")
    with pytest.raises(TypeError, match="summarizer must return text"):
        await compressor.compress(history, summarizer=lambda _: None)

    async def failing_summary(_):
        raise RuntimeError("summary unavailable")

    with pytest.raises(RuntimeError, match="summary unavailable"):
        await compressor.compress(history, summarizer=failing_summary)


async def test_before_compaction_can_veto_without_summarizing_or_emitting_completion():
    old, latest = exchange("old"), exchange("latest")

    async def veto(event):
        assert event == CompactionEvent(8, 4, 5)
        return False

    def unexpected(_):
        pytest.fail("Vetoed compaction should not produce a summary or completion event")

    compressor = ContextCompressor(
        2, before_compaction=veto, summarizer=unexpected, after_compaction=unexpected
    )
    assert await compressor.compress(old + latest) == old + latest


async def test_noop_does_not_notify_hooks():
    def unexpected(_):
        pytest.fail("Nothing to compact")

    history = exchange("only")
    compressor = ContextCompressor(2, before_compaction=unexpected, after_compaction=unexpected)
    assert await compressor.compress(history) == history


@pytest.mark.parametrize("hook", ["before_compaction", "after_compaction"])
async def test_invalid_compaction_hook_options(hook):
    with pytest.raises(TypeError, match=f"{hook} must be callable"):
        ContextCompressor(**{hook: "invalid"})
    with pytest.raises(TypeError, match="must return a bool"):
        await ContextCompressor(2, before_compaction=lambda _: "yes").compress(
            exchange("old") + exchange("latest")
        )


@pytest.mark.parametrize("streamed", [False, True])
async def test_compaction_events_in_runtime_keep_sqlite_history(tmp_path, streamed):
    calls = []
    history = exchange("old") + exchange("latest")

    def before(event):
        calls.append(event)
        return True

    async def after(event):
        calls.append(event)

    class Model:
        async def generate(self, messages, tools, *, system):
            assert calls == [CompactionEvent(8, 4, 5), CompactionEvent(8, 4, 5, 4)]
            summary, *recent, current = messages
            assert summary.content == "Conversation summary (4 messages):\nlong"
            assert recent[1].metadata["tool_calls"][0].id == recent[2].tool_call_id == "latest"
            assert current.content == "next"
            return ModelResponse(text="done")

    compressor = ContextCompressor(
        2,
        max_summary_chars=4,
        summarizer=lambda _: "longer",
        before_compaction=before,
        after_compaction=after,
    )
    session = SQLiteSession("chat", tmp_path / "history.db")
    try:
        await session.add_items(history)
        stored = await session.get_items()
        async with AgentRuntime(
            Agent("chat", model=Model()),
            session=session,
            plugins=[MemoryPlugin(InMemoryLongTermMemory(), compressor)],
        ) as runtime:
            if streamed:
                run = runtime.run_streamed("next")
                async for _ in run.stream_events():
                    pass
                result = run.final
            else:
                result = await runtime.run("next")
            assert result.final_output == "done"
        reopened = SQLiteSession("chat", tmp_path / "history.db")
        try:
            rows = await reopened.get_items()
            assert rows[: len(history)] == stored
            assert len(rows) == len(history) + 2
        finally:
            reopened.close()
    finally:
        session.close()


@pytest.mark.parametrize("hook", ["before_compaction", "after_compaction"])
async def test_compaction_hook_failure_aborts_before_model_and_session_write(tmp_path, hook):
    def fail(_):
        raise RuntimeError("hook failed")

    class Model:
        async def generate(self, *args, **kwargs):
            pytest.fail("The model should not run after compaction failed")

    session = SQLiteSession("chat", tmp_path / "history.db")
    try:
        await session.add_items(exchange("old") + exchange("latest"))
        stored = await session.get_items()
        plugin = MemoryPlugin(InMemoryLongTermMemory(), ContextCompressor(2, **{hook: fail}))
        async with AgentRuntime(
            Agent("chat", model=Model()), session=session, plugins=[plugin]
        ) as runtime:
            with pytest.raises(RuntimeError, match="hook failed"):
                await runtime.run("next")
        reopened = SQLiteSession("chat", tmp_path / "history.db")
        try:
            assert await reopened.get_items() == stored
        finally:
            reopened.close()
    finally:
        session.close()
