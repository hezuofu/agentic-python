from __future__ import annotations

import base64
import binascii
import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing, suppress
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

from agentic.tenancy import TenantPrincipal
from api.schemas.artifacts import FileView
from api.schemas.knowledge import (
    KnowledgeDocumentDetail,
    KnowledgeDocumentView,
    KnowledgeFolderView,
    KnowledgeTaskGroup,
)
from api.services.artifacts import ArtifactStore
from api.services.storage import MAX_FILE_BYTES, FileRef, StorageRegistry, check_data, make_key
from api.services.workspace import WorkspaceError, WorkspaceStore

_MEDIA_BY_SUFFIX: dict[str, str] = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".htm": "text/html",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_TEXT_TYPES = frozenset(
    {"text/markdown", "text/plain", "text/csv", "application/json", "text/html"}
)
_LINK_TYPE = "text/uri-list"
_BAD_NAME = re.compile(r"[\\/\x00-\x1f\x7f]")
_SAFE_EXT = re.compile(r"^\.[a-z0-9]{1,8}$")
_MAX_FILENAME = 200
_MAX_EDIT_CHARS = 200_000
_UNFILED = "root"


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_name(name: str, *, label: str, limit: int = _MAX_FILENAME) -> str:
    value = name.strip()
    if not value or len(value) > limit or _BAD_NAME.search(value) or value in {".", ".."}:
        raise WorkspaceError(f"invalid_{label}_name", 422)
    return value


def _key_name(name: str) -> str:
    """ASCII-safe object key segment; display names keep the original unicode text."""
    path = PurePosixPath(name)
    suffix = path.suffix.lower()
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", path.stem).strip("-")[:64] or f"doc-{uuid4().hex[:8]}"
    return f"{stem}{suffix if _SAFE_EXT.fullmatch(suffix) else ''}"


def _media_for(name: str) -> str:
    media = _MEDIA_BY_SUFFIX.get(PurePosixPath(name).suffix.lower())
    if media is None:
        raise WorkspaceError("unsupported_file_type", 422)
    return media


def _decode_text(data: bytes, media_type: str) -> str:
    if media_type not in _TEXT_TYPES or len(data) > MAX_FILE_BYTES:
        return ""
    return data.decode("utf-8", errors="replace")


class KnowledgeService:
    """Knowledge base: folders, documents and task artifacts backed by StorageRegistry."""

    def __init__(
        self,
        path: str | Path,
        *,
        registry: StorageRegistry,
        artifacts: ArtifactStore | None = None,
        workspace: WorkspaceStore | None = None,
        default_backend: Callable[[], str] | None = None,
    ) -> None:
        self.path = Path(path).resolve()
        self.registry = registry
        self.artifacts = artifacts
        self.workspace = workspace
        self.default_backend = default_backend

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_folders (
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                parent_id TEXT, name TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS knowledge_documents (
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                folder_id TEXT, name TEXT NOT NULL, media_type TEXT NOT NULL,
                size INTEGER NOT NULL DEFAULT 0, uri TEXT, etag TEXT,
                source TEXT NOT NULL, url TEXT, text TEXT NOT NULL DEFAULT '',
                favorite INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, opened_at TEXT NOT NULL,
                artifact_id TEXT, legacy_uri TEXT)""")
            self._upgrade_documents(db)
            db.execute(
                "CREATE INDEX IF NOT EXISTS knowledge_doc_owner "
                "ON knowledge_documents (tenant, subject, folder_id)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS knowledge_folder_owner "
                "ON knowledge_folders (tenant, subject, parent_id)"
            )
        except Exception:
            db.close()
            raise
        return db

    @staticmethod
    def _upgrade_documents(db: sqlite3.Connection) -> None:
        columns = ("artifact_id", "legacy_uri")
        present = {row["name"] for row in db.execute("PRAGMA table_info(knowledge_documents)")}
        if not set(columns).issubset(present):
            with db:
                db.execute("BEGIN IMMEDIATE")
                present = {
                    row["name"] for row in db.execute("PRAGMA table_info(knowledge_documents)")
                }
                for column in columns:
                    if column not in present:
                        db.execute(f"ALTER TABLE knowledge_documents ADD COLUMN {column} TEXT")
        db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS knowledge_artifact_owner "
            "ON knowledge_documents (tenant, subject, artifact_id) WHERE artifact_id IS NOT NULL"
        )

    def _scheme(self) -> str:
        return self.default_backend() if self.default_backend else self.registry.default

    async def _put(
        self,
        principal: TenantPrincipal,
        name: str,
        data: bytes,
        media: str,
        *,
        scheme: str | None = None,
    ) -> FileRef:
        key = make_key(principal.tenant_id, principal.subject, "knowledge", _key_name(name))
        return await self.registry.backend(scheme or self._scheme()).put(
            key, data, media_type=media
        )

    @staticmethod
    def _owns_content(row: sqlite3.Row) -> bool:
        return row["source"] != "artifact" or bool(row["artifact_id"] or row["legacy_uri"])

    async def _remove_content(self, uri: str) -> None:
        with suppress(WorkspaceError):
            await self.registry.delete(uri)

    # ---- folders -----------------------------------------------------------

    def list_folders(self, principal: TenantPrincipal) -> list[KnowledgeFolderView]:
        with closing(self._open()) as db:
            rows = db.execute(
                "SELECT f.*, (SELECT COUNT(*) FROM knowledge_documents d "
                "WHERE d.folder_id=f.id AND d.tenant=f.tenant AND d.subject=f.subject) "
                "AS document_count FROM knowledge_folders f "
                "WHERE f.tenant=? AND f.subject=? ORDER BY f.name COLLATE NOCASE",
                (principal.tenant_id, principal.subject),
            ).fetchall()
        return [
            KnowledgeFolderView(
                id=row["id"],
                parent_id=row["parent_id"],
                name=row["name"],
                document_count=row["document_count"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    @staticmethod
    def _folder_row(db: sqlite3.Connection, principal: TenantPrincipal, id: str) -> sqlite3.Row:
        row: sqlite3.Row | None = db.execute(
            "SELECT * FROM knowledge_folders WHERE id=? AND tenant=? AND subject=?",
            (id, principal.tenant_id, principal.subject),
        ).fetchone()
        if row is None:
            raise WorkspaceError("folder_not_found", 404)
        return row

    def _check_parent(
        self,
        db: sqlite3.Connection,
        principal: TenantPrincipal,
        parent_id: str | None,
        *,
        child_id: str | None = None,
    ) -> None:
        current = parent_id
        seen: set[str] = set()
        while current:
            if child_id is not None and current == child_id:
                raise WorkspaceError("invalid_parent", 422)
            if current in seen:
                raise WorkspaceError("invalid_parent", 422)
            seen.add(current)
            row = db.execute(
                "SELECT parent_id FROM knowledge_folders WHERE id=? AND tenant=? AND subject=?",
                (current, principal.tenant_id, principal.subject),
            ).fetchone()
            if row is None:
                raise WorkspaceError("folder_not_found", 404)
            current = row["parent_id"]

    def create_folder(
        self, principal: TenantPrincipal, name: str, parent_id: str | None = None
    ) -> KnowledgeFolderView:
        clean = _clean_name(name, label="folder", limit=100)
        now = _stamp()
        with closing(self._open()) as db, db:
            self._check_parent(db, principal, parent_id)
            duplicate = db.execute(
                "SELECT 1 FROM knowledge_folders WHERE tenant=? AND subject=? "
                "AND name=? AND parent_id IS ?",
                (principal.tenant_id, principal.subject, clean, parent_id),
            ).fetchone()
            if duplicate is not None:
                raise WorkspaceError("folder_exists", 409)
            key = uuid4().hex
            db.execute(
                "INSERT INTO knowledge_folders VALUES (?, ?, ?, ?, ?, ?, ?)",
                (key, principal.tenant_id, principal.subject, parent_id, clean, now, now),
            )
        return KnowledgeFolderView(
            id=key, parent_id=parent_id, name=clean, document_count=0, created_at=now
        )

    def update_folder(
        self, principal: TenantPrincipal, folder_id: str, changes: Mapping[str, Any]
    ) -> KnowledgeFolderView:
        with closing(self._open()) as db, db:
            row = self._folder_row(db, principal, folder_id)
            name = row["name"]
            parent_id = row["parent_id"]
            if "name" in changes and changes["name"] is not None:
                name = _clean_name(str(changes["name"]), label="folder", limit=100)
            if "parent_id" in changes:
                parent_id = changes["parent_id"]
                self._check_parent(db, principal, parent_id, child_id=folder_id)
            duplicate = db.execute(
                "SELECT 1 FROM knowledge_folders WHERE tenant=? AND subject=? AND name=? "
                "AND parent_id IS ? AND id<>?",
                (principal.tenant_id, principal.subject, name, parent_id, folder_id),
            ).fetchone()
            if duplicate is not None:
                raise WorkspaceError("folder_exists", 409)
            db.execute(
                "UPDATE knowledge_folders SET name=?, parent_id=?, updated_at=? WHERE id=?",
                (name, parent_id, _stamp(), folder_id),
            )
            count = db.execute(
                "SELECT COUNT(*) FROM knowledge_documents WHERE folder_id=? AND tenant=? "
                "AND subject=?",
                (folder_id, principal.tenant_id, principal.subject),
            ).fetchone()[0]
        return KnowledgeFolderView(
            id=folder_id,
            parent_id=parent_id,
            name=name,
            document_count=count,
            created_at=row["created_at"],
        )

    def delete_folder(self, principal: TenantPrincipal, folder_id: str) -> None:
        with closing(self._open()) as db, db:
            self._folder_row(db, principal, folder_id)
            children = db.execute(
                "SELECT 1 FROM knowledge_folders WHERE parent_id=? LIMIT 1", (folder_id,)
            ).fetchone()
            docs = db.execute(
                "SELECT 1 FROM knowledge_documents WHERE folder_id=? LIMIT 1", (folder_id,)
            ).fetchone()
            if children is not None or docs is not None:
                raise WorkspaceError("folder_not_empty", 409)
            db.execute("DELETE FROM knowledge_folders WHERE id=?", (folder_id,))

    # ---- documents ---------------------------------------------------------

    @staticmethod
    def _view(row: sqlite3.Row) -> KnowledgeDocumentView:
        return KnowledgeDocumentView(
            id=row["id"],
            folder_id=row["folder_id"],
            name=row["name"],
            media_type=row["media_type"],
            size=row["size"],
            uri=row["uri"],
            etag=row["etag"],
            source=row["source"],
            url=row["url"],
            favorite=bool(row["favorite"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            opened_at=row["opened_at"],
        )

    @staticmethod
    def _doc_row(db: sqlite3.Connection, principal: TenantPrincipal, id: str) -> sqlite3.Row:
        row: sqlite3.Row | None = db.execute(
            "SELECT * FROM knowledge_documents WHERE id=? AND tenant=? AND subject=?",
            (id, principal.tenant_id, principal.subject),
        ).fetchone()
        if row is None:
            raise WorkspaceError("document_not_found", 404)
        return row

    def _insert(self, values: Mapping[str, Any], *, db: sqlite3.Connection | None = None) -> None:
        if db is None:
            with closing(self._open()) as connection, connection:
                self._insert(values, db=connection)
        else:
            db.execute(
                "INSERT INTO knowledge_documents (id, tenant, subject, folder_id, name, "
                "media_type, size, uri, etag, source, url, text, favorite, created_at, updated_at, "
                "opened_at, artifact_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    values["id"],
                    values["tenant"],
                    values["subject"],
                    values["folder_id"],
                    values["name"],
                    values["media_type"],
                    values["size"],
                    values["uri"],
                    values["etag"],
                    values["source"],
                    values["url"],
                    values["text"],
                    int(bool(values["favorite"])),
                    values["created_at"],
                    values["updated_at"],
                    values["opened_at"],
                    values.get("artifact_id"),
                ),
            )

    def _ensure_folder(self, principal: TenantPrincipal, folder_id: str | None) -> None:
        if folder_id is None:
            return
        with closing(self._open()) as db:
            self._folder_row(db, principal, folder_id)

    async def create_document(
        self,
        principal: TenantPrincipal,
        name: str,
        content: str = "",
        folder_id: str | None = None,
    ) -> KnowledgeDocumentDetail:
        clean = _clean_name(name, label="document")
        media = _media_for(clean)
        if media not in _TEXT_TYPES:
            raise WorkspaceError("unsupported_file_type", 422)
        if len(content) > _MAX_EDIT_CHARS:
            raise WorkspaceError("artifact_limit", 413)
        data = check_data(content.encode("utf-8"))
        self._ensure_folder(principal, folder_id)
        ref = await self._put(principal, clean, data, media)
        now = _stamp()
        values = {
            "id": uuid4().hex,
            "tenant": principal.tenant_id,
            "subject": principal.subject,
            "folder_id": folder_id,
            "name": clean,
            "media_type": media,
            "size": ref.size,
            "uri": ref.uri,
            "etag": ref.etag,
            "source": "created",
            "url": None,
            "text": content,
            "favorite": False,
            "created_at": now,
            "updated_at": now,
            "opened_at": now,
        }
        self._insert(values)
        return KnowledgeDocumentDetail(**self._view_from(values).model_dump(), text=content)

    def _view_from(self, values: Mapping[str, Any]) -> KnowledgeDocumentView:
        return KnowledgeDocumentView(
            id=values["id"],
            folder_id=values["folder_id"],
            name=values["name"],
            media_type=values["media_type"],
            size=values["size"],
            uri=values["uri"],
            etag=values.get("etag"),
            source=values["source"],
            url=values["url"],
            favorite=bool(values["favorite"]),
            created_at=values["created_at"],
            updated_at=values["updated_at"],
            opened_at=values["opened_at"],
        )

    async def upload_document(
        self,
        principal: TenantPrincipal,
        name: str,
        content_base64: str,
        folder_id: str | None = None,
    ) -> KnowledgeDocumentDetail:
        clean = _clean_name(name, label="document")
        media = _media_for(clean)
        try:
            data = base64.b64decode(content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise WorkspaceError("invalid_upload", 422) from None
        data = check_data(data)
        self._ensure_folder(principal, folder_id)
        ref = await self._put(principal, clean, data, media)
        text = _decode_text(data, media)
        now = _stamp()
        values = {
            "id": uuid4().hex,
            "tenant": principal.tenant_id,
            "subject": principal.subject,
            "folder_id": folder_id,
            "name": clean,
            "media_type": media,
            "size": ref.size,
            "uri": ref.uri,
            "etag": ref.etag,
            "source": "upload",
            "url": None,
            "text": text,
            "favorite": False,
            "created_at": now,
            "updated_at": now,
            "opened_at": now,
        }
        self._insert(values)
        return KnowledgeDocumentDetail(**self._view_from(values).model_dump(), text=text)

    def add_link(
        self,
        principal: TenantPrincipal,
        url: str,
        name: str | None = None,
        folder_id: str | None = None,
    ) -> KnowledgeDocumentDetail:
        value = url.strip()
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise WorkspaceError("invalid_link", 422)
        if name is not None and name.strip():
            clean = _clean_name(name, label="document")
        else:
            clean = _clean_name(
                f"{parsed.netloc}{parsed.path}".rstrip("/") or parsed.netloc, label="document"
            )
        self._ensure_folder(principal, folder_id)
        now = _stamp()
        values = {
            "id": uuid4().hex,
            "tenant": principal.tenant_id,
            "subject": principal.subject,
            "folder_id": folder_id,
            "name": clean,
            "media_type": _LINK_TYPE,
            "size": len(value),
            "uri": None,
            "etag": None,
            "source": "link",
            "url": value,
            "text": value,
            "favorite": False,
            "created_at": now,
            "updated_at": now,
            "opened_at": now,
        }
        self._insert(values)
        return KnowledgeDocumentDetail(**self._view_from(values).model_dump(), text=value)

    def list_documents(
        self,
        principal: TenantPrincipal,
        *,
        folder_id: str | None = None,
        query: str | None = None,
        filter: str = "all",
        media_type: str | None = None,
    ) -> list[KnowledgeDocumentView]:
        sql = "SELECT * FROM knowledge_documents WHERE tenant=? AND subject=?"
        args: list[Any] = [principal.tenant_id, principal.subject]
        if folder_id == _UNFILED:
            sql += " AND folder_id IS NULL"
        elif folder_id:
            sql += " AND folder_id=?"
            args.append(folder_id)
        if media_type:
            sql += " AND media_type=?"
            args.append(media_type)
        if filter == "favorite":
            sql += " AND favorite=1"
        needle = (query or "").strip().casefold()
        if needle:
            sql += (
                " AND (instr(lower(name), ?) > 0 OR instr(lower(text), ?) > 0 "
                "OR instr(lower(coalesce(url, '')), ?) > 0)"
            )
            args.extend([needle, needle, needle])
        sql += (
            " ORDER BY opened_at DESC, updated_at DESC, rowid DESC"
            if filter == "recent"
            else " ORDER BY updated_at DESC, rowid DESC"
        )
        sql += " LIMIT 200"
        with closing(self._open()) as db:
            rows = db.execute(sql, args).fetchall()
        return [self._view(row) for row in rows]

    def get_document(self, principal: TenantPrincipal, document_id: str) -> KnowledgeDocumentDetail:
        now = _stamp()
        with closing(self._open()) as db, db:
            self._doc_row(db, principal, document_id)
            db.execute("UPDATE knowledge_documents SET opened_at=? WHERE id=?", (now, document_id))
            row = self._doc_row(db, principal, document_id)
        return KnowledgeDocumentDetail(**self._view(row).model_dump(), text=row["text"])

    async def content(self, principal: TenantPrincipal, document_id: str) -> tuple[bytes, str, str]:
        with closing(self._open()) as db:
            row = self._doc_row(db, principal, document_id)
        if row["source"] == "link":
            return str(row["url"] or "").encode("utf-8"), "text/plain", row["name"]
        if row["uri"]:
            data = await self.registry.get(str(row["uri"]))
            return data, row["media_type"], row["name"]
        return str(row["text"]).encode("utf-8"), row["media_type"], row["name"]

    async def write_text(
        self, principal: TenantPrincipal, document_id: str, content: str
    ) -> KnowledgeDocumentDetail:
        if len(content) > _MAX_EDIT_CHARS:
            raise WorkspaceError("artifact_limit", 413)
        with closing(self._open()) as db:
            row = self._doc_row(db, principal, document_id)
        if row["source"] == "link" or row["media_type"] not in _TEXT_TYPES:
            raise WorkspaceError("not_editable", 409)
        data = check_data(content.encode("utf-8"))
        legacy = not self._owns_content(row)
        scheme = row["uri"].partition("://")[0] if row["uri"] and not legacy else None
        ref = await self._put(principal, row["name"], data, row["media_type"], scheme=scheme)
        now = _stamp()
        try:
            with closing(self._open()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                current = self._doc_row(db, principal, document_id)
                if current["uri"] != row["uri"]:
                    raise WorkspaceError("document_changed", 409)
                db.execute(
                    "UPDATE knowledge_documents SET size=?, uri=?, etag=?, text=?, updated_at=?, "
                    "opened_at=?, legacy_uri=? WHERE id=?",
                    (
                        ref.size,
                        ref.uri,
                        ref.etag,
                        content,
                        now,
                        now,
                        row["uri"] if legacy else row["legacy_uri"],
                        document_id,
                    ),
                )
                updated = self._doc_row(db, principal, document_id)
        except Exception:
            await self._remove_content(ref.uri)
            raise
        if row["uri"] and not legacy:
            await self._remove_content(row["uri"])
        return KnowledgeDocumentDetail(**self._view(updated).model_dump(), text=updated["text"])

    def update_document(
        self, principal: TenantPrincipal, document_id: str, changes: Mapping[str, Any]
    ) -> KnowledgeDocumentView:
        with closing(self._open()) as db, db:
            row = self._doc_row(db, principal, document_id)
            name = row["name"]
            folder_id = row["folder_id"]
            favorite = bool(row["favorite"])
            updated_at = row["updated_at"]
            dirty = False
            if "name" in changes and changes["name"] is not None:
                name = _clean_name(str(changes["name"]), label="document")
                media = _media_for(name)
                if media != row["media_type"]:
                    raise WorkspaceError("unsupported_file_type", 422)
                dirty = True
            if "folder_id" in changes:
                folder_id = changes["folder_id"]
                if folder_id is not None:
                    self._folder_row(db, principal, folder_id)
                dirty = True
            if "favorite" in changes and changes["favorite"] is not None:
                favorite = bool(changes["favorite"])
                dirty = True
            if dirty:
                updated_at = _stamp()
                db.execute(
                    "UPDATE knowledge_documents SET name=?, folder_id=?, favorite=?, updated_at=? "
                    "WHERE id=?",
                    (name, folder_id, int(favorite), updated_at, document_id),
                )
            row = self._doc_row(db, principal, document_id)
        return self._view(row)

    async def delete_document(self, principal: TenantPrincipal, document_id: str) -> None:
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = self._doc_row(db, principal, document_id)
            db.execute(
                "DELETE FROM knowledge_documents WHERE id=? AND tenant=? AND subject=?",
                (document_id, principal.tenant_id, principal.subject),
            )
        if row["uri"] and self._owns_content(row):
            await self._remove_content(row["uri"])

    # ---- task artifacts ----------------------------------------------------

    def task_groups(self, principal: TenantPrincipal) -> list[KnowledgeTaskGroup]:
        if self.artifacts is None:
            return []
        files = self.artifacts.list_files(principal)
        grouped: dict[str, list[FileView]] = {}
        for item in files:
            grouped.setdefault(item.run_id, []).append(item)
        groups: list[KnowledgeTaskGroup] = []
        for run_id, items in grouped.items():
            session_id: str | None = None
            title = "未关联任务"
            if self.workspace is not None:
                try:
                    bound = self.workspace.run_session(principal, run_id)
                    if bound is not None:
                        session_id = bound[0]
                        title = self.workspace.session(principal, session_id).title
                except WorkspaceError:
                    session_id = None
            groups.append(
                KnowledgeTaskGroup(
                    key=session_id or run_id,
                    run_id=run_id,
                    session_id=session_id,
                    title=title,
                    artifacts=items,
                )
            )
        return groups

    async def save_artifact(
        self, principal: TenantPrincipal, file_id: str, folder_id: str | None = None
    ) -> KnowledgeDocumentView:
        if self.artifacts is None:
            raise WorkspaceError("artifact_not_found", 404)
        file = await self.artifacts.get_file(principal, file_id)
        if file.uri is None:
            raise WorkspaceError("artifact_not_found", 404)
        with closing(self._open()) as db:
            existing = self._saved_artifact(db, principal, file_id, file.uri)
        if existing is not None and self._owns_content(existing):
            return self._view(existing)
        if existing is None:
            self._ensure_folder(principal, folder_id)
        name = _clean_name(PurePosixPath(file.name).name, label="document")
        file, data = await self.artifacts.read_file(principal, file_id)
        assert file.uri is not None
        ref = await self._put(principal, name, data, file.media_type)
        try:
            saved = self._commit_artifact_copy(
                principal, file_id, file.uri, folder_id, name, ref, data
            )
        except Exception:
            await self._remove_content(ref.uri)
            raise
        if saved["uri"] != ref.uri:
            await self._remove_content(ref.uri)
        return self._view(saved)

    @staticmethod
    def _saved_artifact(
        db: sqlite3.Connection, principal: TenantPrincipal, file_id: str, uri: str
    ) -> sqlite3.Row | None:
        row: sqlite3.Row | None = db.execute(
            "SELECT * FROM knowledge_documents WHERE tenant=? AND subject=? AND source='artifact' "
            "AND (artifact_id=? OR (artifact_id IS NULL AND COALESCE(legacy_uri, uri)=?)) "
            "ORDER BY artifact_id IS NULL, rowid LIMIT 1",
            (principal.tenant_id, principal.subject, file_id, uri),
        ).fetchone()
        return row

    def _commit_artifact_copy(
        self,
        principal: TenantPrincipal,
        file_id: str,
        source_uri: str,
        folder_id: str | None,
        name: str,
        ref: FileRef,
        data: bytes,
    ) -> sqlite3.Row:
        with closing(self._open()) as db, db:
            # Recheck after the asynchronous storage write; only one copy can win.
            db.execute("BEGIN IMMEDIATE")
            existing = self._saved_artifact(db, principal, file_id, source_uri)
            if existing is not None:
                if self._owns_content(existing):
                    return existing
                db.execute(
                    "UPDATE knowledge_documents SET artifact_id=?, uri=?, etag=?, size=?, text=? "
                    "WHERE id=?",
                    (
                        file_id,
                        ref.uri,
                        ref.etag,
                        ref.size,
                        _decode_text(data, existing["media_type"]),
                        existing["id"],
                    ),
                )
                return self._doc_row(db, principal, existing["id"])
            if folder_id is not None:
                self._folder_row(db, principal, folder_id)
            return self._insert_artifact(db, principal, file_id, folder_id, name, ref, data)

    def _insert_artifact(
        self,
        db: sqlite3.Connection,
        principal: TenantPrincipal,
        file_id: str,
        folder_id: str | None,
        name: str,
        ref: FileRef,
        data: bytes,
    ) -> sqlite3.Row:
        now = _stamp()
        values: dict[str, Any] = {
            "id": uuid4().hex,
            "tenant": principal.tenant_id,
            "subject": principal.subject,
            "folder_id": folder_id,
            "name": name,
            "media_type": ref.media_type,
            "size": ref.size,
            "uri": ref.uri,
            "etag": ref.etag,
            "source": "artifact",
            "artifact_id": file_id,
            "url": None,
            "text": _decode_text(data, ref.media_type),
            "favorite": False,
            "created_at": now,
            "updated_at": now,
            "opened_at": now,
        }
        self._insert(values, db=db)
        return self._doc_row(db, principal, values["id"])
