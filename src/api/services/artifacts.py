from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import Response
from pydantic import JsonValue

from agentic import RunResult
from agentic.tenancy import TenantPrincipal
from api.schemas.artifacts import ArtifactMediaType, ArtifactView

from .workspace import WorkspaceError

_PREVIEW_TYPES = frozenset({"text/plain", "application/json", "image/png", "image/jpeg"})
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
}


@dataclass(frozen=True, slots=True)
class Artifact:
    name: str
    media_type: ArtifactMediaType
    content: bytes


def output_artifacts(result: RunResult, output: JsonValue) -> Sequence[Artifact]:
    if isinstance(output, str):
        return [Artifact("output.txt", "text/plain", output.encode("utf-8"))]
    return [Artifact("output.json", "application/json", json.dumps(output).encode("utf-8"))]


class ArtifactStore:
    """Store bytes from trusted publishers without exposing host paths."""

    def __init__(
        self,
        path: str | Path,
        *,
        publish: Callable[[RunResult, JsonValue], Sequence[Artifact]] = output_artifacts,
    ):
        self.path = Path(path).resolve()
        self.publish = publish

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS run_artifacts (
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                run_id TEXT NOT NULL, name TEXT NOT NULL, media_type TEXT NOT NULL,
                content BLOB NOT NULL)""")
            db.execute(
                "CREATE INDEX IF NOT EXISTS artifact_owner ON run_artifacts "
                "(tenant, subject, run_id)"
            )
        except Exception:
            db.close()
            raise
        return db

    async def record(
        self, principal: TenantPrincipal, run_id: str, result: RunResult, output: JsonValue
    ) -> list[ArtifactView]:
        return await asyncio.to_thread(self._record, principal, run_id, result, output)

    def _record(
        self, principal: TenantPrincipal, run_id: str, result: RunResult, output: JsonValue
    ) -> list[ArtifactView]:
        artifacts = self.publish(result, output)
        if len(artifacts) > 8:
            raise WorkspaceError("artifact_limit", 413)
        records = []
        for item in artifacts:
            if (
                not isinstance(item, Artifact)
                or item.media_type not in _PREVIEW_TYPES
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,127}", item.name)
                or not isinstance(item.content, bytes)
            ):
                raise WorkspaceError("invalid_artifact", 422)
            if len(item.content) > 2_000_000:
                raise WorkspaceError("artifact_limit", 413)
            records.append(
                (
                    uuid4().hex,
                    principal.tenant_id,
                    principal.subject,
                    run_id,
                    item.name,
                    item.media_type,
                    item.content,
                )
            )
        with closing(self._open()) as db, db:
            db.executemany("INSERT INTO run_artifacts VALUES (?, ?, ?, ?, ?, ?, ?)", records)
        return self.list(principal, run_id)

    def list(self, principal: TenantPrincipal, run_id: str) -> list[ArtifactView]:
        with closing(self._open()) as db:
            return [
                ArtifactView.model_validate(dict(row))
                for row in db.execute(
                    "SELECT id, run_id, name, media_type, length(content) AS size "
                    "FROM run_artifacts WHERE tenant=? AND subject=? AND run_id=? ORDER BY rowid",
                    (principal.tenant_id, principal.subject, run_id),
                )
            ]

    def preview(self, principal: TenantPrincipal, run_id: str, artifact_id: str) -> Response:
        with closing(self._open()) as db:
            row = db.execute(
                "SELECT name, media_type, content FROM run_artifacts "
                "WHERE tenant=? AND subject=? AND run_id=? AND id=?",
                (principal.tenant_id, principal.subject, run_id, artifact_id),
            ).fetchone()
        if row is None:
            raise WorkspaceError("artifact_not_found", 404)
        return Response(
            row["content"],
            media_type=row["media_type"],
            headers={
                **_HEADERS,
                "Content-Disposition": f'inline; filename="{row["name"]}"',
            },
        )
