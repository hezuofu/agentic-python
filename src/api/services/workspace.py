from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import cast, overload
from uuid import uuid4

from agentic.agent import Message
from agentic.checkpoints import _message_data, _restore_history
from agentic.tenancy import TenantPrincipal
from api.schemas.workspace import (
    ProjectView,
    SessionHistory,
    SessionSearchHit,
    SessionSearchPage,
    SessionVersion,
    SessionView,
    StepView,
)


class WorkspaceError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class WorkspaceStore:
    """Local SQLite projects and append-only conversation versions."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()
        self._locks = tuple(asyncio.Lock() for _ in range(64))

    def lock(self, session_id: str) -> asyncio.Lock:
        return self._locks[hash(session_id) % len(self._locks)]

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_projects (
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                title TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_sessions (
                id TEXT PRIMARY KEY, project_id TEXT NOT NULL
                REFERENCES workspace_projects(id) ON DELETE CASCADE,
                title TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_versions (
                session_id TEXT NOT NULL REFERENCES workspace_sessions(id) ON DELETE CASCADE,
                version INTEGER NOT NULL, run_id TEXT, history TEXT NOT NULL,
                PRIMARY KEY(session_id, version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_run_sessions (
                run_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                session_id TEXT NOT NULL, base_version INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_steps (
                session_id TEXT NOT NULL REFERENCES workspace_sessions(id) ON DELETE CASCADE,
                run_id TEXT NOT NULL, turn INTEGER NOT NULL, agent TEXT NOT NULL,
                history TEXT NOT NULL, PRIMARY KEY(session_id, run_id, turn))""")
            db.execute("""CREATE TABLE IF NOT EXISTS workspace_step_branches (
                session_id TEXT PRIMARY KEY REFERENCES workspace_sessions(id) ON DELETE CASCADE,
                agent TEXT NOT NULL)""")
            self._migrate_sessions(db)
            yield db

    @staticmethod
    def _migrate_sessions(db: sqlite3.Connection) -> None:
        """Add the columns that older databases lack, then backfill their timestamps."""
        columns = {str(row["name"]) for row in db.execute("PRAGMA table_info(workspace_sessions)")}
        added = False
        if "updated_at" not in columns:
            db.execute(
                "ALTER TABLE workspace_sessions ADD COLUMN updated_at REAL NOT NULL DEFAULT 0"
            )
            added = True
        if "archived" not in columns:
            db.execute(
                "ALTER TABLE workspace_sessions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0"
            )
        if added:
            db.execute(
                "UPDATE workspace_sessions SET updated_at=CAST(strftime('%s','now') AS REAL) "
                "WHERE updated_at=0"
            )

    def bind_run(self, principal: TenantPrincipal, run_id: str, key: str, version: int) -> None:
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self._session(db, principal, key)
            if session["version"] != version:
                raise WorkspaceError("session_conflict", 409)
            db.execute(
                "INSERT INTO workspace_run_sessions VALUES (?, ?, ?, ?, ?)",
                (run_id, principal.tenant_id, principal.subject, key, version),
            )

    def run_session(self, principal: TenantPrincipal, run_id: str) -> tuple[str, int] | None:
        with self._db() as db:
            row = db.execute(
                "SELECT * FROM workspace_run_sessions WHERE run_id=?", (run_id,)
            ).fetchone()
            if row is None:
                return None
            if (row["tenant"], row["subject"]) != (principal.tenant_id, principal.subject):
                raise WorkspaceError("run_not_found", 404)
            return row["session_id"], row["base_version"]

    @staticmethod
    def _project(db: sqlite3.Connection, principal: TenantPrincipal, key: str) -> sqlite3.Row:
        row = db.execute(
            "SELECT id, title FROM workspace_projects WHERE id=? AND tenant=? AND subject=?",
            (key, principal.tenant_id, principal.subject),
        ).fetchone()
        if row is None:
            raise WorkspaceError("project_not_found", 404)
        return cast(sqlite3.Row, row)

    @staticmethod
    def _session(db: sqlite3.Connection, principal: TenantPrincipal, key: str) -> sqlite3.Row:
        row = db.execute(
            "SELECT s.* FROM workspace_sessions s JOIN workspace_projects p ON p.id=s.project_id "
            "WHERE s.id=? AND p.tenant=? AND p.subject=?",
            (key, principal.tenant_id, principal.subject),
        ).fetchone()
        if row is None:
            raise WorkspaceError("session_not_found", 404)
        return cast(sqlite3.Row, row)

    @overload
    def projects(self, principal: TenantPrincipal) -> list[ProjectView]: ...

    @overload
    def projects(self, principal: TenantPrincipal, title: str) -> ProjectView: ...

    def projects(
        self, principal: TenantPrincipal, title: str | None = None
    ) -> list[ProjectView] | ProjectView:
        with self._db() as db:
            if title is None:
                return [
                    ProjectView.model_validate(dict(row))
                    for row in db.execute(
                        "SELECT id, title FROM workspace_projects WHERE tenant=? AND subject=? "
                        "ORDER BY rowid DESC LIMIT 100",
                        (principal.tenant_id, principal.subject),
                    )
                ]
            key = uuid4().hex
            db.execute(
                "INSERT INTO workspace_projects VALUES (?, ?, ?, ?)",
                (key, principal.tenant_id, principal.subject, title),
            )
            return ProjectView(id=key, title=title)

    @overload
    def sessions(self, principal: TenantPrincipal, project_id: str, title: str) -> SessionView: ...

    @overload
    def sessions(
        self,
        principal: TenantPrincipal,
        project_id: str,
        title: None = None,
        *,
        view: str = "active",
    ) -> list[SessionView]: ...

    def sessions(
        self,
        principal: TenantPrincipal,
        project_id: str,
        title: str | None = None,
        *,
        view: str = "active",
    ) -> list[SessionView] | SessionView:
        with self._db() as db:
            self._project(db, principal, project_id)
            if title is not None:
                return self._create_session(db, project_id, title, "[]")
            sql = "SELECT * FROM workspace_sessions WHERE project_id=?"
            if view == "active":
                sql += " AND archived=0"
            elif view == "archived":
                sql += " AND archived=1"
            sql += " ORDER BY updated_at DESC, rowid DESC LIMIT 100"
            return [SessionView.model_validate(dict(row)) for row in db.execute(sql, (project_id,))]

    def session(self, principal: TenantPrincipal, key: str) -> SessionView:
        with self._db() as db:
            return SessionView.model_validate(dict(self._session(db, principal, key)))

    def update_session(
        self,
        principal: TenantPrincipal,
        key: str,
        *,
        title: str | None = None,
        archived: bool | None = None,
    ) -> SessionView:
        assignments = []
        params: list[object] = []
        if title is not None:
            assignments.extend(["title=?", "updated_at=?"])
            params.extend([title, time.time()])
        if archived is not None:
            assignments.append("archived=?")
            params.append(1 if archived else 0)
        with self._db() as db:
            self._session(db, principal, key)
            db.execute(
                f"UPDATE workspace_sessions SET {', '.join(assignments)} WHERE id=?",
                (*params, key),
            )
            return SessionView.model_validate(dict(self._session(db, principal, key)))

    def rename_project(self, principal: TenantPrincipal, key: str, title: str) -> ProjectView:
        with self._db() as db:
            self._project(db, principal, key)
            db.execute("UPDATE workspace_projects SET title=? WHERE id=?", (title, key))
            return ProjectView(id=key, title=title)

    def delete_project(self, principal: TenantPrincipal, key: str) -> None:
        with self._db() as db:
            self._project(db, principal, key)
            db.execute(
                "DELETE FROM workspace_run_sessions WHERE session_id IN "
                "(SELECT id FROM workspace_sessions WHERE project_id=?)",
                (key,),
            )
            db.execute("DELETE FROM workspace_projects WHERE id=?", (key,))

    def search_sessions(
        self, principal: TenantPrincipal, query: str, *, limit: int, offset: int
    ) -> SessionSearchPage:
        with self._db() as db:
            db.create_function("casefold", 1, lambda value: (value or "").casefold())
            rows = db.execute(
                """SELECT s.*, p.title AS project_title FROM workspace_projects p
                JOIN workspace_sessions s ON s.project_id=p.id
                JOIN workspace_versions v ON v.session_id=s.id AND v.version=s.version
                WHERE p.tenant=:tenant AND p.subject=:subject AND (
                    instr(casefold(s.title), :query) > 0 OR EXISTS (
                        SELECT 1 FROM json_each(v.history) m
                        WHERE json_extract(m.value, '$.role') IN ('user', 'assistant')
                        AND json_type(m.value, '$.content') = 'text'
                        AND instr(casefold(CAST(json_extract(m.value, '$.content') AS TEXT)),
                                  :query) > 0
                    )
                ) ORDER BY s.rowid DESC LIMIT :limit OFFSET :offset""",
                {
                    "tenant": principal.tenant_id,
                    "subject": principal.subject,
                    "query": query.casefold(),
                    "limit": limit + 1,
                    "offset": offset,
                },
            ).fetchall()
            return SessionSearchPage(
                items=[self._search_hit(db, row, query) for row in rows[:limit]],
                next_offset=offset + limit if len(rows) > limit else None,
            )

    @staticmethod
    def _excerpt(history: str, needle: str) -> tuple[int | None, str | None]:
        """Locate the first user/assistant message that contains the needle."""
        try:
            messages = json.loads(history)
        except ValueError:
            return None, None
        if not isinstance(messages, list):
            return None, None
        for index, message in enumerate(messages):
            if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
                continue
            content = message.get("content")
            if not isinstance(content, str):
                continue
            position = content.casefold().find(needle)
            if position < 0:
                continue
            start = max(0, position - 40)
            end = min(len(content), position + len(needle) + 40)
            snippet = content[start:end].replace("\n", " ").strip()
            if start or end < len(content):
                snippet = f"…{snippet}…"
            return index, snippet
        return None, None

    @classmethod
    def _search_hit(cls, db: sqlite3.Connection, row: sqlite3.Row, query: str) -> SessionSearchHit:
        data = dict(row)
        index, excerpt = cls._excerpt(
            cls._history(db, data["id"], data["version"]), query.casefold()
        )
        return SessionSearchHit.model_validate({**data, "message_index": index, "excerpt": excerpt})

    @staticmethod
    def _create_session(
        db: sqlite3.Connection, project_id: str, title: str, history: str
    ) -> SessionView:
        key = uuid4().hex
        stamp = time.time()
        db.execute(
            "INSERT INTO workspace_sessions (id, project_id, title, version, updated_at, archived) "
            "VALUES (?, ?, ?, 0, ?, 0)",
            (key, project_id, title, stamp),
        )
        db.execute("INSERT INTO workspace_versions VALUES (?, 0, NULL, ?)", (key, history))
        return SessionView(
            id=key, project_id=project_id, title=title, version=0, updated_at=stamp, archived=False
        )

    @staticmethod
    def _history(db: sqlite3.Connection, key: str, version: int) -> str:
        row = db.execute(
            "SELECT history FROM workspace_versions WHERE session_id=? AND version=?",
            (key, version),
        ).fetchone()
        if row is None:
            raise WorkspaceError("version_not_found", 404)
        return str(row[0])

    def history(
        self, principal: TenantPrincipal, key: str, version: int | None = None
    ) -> SessionHistory:
        with self._db() as db:
            session = dict(self._session(db, principal, key))
            selected = session["version"] if version is None else version
            return SessionHistory.model_validate(
                {
                    **session,
                    "version": selected,
                    "history": json.loads(self._history(db, key, selected)),
                }
            )

    def versions(self, principal: TenantPrincipal, key: str) -> list[SessionVersion]:
        with self._db() as db:
            self._session(db, principal, key)
            return [
                SessionVersion.model_validate(dict(row))
                for row in db.execute(
                    "SELECT version, run_id FROM workspace_versions WHERE session_id=? "
                    "ORDER BY version DESC LIMIT 100",
                    (key,),
                )
            ]

    def branch(
        self,
        principal: TenantPrincipal,
        key: str,
        version: int,
        title: str,
        before_message: int | None = None,
    ) -> SessionView:
        with self._db() as db:
            session = self._session(db, principal, key)
            history = self._history(db, key, version)
            if before_message is not None:
                messages = json.loads(history)
                if before_message >= len(messages) or messages[before_message]["role"] != "user":
                    raise WorkspaceError("invalid_branch_message", 422)
                history = json.dumps(messages[:before_message])
            return self._create_session(db, session["project_id"], title, history)

    def save_step(
        self,
        principal: TenantPrincipal,
        key: str,
        run_id: str,
        turn: int,
        agent: str,
        messages: list[Message],
    ) -> None:
        history = json.dumps([_message_data(message) for message in messages], allow_nan=False)
        if len(history) > 2_000_000:
            raise WorkspaceError("history_too_large", 413)
        with self._db() as db:
            self._session(db, principal, key)
            db.execute(
                "INSERT OR REPLACE INTO workspace_steps VALUES (?, ?, ?, ?, ?)",
                (key, run_id, turn, agent, history),
            )

    def steps(self, principal: TenantPrincipal, key: str, run_id: str) -> list[StepView]:
        with self._db() as db:
            self._session(db, principal, key)
            return [
                StepView.model_validate(dict(row))
                for row in db.execute(
                    "SELECT turn, agent FROM workspace_steps WHERE session_id=? AND run_id=? "
                    "ORDER BY turn",
                    (key, run_id),
                )
            ]

    def branch_step(
        self, principal: TenantPrincipal, key: str, run_id: str, turn: int, title: str
    ) -> SessionView:
        with self._db() as db:
            session = self._session(db, principal, key)
            row = db.execute(
                "SELECT history, agent FROM workspace_steps "
                "WHERE session_id=? AND run_id=? AND turn=?",
                (key, run_id, turn),
            ).fetchone()
            if row is None:
                raise WorkspaceError("step_not_found", 404)
            branch = self._create_session(db, session["project_id"], title, row["history"])
            db.execute(
                "INSERT INTO workspace_step_branches VALUES (?, ?)", (branch.id, row["agent"])
            )
            return branch

    def continuation_agent(self, principal: TenantPrincipal, key: str) -> str:
        with self._db() as db:
            session = self._session(db, principal, key)
            row = db.execute(
                "SELECT agent FROM workspace_step_branches WHERE session_id=?", (key,)
            ).fetchone()
            if row is None or session["version"] != 0:
                raise WorkspaceError("continuation_unavailable", 409)
            return str(row["agent"])

    def delete(self, principal: TenantPrincipal, key: str) -> None:
        with self._db() as db:
            self._session(db, principal, key)
            db.execute("DELETE FROM workspace_sessions WHERE id=?", (key,))

    async def delete_session(self, principal: TenantPrincipal, key: str) -> None:
        async with self.lock(key):
            await asyncio.to_thread(self.delete, principal, key)

    def commit(
        self,
        principal: TenantPrincipal,
        key: str,
        version: int,
        run_id: str,
        messages: list[Message],
    ) -> None:
        history = json.dumps([_message_data(message) for message in messages], allow_nan=False)
        if len(history) > 2_000_000:
            raise WorkspaceError("history_too_large", 413)
        with self._db() as db:
            self._session(db, principal, key)
            cursor = db.execute(
                "UPDATE workspace_sessions SET version=version+1, updated_at=? "
                "WHERE id=? AND version=?",
                (time.time(), key, version),
            )
            if cursor.rowcount != 1:
                raise WorkspaceError("session_conflict", 409)
            db.execute(
                "INSERT INTO workspace_versions VALUES (?, ?, ?, ?)",
                (key, version + 1, run_id, history),
            )

    async def load(self, principal: TenantPrincipal, key: str) -> tuple[int, list[Message]]:
        record = await asyncio.to_thread(self.history, principal, key)
        return record.version, _restore_history([item.model_dump() for item in record.history])
