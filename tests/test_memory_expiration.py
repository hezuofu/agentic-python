import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from agentic import MemoryEmbedding, SQLiteLongTermMemory
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, tenant_scope

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr("agentic.memory.sqlite_memory.time", lambda: NOW.timestamp())


@pytest.mark.parametrize("semantic", [False, True])
async def test_expiration_filters_before_ranking_and_can_be_cleared(tmp_path, semantic):
    path = tmp_path / "memory.sqlite"
    embedding = MemoryEmbedding("test", 2, lambda _: [1, 0]) if semantic else None
    memory = SQLiteLongTermMemory(path, embedding=embedding)
    await memory.store("a", "parcel", expires_at=NOW)
    await memory.store("b", "parcel", expires_at=NOW + timedelta(seconds=1))
    await memory.store("c", "parcel")
    assert [record.key for record in await memory.search("parcel", limit=1)] == ["b"]
    await memory.store("a", "parcel")
    assert [record.key for record in await memory.search("parcel")] == ["a", "b", "c"]
    await memory.store("b", "parcel", expires_at=NOW)
    assert [record.key for record in await memory.search("parcel")] == ["a", "c"]


async def test_prune_is_bounded_scoped_and_cascades(tmp_path):
    path = tmp_path / "memory.sqlite"
    tenant = TenantPrincipal("a", "reader")
    with tenant_scope(tenant):
        memory = SQLiteLongTermMemory(path, embedding=MemoryEmbedding("test", 2, lambda _: [1, 0]))
        other_namespace = SQLiteLongTermMemory(path, namespace="other")
        await other_namespace.store("a", "parcel", expires_at=NOW)
        await memory.store("a", "parcel", expires_at=NOW)
        await memory.store("z", "parcel", expires_at=NOW - timedelta(seconds=1))
        await memory.store("c", "parcel")
    with tenant_scope(TenantPrincipal("b", "reader")):
        other_tenant = SQLiteLongTermMemory(path)
        await other_tenant.store("z", "parcel", expires_at=NOW)
        with pytest.raises(TenantAccessDenied):
            await memory.prune()
    with tenant_scope(tenant):
        assert await memory.prune(limit=1) == 1
        with closing(sqlite3.connect(path)) as conn:
            for table in ("records", "terms", "vectors", "expirations"):
                rows = conn.execute(
                    f"SELECT key FROM agentic_memory_{table} "
                    "WHERE tenant = 'a' AND namespace = 'default' AND key = 'z'"
                ).fetchall()
                assert rows == []
        assert await memory.prune() == 1
        assert await memory.prune() == 0
        assert [record.key for record in await memory.search("parcel")] == ["c"]
        assert await other_namespace.prune() == 1
    with tenant_scope(TenantPrincipal("b", "reader")):
        assert await other_tenant.prune() == 1


async def test_pre_expiration_database_is_upgraded_and_validates_arguments(tmp_path):
    path = tmp_path / "memory.sqlite"
    memory = SQLiteLongTermMemory(path)
    await memory.store("legacy", "parcel", source="policy")
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP TABLE agentic_memory_expirations")
    (legacy,) = await SQLiteLongTermMemory(path).search("parcel")
    assert (legacy.key, legacy.metadata) == ("legacy", {"source": "policy"})
    assert await memory.prune() == 0
    with pytest.raises(ValueError, match="timezone-aware"):
        await memory.store("legacy", "parcel", expires_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError, match="positive SQLite integer"):
        await memory.prune(limit=0)
