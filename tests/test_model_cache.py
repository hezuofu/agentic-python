import asyncio

import pytest

from agentic import Agent, CachedModel, Message, ModelResponse, ModelUsage, Runner, ToolCall
from agentic.agent import ModelTextDelta
from agentic.models import cache
from agentic.tenancy import TenantPrincipal, tenant_scope


class CountingModel:
    def __init__(self):
        self.calls = 0

    async def generate(self, messages, tools=(), *, system=None):
        self.calls += 1
        return ModelResponse(
            text=f"reply {self.calls}",
            usage=ModelUsage(requests=1, input_tokens=3, output_tokens=2),
            response_id="provider-id",
            response_model="classifier",
            raw={"provider": "payload"},
        )


async def test_runner_reuses_response_without_provider_usage():
    model = CountingModel()
    cached = CachedModel(model)
    agent = Agent("classifier", model=cached)
    first = await Runner.run(agent, "query")
    second = await Runner.run(agent, "query")
    assert first.final_output == second.final_output == "reply 1"
    assert first.usage["input_tokens"] == 3 and second.usage["input_tokens"] == 0
    hit = await cached.generate([Message("user", "query")], system="")
    assert hit.usage == ModelUsage() and hit.raw is None and hit.response_id is None
    assert hit.response_model == "classifier" and model.calls == 1


async def test_cache_keys_include_scope_roles_and_system():
    model = CountingModel()
    cached = CachedModel(model)
    query = [Message("user", "query")]
    for tenant, subject in [("a", "user"), ("a", "other"), ("b", "user")]:
        with tenant_scope(TenantPrincipal(tenant, subject)):
            first = await cached.generate(query)
            assert (await cached.generate(query)).text == first.text
    assert (await cached.generate(query)).text == "reply 4"
    assert (await cached.generate(query, system="instructions")).text == "reply 5"
    assert (await cached.generate([Message("assistant", "query")])).text == "reply 6"
    assert (await cached.generate(query, system="")).text == "reply 7"


async def test_cache_eviction_and_expiration(monkeypatch):
    now = 0.0
    monkeypatch.setattr(cache, "monotonic", lambda: now)
    cached = CachedModel(CountingModel(), max_entries=2, ttl=10)
    first, second, third = ([Message("user", text)] for text in ("one", "two", "three"))
    await cached.generate(first)
    await cached.generate(second)
    assert (await cached.generate(first)).text == "reply 1"
    await cached.generate(third)
    assert (await cached.generate(second)).text == "reply 4"
    now = 10
    assert (await cached.generate(second)).text == "reply 5"


@pytest.mark.parametrize(
    ("message", "tools"),
    [
        (Message("user", "query"), [{"name": "lookup"}]),
        (Message("user", {"query": "query"}), []),
        (Message("user", "query", metadata={"context_memory": True}), []),
        (Message("user", "x" * 300), []),
        (Message("tool", "result", tool_call_id="id"), []),
    ],
)
async def test_ineligible_requests_bypass_cache(message, tools):
    model = CountingModel()
    cached = CachedModel(model, max_entry_chars=256)
    await cached.generate([message], tools)
    await cached.generate([message], tools)
    assert model.calls == 2


@pytest.mark.parametrize(
    "response",
    [
        ModelResponse(text="partial", finish_reason="length"),
        ModelResponse(text=" "),
        ModelResponse(text="x" * 300),
        ModelResponse(text="tool", tool_calls=[ToolCall("lookup", {}, "id")]),
        ModelResponse(text="handoff", handoff="other"),
    ],
)
async def test_ineligible_responses_are_not_cached(response):
    class Model:
        async def generate(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            return response

    calls = 0
    cached = CachedModel(Model(), max_entry_chars=256)
    for _ in range(2):
        await cached.generate([Message("user", "query")])
    assert calls == 2


async def test_clear_prevents_in_flight_refill_and_failures_are_not_cached():
    started = asyncio.Event()
    unblock = asyncio.Event()

    class Model(CountingModel):
        async def generate(self, *args, **kwargs):
            if self.calls == 0:
                started.set()
                await unblock.wait()
            if self.calls == 1:
                self.calls += 1
                raise RuntimeError("unavailable")
            return await super().generate(*args, **kwargs)

    cached = CachedModel(Model())
    query = [Message("user", "query")]
    miss = asyncio.create_task(cached.generate(query))
    await asyncio.wait_for(started.wait(), 3)
    cached.clear()
    unblock.set()
    assert (await miss).text == "reply 1"
    with pytest.raises(RuntimeError, match="unavailable"):
        await cached.generate(query)
    assert (await cached.generate(query)).text == "reply 3"


async def test_native_stream_and_schema_binding_bypass_cache():
    class Native(CountingModel):
        async def stream(self, messages, tools=(), *, system=None):
            yield ModelTextDelta("native")
            yield await self.generate(messages, tools, system=system)

        def with_output_schema(self, schema):
            assert schema == {"type": "object"}
            return self

    model = Native()
    cached = CachedModel(model)
    query = [Message("user", "query")]
    await cached.generate(query)
    events = [event async for event in cached.stream(query)]
    assert events[0] == ModelTextDelta("native") and events[1].text == "reply 2"
    assert cached.with_output_schema({"type": "object"}) is model
    with pytest.raises(TypeError, match="Native JSON output"):
        CachedModel(CountingModel()).with_output_schema({})
