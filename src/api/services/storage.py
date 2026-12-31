from __future__ import annotations

import asyncio
import hashlib
import re
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from uuid import uuid4

from api.services.workspace import WorkspaceError

MAX_FILE_BYTES = 2_000_000
_SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,127}")
_HEX = frozenset("0123456789abcdef")
_CLEAN = re.compile(r"[^A-Za-z0-9_-]")
_MEDIA_TYPES: dict[str, str] = {
    ".json": "application/json",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_PREVIEW_TYPES = frozenset({"text/plain", "application/json", "image/png", "image/jpeg"})


@dataclass(frozen=True, slots=True)
class FileRef:
    """Backend-neutral identity of a stored file. Never exposes host paths."""

    uri: str
    name: str
    media_type: str
    size: int
    etag: str | None = None

    @property
    def scheme(self) -> str:
        return self.uri.split("://", 1)[0]


def valid_name(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name or "\x00" in name:
        return False
    parts = PurePosixPath(name).parts
    return 1 <= len(parts) <= 8 and all(_SEGMENT.fullmatch(part) for part in parts)


def valid_key(key: str) -> bool:
    if not key or key.startswith("/") or "\\" in key or "\x00" in key:
        return False
    parts = key.split("/")
    return 2 <= len(parts) <= 12 and all(_SEGMENT.fullmatch(part) for part in parts)


def infer_media_type(path: str, explicit: str | None = None) -> str:
    if explicit is not None:
        if explicit not in _PREVIEW_TYPES:
            raise WorkspaceError("invalid_artifact", 422)
        return explicit
    return _MEDIA_TYPES.get(PurePosixPath(path).suffix.lower(), "text/plain")


def check_data(data: bytes) -> bytes:
    if not isinstance(data, bytes):
        raise WorkspaceError("invalid_artifact", 422)
    if len(data) > MAX_FILE_BYTES:
        raise WorkspaceError("artifact_limit", 413)
    return data


def etag(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def name_from_key(key: str) -> str:
    parts = key.split("/")
    for index, part in enumerate(parts):
        if len(part) == 32 and all(char in _HEX for char in part):
            return "/".join(parts[index + 1 :])
    return parts[-1]


def _safe_owner(value: str) -> str:
    cleaned = _CLEAN.sub("_", value)[:32].strip("_") or "owner"
    return f"{cleaned}-{hashlib.sha256(value.encode('utf-8')).hexdigest()[:8]}"


def make_key(
    tenant: str,
    subject: str,
    category: str,
    name: str,
    *,
    now: datetime | None = None,
    token: str | None = None,
) -> str:
    """Build a backend-independent object key shared by local, server and cloud."""
    if category not in {"artifacts", "uploads", "exports", "temp", "knowledge"} or not valid_name(
        name
    ):
        raise WorkspaceError("invalid_artifact", 422)
    stamp = now or datetime.now(timezone.utc)
    return (
        f"{_safe_owner(tenant)}/{_safe_owner(subject)}/{category}"
        f"/{stamp:%Y}/{stamp:%m}/{token or uuid4().hex}/{name}"
    )


class StorageBackend(ABC):
    """Uniform byte storage contract implemented by local, server and cloud backends."""

    scheme: str

    def uri(self, key: str) -> str:
        return f"{self.scheme}://{key}"

    @abstractmethod
    async def put(self, key: str, data: bytes, *, media_type: str) -> FileRef: ...

    @abstractmethod
    async def get(self, key: str) -> bytes: ...

    async def open(self, key: str) -> AsyncIterator[bytes]:
        yield await self.get(key)

    @abstractmethod
    async def head(self, key: str) -> FileRef: ...

    @abstractmethod
    async def delete(self, key: str) -> None: ...

    @abstractmethod
    async def exists(self, key: str) -> bool: ...

    async def presign(self, key: str, *, expires_in: int = 900) -> str | None:
        return None


class LocalStorageBackend(StorageBackend):
    """Store files on a local directory with strict root-escape protection."""

    scheme = "local"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        if not valid_key(key):
            raise WorkspaceError("invalid_file_key", 422)
        target = (self.root / key).resolve()
        if target != self.root and self.root not in target.parents:
            raise WorkspaceError("invalid_file_key", 422)
        return target

    async def put(self, key: str, data: bytes, *, media_type: str) -> FileRef:
        data = check_data(data)
        target = self._path(key)

        def write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

        await asyncio.to_thread(write)
        return FileRef(self.uri(key), name_from_key(key), media_type, len(data), etag(data))

    async def get(self, key: str) -> bytes:
        target = self._path(key)
        try:
            return await asyncio.to_thread(target.read_bytes)
        except FileNotFoundError:
            raise WorkspaceError("file_not_found", 404) from None

    async def head(self, key: str) -> FileRef:
        data = await self.get(key)
        return FileRef(
            self.uri(key),
            name_from_key(key),
            infer_media_type(name_from_key(key)),
            len(data),
            etag(data),
        )

    async def delete(self, key: str) -> None:
        target = self._path(key)
        await asyncio.to_thread(lambda: target.unlink(missing_ok=True))

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._path(key).is_file)


class ServerStorageBackend(StorageBackend):
    """Store file bytes in the server SQLite database; keeps single-node setup dependency-free."""

    scheme = "server"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS server_files (
            key TEXT PRIMARY KEY, name TEXT NOT NULL, media_type TEXT NOT NULL,
            content BLOB NOT NULL, etag TEXT NOT NULL)""")
        return db

    @staticmethod
    def _key_from_uri(uri: str) -> str:
        if not uri.startswith("server://"):
            raise WorkspaceError("invalid_file_key", 422)
        return uri[len("server://") :]

    async def put(self, key: str, data: bytes, *, media_type: str) -> FileRef:
        data = check_data(data)
        if not valid_key(key):
            raise WorkspaceError("invalid_file_key", 422)
        digest = etag(data)
        name = name_from_key(key)

        def write() -> None:
            with closing(self._open()) as db, db:
                db.execute(
                    "INSERT OR REPLACE INTO server_files VALUES (?, ?, ?, ?, ?)",
                    (key, name, media_type, data, digest),
                )

        await asyncio.to_thread(write)
        return FileRef(self.uri(key), name, media_type, len(data), digest)

    async def get(self, key: str) -> bytes:
        if not valid_key(key):
            raise WorkspaceError("invalid_file_key", 422)

        def read() -> bytes | None:
            with closing(self._open()) as db:
                row = db.execute("SELECT content FROM server_files WHERE key=?", (key,)).fetchone()
            return None if row is None else bytes(row["content"])

        data = await asyncio.to_thread(read)
        if data is None:
            raise WorkspaceError("file_not_found", 404)
        return data

    async def head(self, key: str) -> FileRef:
        if not valid_key(key):
            raise WorkspaceError("invalid_file_key", 422)

        def read() -> sqlite3.Row | None:
            with closing(self._open()) as db:
                row: sqlite3.Row | None = db.execute(
                    "SELECT name, media_type, length(content) AS size, etag "
                    "FROM server_files WHERE key=?",
                    (key,),
                ).fetchone()
                return row

        row = await asyncio.to_thread(read)
        if row is None:
            raise WorkspaceError("file_not_found", 404)
        return FileRef(self.uri(key), row["name"], row["media_type"], row["size"], row["etag"])

    async def delete(self, key: str) -> None:
        if not valid_key(key):
            raise WorkspaceError("invalid_file_key", 422)

        def remove() -> None:
            with closing(self._open()) as db, db:
                db.execute("DELETE FROM server_files WHERE key=?", (key,))

        await asyncio.to_thread(remove)

    async def exists(self, key: str) -> bool:
        if not valid_key(key):
            return False

        def check() -> bool:
            with closing(self._open()) as db:
                return (
                    db.execute("SELECT 1 FROM server_files WHERE key=?", (key,)).fetchone()
                    is not None
                )

        return await asyncio.to_thread(check)


class StorageRegistry:
    """Resolve a FileRef URI to the backend that owns its bytes."""

    def __init__(self, backends: dict[str, StorageBackend], *, default: str = "server") -> None:
        self.backends = backends
        self.default = default

    def backend(self, scheme: str) -> StorageBackend:
        try:
            return self.backends[scheme]
        except KeyError:
            raise WorkspaceError("unsupported_storage", 422) from None

    def default_backend(self) -> StorageBackend:
        return self.backend(self.default)

    def parse(self, uri: str) -> tuple[StorageBackend, str]:
        if "://" not in uri:
            raise WorkspaceError("invalid_file_key", 422)
        scheme, key = uri.split("://", 1)
        return self.backend(scheme), key

    async def put(
        self,
        key: str,
        data: bytes,
        *,
        media_type: str,
        backend: str | None = None,
    ) -> FileRef:
        return await self.backend(backend or self.default).put(key, data, media_type=media_type)

    async def get(self, uri: str) -> bytes:
        backend, key = self.parse(uri)
        return await backend.get(key)

    async def head(self, uri: str) -> FileRef:
        backend, key = self.parse(uri)
        return await backend.head(key)

    async def delete(self, uri: str) -> None:
        backend, key = self.parse(uri)
        await backend.delete(key)

    async def presign(self, uri: str, *, expires_in: int = 900) -> str | None:
        backend, key = self.parse(uri)
        return await backend.presign(key, expires_in=expires_in)

    async def resolve(self, uri: str) -> tuple[FileRef, bytes]:
        backend, key = self.parse(uri)
        data = await backend.get(key)
        ref = await backend.head(key)
        return ref, data


def default_registry(path: str | Path, local_root: str | Path | None = None) -> StorageRegistry:
    backends: dict[str, StorageBackend] = {"server": ServerStorageBackend(path)}
    if local_root is not None:
        backends["local"] = LocalStorageBackend(local_root)
    return StorageRegistry(backends)


__all__ = [
    "MAX_FILE_BYTES",
    "FileRef",
    "LocalStorageBackend",
    "ServerStorageBackend",
    "StorageBackend",
    "StorageRegistry",
    "check_data",
    "default_registry",
    "etag",
    "infer_media_type",
    "make_key",
    "name_from_key",
    "valid_key",
    "valid_name",
]
