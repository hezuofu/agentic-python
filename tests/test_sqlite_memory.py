import asyncio
import sqlite3
from contextlib import closing

import pytest

from agentic import MemoryRecord, SQLiteLongTermMemory
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope


async def test_reopen_search_upsert_and_delete(tmp_path):
    path = tmp_path / "memory.sqlite"
    first = SQLiteLongTermMemory(path)
    await asyncio.gather(
        first.store("z", "tea"),
        first.store("a", "tea?"),
        first.store("catalog", {"offer": "Tea, CAFÉ", "name": "绿茶套装"}, source="menu"),
    )
    reopened = SQLiteLongTermMemory(path)
    assert [r.key for r in await reopened.search("TEA café")] == ["catalog", "a", "z"]
    assert await reopened.search("tea café", limit=1) == [
        MemoryRecord("catalog", {"offer": "Tea, CAFÉ", "name": "绿茶套装"}, {"source": "menu"})
    ]
    assert [r.key for r in await reopened.search("绿茶")] == ["catalog"]
    assert not await reopened.search("menu")
    assert not await reopened.search("...")
    await reopened.store("catalog", "coffee")
    assert not await first.search("café")
    assert await first.search("coffee") == [MemoryRecord("catalog", "coffee", {})]
    assert await reopened.delete("catalog")
    assert not await reopened.delete("catalog")
    assert not await first.search("coffee")


async def test_tenant_and_namespace_isolation_on_a_shared_file(tmp_path):
    path = tmp_path / "memory.sqlite"
    local = SQLiteLongTermMemory(path)
    await local.store("same", "topic local")
    alice = TenantPrincipal("a", "alice")
    bob = TenantPrincipal("b", "bob")
    with tenant_scope(alice):
        first = SQLiteLongTermMemory(path)
        await first.store("same", "topic alice")
        other = SQLiteLongTermMemory(path, namespace="other")
        await other.store("same", "topic other")
        with pytest.raises(TenantAccessDenied):
            await local.search("topic")
    with tenant_scope(bob):
        second = SQLiteLongTermMemory(path)
        await second.store("same", "topic bob")
        assert [r.value for r in await second.search("topic")] == ["topic bob"]
        with pytest.raises(TenantAccessDenied):
            await first.store("same", "bad")
        with pytest.raises(TenantAccessDenied):
            await first.delete("same")
    with pytest.raises(TenantAccessDenied):
        await first.search("topic")
    with tenant_scope(TenantPrincipal("a", "teammate")):
        assert [r.value for r in await first.search("topic")] == ["topic alice"]
        assert [r.value for r in await other.search("topic")] == ["topic other"]
    assert [r.value for r in await local.search("topic")] == ["topic local"]


async def test_failed_reindex_rolls_back_record_and_terms(tmp_path):
    path = tmp_path / "memory.sqlite"
    memory = SQLiteLongTermMemory(path)
    await memory.store("key", "original", revision=1)
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            """CREATE TRIGGER reject_term BEFORE INSERT ON agentic_memory_terms
            WHEN NEW.term = 'reject' BEGIN SELECT RAISE(ABORT, 'test failure'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError):
        await memory.store("key", "reject other", revision=2)
    assert not await memory.search("reject other")
    assert await memory.search("original") == [MemoryRecord("key", "original", {"revision": 1})]


async def test_invalid_input_and_unavailable_database(tmp_path):
    with pytest.raises(ValueError):
        SQLiteLongTermMemory(":memory:")
    memory = SQLiteLongTermMemory(tmp_path / "memory.sqlite")
    with pytest.raises(ValueError):
        await memory.search("tea", limit=0)
    with pytest.raises(ValueError):
        await memory.store(" ", "value")
    with pytest.raises(TypeError):
        await memory.store("key", object())
    assert not await memory.search("key")
    missing = SQLiteLongTermMemory(tmp_path / "missing" / "memory.sqlite")
    with pytest.raises(sqlite3.OperationalError):
        await missing.search("query")
