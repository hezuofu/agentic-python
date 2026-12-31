from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from fastapi import Response

from agentic import RunResult
from agentic.tenancy import TenantPrincipal
from api.schemas.artifacts import ArtifactMediaType, ArtifactView, FileView

from .storage import (
    StorageRegistry,
    check_data,
    default_registry,
    infer_media_type,
    make_key,
    name_from_key,
    valid_name,
)
from .workspace import WorkspaceError

_PREVIEW_TYPES = frozenset({"text/plain", "application/json", "image/png", "image/jpeg"})
_MEDIA_TYPES: dict[str, ArtifactMediaType] = {
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
}


@dataclass(frozen=True, slots=True)
class Artifact:
    """A file declared by a tool: either inline bytes or a backend-neutral URI."""

    name: str
    media_type: ArtifactMediaType
    content: bytes | None = None
    uri: str | None = None


def _valid_name(name: str) -> bool:
    return valid_name(name)


def _infer_media_type(path: str, explicit: str | None) -> ArtifactMediaType:
    return infer_media_type(path, explicit)  # type: ignore[return-value]


def _iter_file_declarations(
    output: Any,
) -> Sequence[tuple[str, Any, str | None, str | None]]:
    """Recognize JSON-safe file declarations in structured tool outputs.

    A tool publishes a created or modified file by returning
    ``{"path": "docs/report.md", "content": "..."}`` (optionally ``media_type``),
    or ``{"uri": "local://...", "name": "docs/report.md"}`` for an existing file
    in local, server or cloud storage. ``{"files": [...]}`` /
    ``{"artifacts": [...]}`` cover multiple files.
    """
    if isinstance(output, Mapping):
        media_type = output.get("media_type")
        media_type = media_type if isinstance(media_type, str) else None
        uri = output.get("uri")
        if isinstance(uri, str) and "://" in uri:
            path = output.get("path") or output.get("name") or name_from_key(uri)
            if isinstance(path, str):
                return [(path, None, media_type, uri)]
        path = output.get("path")
        if isinstance(path, str) and ("content" in output or "data" in output):
            content = output["content"] if "content" in output else output["data"]
            return [(path, content, media_type, None)]
        found: list[tuple[str, Any, str | None, str | None]] = []
        for key in ("files", "artifacts"):
            items = output.get(key)
            if isinstance(items, list | tuple):
                for item in items:
                    found.extend(_iter_file_declarations(item))
        return found
    if isinstance(output, list | tuple):
        found = []
        for item in output:
            found.extend(_iter_file_declarations(item))
        return found
    return ()


def tool_file_artifacts(result: RunResult) -> Sequence[Artifact]:
    """Collect files created or modified by tools; never the assistant's text output."""
    artifacts: list[Artifact] = []
    for item in result.new_items:
        for path, content, media_type, uri in _iter_file_declarations(item):
            kind = _infer_media_type(path, media_type)
            if uri is not None:
                artifacts.append(Artifact(name=path, media_type=kind, uri=uri))
                continue
            if isinstance(content, str):
                content = content.encode("utf-8")
            if not isinstance(content, bytes):
                raise WorkspaceError("invalid_artifact", 422)
            artifacts.append(Artifact(name=path, media_type=kind, content=content))
    return artifacts


class ArtifactStore:
    """Index produced files as backend-neutral references; store bytes via StorageRegistry."""

    def __init__(
        self,
        path: str | Path,
        *,
        publish: Callable[[RunResult], Sequence[Artifact]] = tool_file_artifacts,
        registry: StorageRegistry | None = None,
        default_backend: Callable[[], str] | None = None,
    ):
        self.path = Path(path).resolve()
        self.publish = publish
        self.registry = registry or default_registry(self.path)
        self.default_backend = default_backend

    def use_registry(self, registry: StorageRegistry) -> None:
        self.registry = registry

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS run_artifacts (
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                run_id TEXT NOT NULL, name TEXT NOT NULL, media_type TEXT NOT NULL,
                content BLOB NOT NULL DEFAULT X'', uri TEXT, etag TEXT,
                size INTEGER NOT NULL DEFAULT 0)""")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(run_artifacts)")}
            for column, ddl in (
                ("uri", "TEXT"),
                ("etag", "TEXT"),
                ("size", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if column not in columns:
                    db.execute(f"ALTER TABLE run_artifacts ADD COLUMN {column} {ddl}")
            db.execute(
                "CREATE INDEX IF NOT EXISTS artifact_owner ON run_artifacts "
                "(tenant, subject, run_id)"
            )
        except Exception:
            db.close()
            raise
        return db

    async def record(
        self, principal: TenantPrincipal, run_id: str, result: RunResult
    ) -> list[ArtifactView]:
        artifacts = self.publish(result)
        if len(artifacts) > 8:
            raise WorkspaceError("artifact_limit", 413)
        records = []
        for item in artifacts:
            if (
                not isinstance(item, Artifact)
                or item.media_type not in _PREVIEW_TYPES
                or not valid_name(item.name)
            ):
                raise WorkspaceError("invalid_artifact", 422)
            if item.uri is not None:
                backend, key = self.registry.parse(item.uri)
                ref = await backend.head(key)
            else:
                data = check_data(item.content or b"")
                key = make_key(principal.tenant_id, principal.subject, "artifacts", item.name)
                scheme = self.default_backend() if self.default_backend else self.registry.default
                ref = await self.registry.backend(scheme).put(key, data, media_type=item.media_type)
            records.append(
                (
                    uuid4().hex,
                    principal.tenant_id,
                    principal.subject,
                    run_id,
                    item.name,
                    item.media_type,
                    b"",
                    ref.uri,
                    ref.etag,
                    ref.size,
                )
            )
        with closing(self._open()) as db, db:
            db.executemany(
                "INSERT INTO run_artifacts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", records
            )
        return self.list_artifacts(principal, run_id)

    def list_artifacts(self, principal: TenantPrincipal, run_id: str) -> list[ArtifactView]:
        with closing(self._open()) as db:
            return [
                ArtifactView.model_validate(dict(row))
                for row in db.execute(
                    "SELECT id, run_id, name, media_type, size "
                    "FROM run_artifacts WHERE tenant=? AND subject=? AND run_id=? ORDER BY rowid",
                    (principal.tenant_id, principal.subject, run_id),
                )
            ]

    def _row(self, principal: TenantPrincipal, file_id: str) -> sqlite3.Row:
        with closing(self._open()) as db:
            row: sqlite3.Row | None = db.execute(
                "SELECT * FROM run_artifacts WHERE tenant=? AND subject=? AND id=?",
                (principal.tenant_id, principal.subject, file_id),
            ).fetchone()
        if row is None:
            raise WorkspaceError("artifact_not_found", 404)
        return row

    async def _uri_of(self, row: sqlite3.Row) -> str:
        uri = row["uri"]
        if uri:
            return str(uri)
        # Lazily migrate legacy rows that still keep bytes in the index table.
        key = make_key(row["tenant"], row["subject"], "artifacts", row["name"])
        scheme = self.default_backend() if self.default_backend else self.registry.default
        ref = await self.registry.backend(scheme).put(
            key, bytes(row["content"]), media_type=row["media_type"]
        )
        with closing(self._open()) as db, db:
            db.execute(
                "UPDATE run_artifacts SET uri=?, etag=?, size=?, content=X'' WHERE id=?",
                (ref.uri, ref.etag, ref.size, row["id"]),
            )
        return ref.uri

    def _view(self, row: sqlite3.Row, uri: str | None) -> FileView:
        return FileView(
            id=row["id"],
            run_id=row["run_id"],
            name=row["name"],
            media_type=row["media_type"],
            size=row["size"],
            uri=uri,
            etag=row["etag"],
        )

    def list_files(
        self, principal: TenantPrincipal, *, run_id: str | None = None
    ) -> list[FileView]:
        with closing(self._open()) as db:
            sql = "SELECT * FROM run_artifacts WHERE tenant=? AND subject=?"
            args: list[Any] = [principal.tenant_id, principal.subject]
            if run_id:
                sql += " AND run_id=?"
                args.append(run_id)
            sql += " ORDER BY rowid DESC LIMIT 100"
            rows = db.execute(sql, args).fetchall()
        return [self._view(row, row["uri"]) for row in rows]

    async def get_file(self, principal: TenantPrincipal, file_id: str) -> FileView:
        row = self._row(principal, file_id)
        return self._view(row, await self._uri_of(row))

    async def preview(self, principal: TenantPrincipal, run_id: str, artifact_id: str) -> Response:
        row = self._row(principal, artifact_id)
        if row["run_id"] != run_id:
            raise WorkspaceError("artifact_not_found", 404)
        return await self.content(principal, artifact_id)

    async def content(self, principal: TenantPrincipal, file_id: str) -> Response:
        file, data = await self.read_file(principal, file_id)
        return Response(
            data,
            media_type=file.media_type,
            headers={
                **_HEADERS,
                "Content-Disposition": f'inline; filename="{PurePosixPath(file.name).name}"',
            },
        )

    async def read_file(self, principal: TenantPrincipal, file_id: str) -> tuple[FileView, bytes]:
        """Read authorized artifact metadata and bytes without an HTTP response."""
        row = self._row(principal, file_id)
        uri = await self._uri_of(row)
        return self._view(row, uri), await self.registry.get(uri)

    async def file_url(
        self, principal: TenantPrincipal, file_id: str, *, expires_in: int = 900
    ) -> dict[str, int | str]:
        row = self._row(principal, file_id)
        uri = await self._uri_of(row)
        signed = await self.registry.presign(uri, expires_in=expires_in)
        return {
            "url": signed or f"/v1/files/{file_id}/content",
            "expires_in": expires_in if signed else 0,
        }

    async def delete_file(self, principal: TenantPrincipal, file_id: str) -> None:
        row = self._row(principal, file_id)
        if row["uri"]:
            await self.registry.delete(row["uri"])
        with closing(self._open()) as db, db:
            db.execute(
                "DELETE FROM run_artifacts WHERE tenant=? AND subject=? AND id=?",
                (principal.tenant_id, principal.subject, file_id),
            )
