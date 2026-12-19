from __future__ import annotations

import asyncio
import heapq
import json
import math
import re
import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from time import time
from typing import Any

from .embedding import MemoryEmbedding
from .long_term import LongTermMemory, MemoryRecord
from .session import await_session_mutation

_HAN = re.compile(r"([\u3400-\u4dbf\u4e00-\u9fff]+)")
_WORDS = re.compile(r"[^\W_]+")
_MAX_QUERY_TERMS = 128
_SCHEMA = """
CREATE TABLE IF NOT EXISTS agentic_memory_records (
    tenant TEXT NOT NULL, namespace TEXT NOT NULL, key TEXT NOT NULL,
    value TEXT NOT NULL, metadata TEXT NOT NULL,
    PRIMARY KEY (tenant, namespace, key)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS agentic_memory_terms (
    tenant TEXT NOT NULL, namespace TEXT NOT NULL, key TEXT NOT NULL, term TEXT NOT NULL,
    PRIMARY KEY (tenant, namespace, key, term),
    FOREIGN KEY (tenant, namespace, key) REFERENCES agentic_memory_records ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS agentic_memory_term_lookup
    ON agentic_memory_terms (tenant, namespace, term, key);
CREATE TABLE IF NOT EXISTS agentic_memory_vectors (
    tenant TEXT NOT NULL, namespace TEXT NOT NULL, key TEXT NOT NULL,
    model_id TEXT NOT NULL, dimensions INTEGER NOT NULL, vector TEXT NOT NULL,
    PRIMARY KEY (tenant, namespace, key),
    FOREIGN KEY (tenant, namespace, key) REFERENCES agentic_memory_records ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS agentic_memory_vector_lookup
    ON agentic_memory_vectors (tenant, namespace, model_id, dimensions);
CREATE TABLE IF NOT EXISTS agentic_memory_expirations (
    tenant TEXT NOT NULL, namespace TEXT NOT NULL, key TEXT NOT NULL, expires_at REAL NOT NULL,
    PRIMARY KEY (tenant, namespace, key),
    FOREIGN KEY (tenant, namespace, key) REFERENCES agentic_memory_records ON DELETE CASCADE
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS agentic_memory_expiration_lookup
    ON agentic_memory_expirations (tenant, namespace, expires_at, key);
"""


def _terms(text: str, *, index: bool = False) -> Iterator[str]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for offset, segment in enumerate(_HAN.split(normalized)):
        if offset % 2:
            if index or len(segment) == 1:
                yield from segment
            yield from (segment[i : i + 2] for i in range(len(segment) - 1))
        else:
            yield from (match[0] for match in _WORDS.finditer(segment))


class SQLiteLongTermMemory(LongTermMemory):
    """Durable lexical or semantic memory bound to the active tenant."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        namespace: str = "default",
        embedding: MemoryEmbedding | None = None,
    ) -> None:
        from ..tenancy import _tenant_id

        if not str(db_path).strip() or str(db_path) == ":memory:":
            raise ValueError("A durable SQLite file path is required")
        if not isinstance(namespace, str) or not namespace.strip():
            raise ValueError("A non-empty memory namespace is required")
        self._path = Path(db_path).expanduser().resolve()
        self._namespace = namespace
        self._tenant = _tenant_id()
        self._embedding = embedding

    def _scope(self) -> tuple[str, str]:
        from ..tenancy import TenantAccessDenied, _tenant_id

        if self._tenant != _tenant_id():
            raise TenantAccessDenied("Long-term memory access denied")
        return self._tenant or "", self._namespace

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path, timeout=5)) as db:
            db.execute("PRAGMA foreign_keys = ON")
            db.executescript(_SCHEMA)
            with db:
                yield db

    async def store(
        self, key: str, value: Any, *, expires_at: datetime | None = None, **metadata: Any
    ) -> None:
        """Upsert a record, optionally expiring it at a timezone-aware instant."""
        scope = self._scope()
        self._validate_key(key)
        deadline = None
        if expires_at is not None:
            if not isinstance(expires_at, datetime) or expires_at.utcoffset() is None:
                raise ValueError("expires_at must be a timezone-aware datetime")
            deadline = expires_at.timestamp()
        payload = json.dumps(value, ensure_ascii=False, allow_nan=False)
        attributes = json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        text = value if isinstance(value, str) else payload
        embedding = self._embedding
        vector = None
        if embedding is not None:
            vector = (
                embedding.model_id,
                embedding.dimensions,
                json.dumps(await embedding.vector(text)),
            )
        await await_session_mutation(
            asyncio.to_thread(self._store, scope, key, payload, attributes, text, vector, deadline)
        )

    def _store(
        self,
        scope: tuple[str, str],
        key: str,
        payload: str,
        attributes: str,
        text: str,
        vector: tuple[str, int, str] | None,
        deadline: float | None,
    ) -> None:
        terms = set(_terms(text, index=True))
        with self._connect() as db:
            db.execute(
                """INSERT INTO agentic_memory_records VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(tenant, namespace, key) DO UPDATE
                SET value = excluded.value, metadata = excluded.metadata""",
                (*scope, key, payload, attributes),
            )
            if deadline is None:
                db.execute(
                    """DELETE FROM agentic_memory_expirations
                    WHERE tenant = ? AND namespace = ? AND key = ?""",
                    (*scope, key),
                )
            else:
                db.execute(
                    """INSERT INTO agentic_memory_expirations VALUES (?, ?, ?, ?)
                    ON CONFLICT(tenant, namespace, key) DO UPDATE
                    SET expires_at = excluded.expires_at""",
                    (*scope, key, deadline),
                )
            db.execute(
                "DELETE FROM agentic_memory_terms WHERE tenant = ? AND namespace = ? AND key = ?",
                (*scope, key),
            )
            db.executemany(
                "INSERT INTO agentic_memory_terms VALUES (?, ?, ?, ?)",
                ((*scope, key, term) for term in terms),
            )
            db.execute(
                "DELETE FROM agentic_memory_vectors WHERE tenant = ? AND namespace = ? AND key = ?",
                (*scope, key),
            )
            if vector is not None:
                db.execute(
                    "INSERT INTO agentic_memory_vectors VALUES (?, ?, ?, ?, ?, ?)",
                    (*scope, key, *vector),
                )

    async def search(self, query: str, *, limit: int = 5) -> list[MemoryRecord]:
        scope = self._scope()
        if type(limit) is not int or not 1 <= limit <= 2**63 - 1:
            raise ValueError("limit must be a positive SQLite integer")
        if not isinstance(query, str):
            raise TypeError("query must be a string")
        if not query.strip():
            return []
        embedding = self._embedding
        if embedding is not None:
            vector = await embedding.vector(query)
            return await asyncio.to_thread(self._search_vectors, scope, embedding, vector, limit)
        return await asyncio.to_thread(self._search, scope, query, limit)

    def _search_vectors(
        self, scope: tuple[str, str], embedding: MemoryEmbedding, vector: list[float], limit: int
    ) -> list[MemoryRecord]:
        with self._connect() as db:
            rows = db.execute(
                """SELECT r.key, r.value, r.metadata, v.vector FROM agentic_memory_vectors AS v
                JOIN agentic_memory_records AS r USING (tenant, namespace, key)
                LEFT JOIN agentic_memory_expirations AS e USING (tenant, namespace, key)
                WHERE v.tenant = ? AND v.namespace = ? AND v.model_id = ? AND v.dimensions = ?
                    AND (e.expires_at IS NULL OR e.expires_at > ?)""",
                (*scope, embedding.model_id, embedding.dimensions, time()),
            )

            def matches():
                for key, value, meta, stored in rows:
                    score = math.fsum(
                        a * b for a, b in zip(vector, json.loads(stored), strict=True)
                    )
                    score = max(-1.0, min(1.0, score))
                    if score >= embedding.min_similarity:
                        yield -score, key, value, meta

            return [
                MemoryRecord(key, json.loads(value), json.loads(meta))
                for _, key, value, meta in heapq.nsmallest(limit, matches())
            ]

    def _search(self, scope: tuple[str, str], query: str, limit: int) -> list[MemoryRecord]:
        terms: set[str] = set()
        for term in _terms(query):
            terms.add(term)
            if len(terms) == _MAX_QUERY_TERMS:
                break
        if not terms:
            return []
        placeholders = ",".join("?" for _ in terms)
        with self._connect() as db:
            rows = db.execute(
                f"""SELECT r.key, r.value, r.metadata FROM (
                    SELECT t.key, count(*) AS score FROM agentic_memory_terms AS t
                    LEFT JOIN agentic_memory_expirations AS e USING (tenant, namespace, key)
                    WHERE t.tenant = ? AND t.namespace = ? AND t.term IN ({placeholders})
                        AND (e.expires_at IS NULL OR e.expires_at > ?)
                    GROUP BY t.key ORDER BY score DESC, t.key ASC LIMIT ?
                ) AS matches JOIN agentic_memory_records AS r
                    ON r.tenant = ? AND r.namespace = ? AND r.key = matches.key
                ORDER BY matches.score DESC, r.key ASC""",
                (*scope, *terms, time(), limit, *scope),
            )
            return [
                MemoryRecord(key, json.loads(value), json.loads(meta)) for key, value, meta in rows
            ]

    async def prune(self, *, limit: int = 1_000) -> int:
        """Delete up to limit expired records in the current scope and return the count."""
        scope = self._scope()
        if type(limit) is not int or not 1 <= limit <= 2**63 - 1:
            raise ValueError("limit must be a positive SQLite integer")
        return await await_session_mutation(asyncio.to_thread(self._prune, scope, limit))

    def _prune(self, scope: tuple[str, str], limit: int) -> int:
        with self._connect() as db:
            cursor = db.execute(
                """DELETE FROM agentic_memory_records WHERE tenant = ? AND namespace = ?
                AND key IN (
                    SELECT e.key FROM agentic_memory_expirations AS e
                    WHERE e.tenant = ? AND e.namespace = ? AND e.expires_at <= ?
                    ORDER BY e.expires_at, e.key LIMIT ?
                )""",
                (*scope, *scope, time(), limit),
            )
            return cursor.rowcount

    async def delete(self, key: str) -> bool:
        scope = self._scope()
        self._validate_key(key)
        return await await_session_mutation(asyncio.to_thread(self._delete, scope, key))

    def _delete(self, scope: tuple[str, str], key: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                "DELETE FROM agentic_memory_records WHERE tenant = ? AND namespace = ? AND key = ?",
                (*scope, key),
            )
            return cursor.rowcount != 0

    @staticmethod
    def _validate_key(key: str) -> None:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("A non-empty memory key is required")
