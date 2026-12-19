import pytest

from agentic import ContextCompressor, Message, ToolCall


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
