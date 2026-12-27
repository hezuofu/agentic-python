import pytest

from api.services.storage import (
    FileRef,
    LocalStorageBackend,
    ServerStorageBackend,
    StorageRegistry,
    make_key,
    valid_key,
    valid_name,
)
from api.services.workspace import WorkspaceError


def test_make_key_is_uniform_and_rejects_unsafe_names():
    key = make_key("local", "operator", "artifacts", "docs/report.md")
    assert valid_key(key)
    assert key.endswith("/docs/report.md")
    assert "/artifacts/" in key
    assert not valid_name("../secret.txt")
    assert not valid_name("/etc/passwd")
    assert not valid_key("../outside")


@pytest.mark.asyncio
async def test_local_backend_roundtrip_and_escape_protection(tmp_path):
    backend = LocalStorageBackend(tmp_path / "files")
    key = make_key("local", "operator", "uploads", "notes.json")
    ref = await backend.put(key, b'{"ok": true}', media_type="application/json")
    assert isinstance(ref, FileRef)
    assert ref.scheme == "local"
    assert ref.name == "notes.json"
    assert ref.media_type == "application/json"
    assert ref.size == len(b'{"ok": true}')
    assert await backend.exists(key)
    assert await backend.get(key) == b'{"ok": true}'
    assert (await backend.head(key)).etag == ref.etag
    assert await backend.presign(key) is None

    with pytest.raises(WorkspaceError) as exc:
        await backend.put("../../secret.txt", b"nope", media_type="text/plain")
    assert exc.value.code == "invalid_file_key"

    await backend.delete(key)
    assert not await backend.exists(key)


@pytest.mark.asyncio
async def test_server_backend_roundtrip_and_size_limit(tmp_path):
    backend = ServerStorageBackend(tmp_path / "files.db")
    key = make_key("local", "operator", "artifacts", "report.md")
    ref = await backend.put(key, b"report body", media_type="text/plain")
    assert ref.uri == f"server://{key}"
    assert await backend.get(key) == b"report body"
    assert (await backend.head(key)).size == 11
    assert await backend.exists(key)

    with pytest.raises(WorkspaceError) as exc:
        await backend.put(
            make_key("local", "operator", "artifacts", "big.txt"),
            b"x" * 2_000_001,
            media_type="text/plain",
        )
    assert exc.value.code == "artifact_limit"

    await backend.delete(key)
    assert not await backend.exists(key)


@pytest.mark.asyncio
async def test_registry_routes_mixed_backends_by_scheme(tmp_path):
    server = ServerStorageBackend(tmp_path / "files.db")
    local = LocalStorageBackend(tmp_path / "local")
    registry = StorageRegistry({"server": server, "local": local}, default="local")

    key = make_key("local", "operator", "artifacts", "output.txt")
    local_ref = await registry.put(key, b"local bytes", media_type="text/plain")
    assert local_ref.scheme == "local"

    server_key = make_key("local", "operator", "artifacts", "server.txt")
    server_ref = await server.put(server_key, b"server bytes", media_type="text/plain")

    assert await registry.get(local_ref.uri) == b"local bytes"
    assert await registry.get(server_ref.uri) == b"server bytes"
    head, data = await registry.resolve(server_ref.uri)
    assert head.name == "server.txt"
    assert data == b"server bytes"

    await registry.delete(local_ref.uri)
    assert not await local.exists(key)
