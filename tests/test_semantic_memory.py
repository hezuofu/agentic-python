import sqlite3
from contextlib import closing

import pytest

from agentic import (
    Agent,
    AgentRuntime,
    MemoryEmbedding,
    MemoryPlugin,
    ModelResponse,
    SQLiteLongTermMemory,
)
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope


def encode(text):
    if text in {"parcel", "delivery"}:
        return [5, 0]
    if text == "courier":
        return [4, 3]
    return [0, 1]


async def test_semantic_memory_reopens_and_indexes_existing_records(tmp_path):
    path = tmp_path / "memory.sqlite"
    lexical = SQLiteLongTermMemory(path)
    await lexical.store("old", "parcel")
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TABLE agentic_memory_vectors")
    embedding = MemoryEmbedding("v1", 2, encode, min_similarity=0.7)
    memory = SQLiteLongTermMemory(path, embedding=embedding)
    assert not await memory.search("delivery")
    for key, text in [("z", "parcel"), ("old", "parcel"), ("near", "courier"), ("x", "tea")]:
        await memory.store(key, text, source="test")

    reopened = SQLiteLongTermMemory(path, embedding=embedding)
    assert [r.key for r in await reopened.search("delivery")] == ["old", "z", "near"]
    assert [r.key for r in await reopened.search("delivery", limit=1)] == ["old"]
    assert not await lexical.search("delivery")
    assert [r.key for r in await lexical.search("parcel")] == ["old", "z"]
    await lexical.store("old", "tea")
    assert await reopened.delete("z")
    assert [r.key for r in await reopened.search("delivery")] == ["near"]


async def test_vectors_are_scoped_by_tenant_namespace_and_model(tmp_path):
    path = tmp_path / "memory.sqlite"
    with tenant_scope(TenantPrincipal("a", "alice")):
        memory = SQLiteLongTermMemory(path, embedding=MemoryEmbedding("v1", 2, encode))
        await memory.store("private", "parcel")
        other = SQLiteLongTermMemory(
            path, namespace="other", embedding=MemoryEmbedding("v1", 2, encode)
        )
        new_model = SQLiteLongTermMemory(path, embedding=MemoryEmbedding("v2", 2, encode))
        new_dimensions = SQLiteLongTermMemory(
            path, embedding=MemoryEmbedding("v1", 1, lambda _: [1])
        )
        for store in (other, new_model, new_dimensions):
            assert not await store.search("delivery")
    with tenant_scope(TenantPrincipal("b", "bob")):
        other_tenant = SQLiteLongTermMemory(path, embedding=MemoryEmbedding("v1", 2, encode))
        assert not await other_tenant.search("delivery")
        with pytest.raises(TenantAccessDenied):
            await memory.search("delivery")


async def test_embedding_and_sqlite_failures_preserve_previous_record(tmp_path):
    async def embed(text):
        if text == "offline":
            raise RuntimeError("unavailable")
        return encode(text)

    path = tmp_path / "memory.sqlite"
    memory = SQLiteLongTermMemory(path, embedding=MemoryEmbedding("v1", 2, embed))
    await memory.store("key", "parcel", revision=1)
    with pytest.raises(RuntimeError, match="unavailable"):
        await memory.store("key", "offline")
    with pytest.raises(RuntimeError, match="unavailable"):
        await memory.search("offline")
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            """CREATE TRIGGER reject_vector BEFORE INSERT ON agentic_memory_vectors
            BEGIN SELECT RAISE(ABORT, 'test failure'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError):
        await memory.store("key", "tea", revision=2)
    [result] = await memory.search("delivery")
    assert (result.key, result.value, result.metadata) == ("key", "parcel", {"revision": 1})
    assert not await SQLiteLongTermMemory(path).search("tea")


@pytest.mark.parametrize("vector", [[1], [True, 1], [float("inf"), 0], [0, 0], "12"])
async def test_invalid_embedding_vectors(vector):
    with pytest.raises(ValueError, match="Embedding"):
        await MemoryEmbedding("v1", 2, lambda _: vector).vector("input")


async def test_semantic_match_reaches_model_through_memory_plugin(tmp_path):
    class Model:
        async def generate(self, messages, tools, *, system):
            assert [msg.content for msg in messages] == ['Reference data: ["parcel"]', "delivery"]
            return ModelResponse(text="received")

    memory = SQLiteLongTermMemory(
        tmp_path / "memory.sqlite", embedding=MemoryEmbedding("v1", 2, encode)
    )
    await memory.store("key", "parcel")
    await memory.store("unrelated", "tea")
    runtime = AgentRuntime(Agent("chat", model=Model()), plugins=[MemoryPlugin(memory)])
    assert (await runtime.run("delivery")).final_output == "received"
