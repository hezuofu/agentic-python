import shutil
import subprocess
from pathlib import Path

import pytest

from agentic import Agent, AgentRuntime, ModelResponse

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")

git_required = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


class _Model:
    async def generate(self, messages, tools, *, system):
        return ModelResponse(text="ok")

    async def stream(self, messages, tools, *, system):
        yield ModelResponse(text="ok")


def _client(app, token="owner"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local",
        headers={"Authorization": f"Bearer {token}"},
    )


@pytest.fixture
def files_app(tmp_path):
    from agentic.tenancy import TenantPrincipal
    from api.main import create_app
    from api.services.workspace_files import WorkspaceFiles

    root = tmp_path / "root"
    root.mkdir()
    principals = {
        "owner": TenantPrincipal("tenant", "owner", {"chat": ()}, True),
        "peer": TenantPrincipal("tenant", "peer", {"chat": ()}, True),
        "other-tenant": TenantPrincipal("other", "owner", {"chat": ()}, True),
    }

    def build(path=None, operator=("tenant", "owner")):
        return create_app(
            lambda: AgentRuntime(Agent("chat", model=_Model())),
            authenticate=principals.get,
            workspace_operator=operator,
            workspace_files=WorkspaceFiles(path or root),
        )

    return build, root


async def test_workspace_files_require_the_configured_operator(files_app):
    build, _ = files_app
    with pytest.raises(ValueError, match="explicit workspace operator"):
        build(operator=None)
    app = build()
    for token in ("peer", "other-tenant"):
        async with _client(app, token) as client:
            for path in ("tree", "file?path=notes.md", "git/status", "git/diff"):
                response = await client.get(f"/v1/workspace/{path}")
                assert response.status_code == 403


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


async def test_tree_lists_entries_sorted_and_hides_git(files_app):
    make_app, root = files_app
    (root / "zeta.txt").write_text("z", encoding="utf-8")
    (root / "alpha").mkdir()
    (root / "alpha" / "inner.md").write_text("inner", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")

    async with _client(make_app()) as http:
        root_page = await http.get("/v1/workspace/tree")
        assert root_page.status_code == 200
        body = root_page.json()
        assert body["path"] == "."
        names = [entry["name"] for entry in body["entries"]]
        assert names == ["alpha", "zeta.txt"]
        assert body["entries"][0]["kind"] == "dir"
        assert body["entries"][0]["size"] is None
        assert body["entries"][1]["size"] == 1
        assert body["truncated"] is False

        nested = await http.get("/v1/workspace/tree", params={"path": "alpha"})
        assert nested.status_code == 200
        assert [entry["path"] for entry in nested.json()["entries"]] == ["alpha/inner.md"]

        assert (await http.get("/v1/workspace/tree", params={"path": "missing"})).status_code == 404
        for alias in ("./alpha", "alpha/", "alpha//"):
            aliased = await http.get("/v1/workspace/tree", params={"path": alias})
            assert aliased.status_code == 200
            assert aliased.json()["path"] == "alpha"
        # Any dot-dot segment is refused outright, even when it normalises back inside.
        assert (
            await http.get("/v1/workspace/tree", params={"path": "alpha/../alpha"})
        ).status_code == 400


async def test_tree_and_read_reject_paths_outside_root(files_app, tmp_path):
    make_app, root = files_app
    (tmp_path / "secret.txt").write_text("do not read", encoding="utf-8")

    from api.services.workspace_files import FilesError, WorkspaceFiles

    guard = WorkspaceFiles(root)
    for raw in ("../secret.txt", "alpha/../../secret.txt", "..\\secret.txt"):
        with pytest.raises(FilesError) as rejected:
            guard.read(raw)
        assert rejected.value.status == 400

    async with _client(make_app()) as http:
        for bad in ("../secret.txt", "alpha/../../secret.txt", "..%2Fsecret.txt"):
            # URL normalisation may rewrite dot segments; either way it must not escape.
            tree = await http.get("/v1/workspace/tree", params={"path": bad})
            assert tree.status_code in {400, 404}
            file = await http.get("/v1/workspace/file", params={"path": bad})
            assert file.status_code in {400, 404}
            assert "do not read" not in file.text
        absolute = await http.get("/v1/workspace/file", params={"path": "/secret.txt"})
        assert absolute.status_code == 404

        no_token = await httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app()), base_url="http://local"
        ).get("/v1/workspace/tree")
        assert no_token.status_code == 401


async def test_read_reports_text_binary_and_truncation(files_app):
    make_app, root = files_app
    (root / "notes.md").write_text("hello 世界", encoding="utf-8")
    (root / "blob.bin").write_bytes(b"\x00\x01\x02")
    (root / "big.txt").write_text("x" * 250_000, encoding="utf-8")
    (root / "dir").mkdir()

    async with _client(make_app()) as http:
        text = await http.get("/v1/workspace/file", params={"path": "notes.md"})
        assert text.status_code == 200
        assert text.json() == {
            "path": "notes.md",
            "size": len("hello 世界".encode()),
            "media": "text",
            "text": "hello 世界",
            "truncated": False,
        }

        binary = await http.get("/v1/workspace/file", params={"path": "blob.bin"})
        assert binary.json()["media"] == "binary"
        assert binary.json()["text"] is None

        clipped = await http.get("/v1/workspace/file", params={"path": "big.txt"})
        assert clipped.json()["truncated"] is True
        assert len(clipped.json()["text"]) == 200_000

        assert (await http.get("/v1/workspace/file", params={"path": "dir"})).status_code == 400
        assert (await http.get("/v1/workspace/file", params={"path": "nope"})).status_code == 404


async def test_git_status_and_diff_for_a_real_repo(files_app):
    make_app, root = files_app
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    _git(root, "init")
    (root / "app.py").write_text("print('one')\n", encoding="utf-8")
    _git(root, "add", "app.py")
    _git(root, "commit", "-m", "init")
    (root / "app.py").write_text("print('two')\n", encoding="utf-8")
    (root / "fresh.txt").write_text("brand new\n", encoding="utf-8")

    async with _client(make_app()) as http:
        status = (await http.get("/v1/workspace/git/status")).json()
        assert status["is_repo"] is True
        assert status["branch"]
        changes = {item["path"]: item for item in status["changes"]}
        assert changes["app.py"]["status"] == "modified"
        assert changes["fresh.txt"]["status"] == "untracked"
        assert changes["app.py"]["staged"] is False

        diff = (await http.get("/v1/workspace/git/diff", params={"path": "app.py"})).json()
        assert diff["is_repo"] is True
        assert "-print('one')" in diff["diff"]
        assert "+print('two')" in diff["diff"]
        assert diff["truncated"] is False

        untracked = (
            await http.get(
                "/v1/workspace/git/diff",
                params={"path": "fresh.txt", "scope": "unstaged"},
            )
        ).json()
        assert "+brand new" in untracked["diff"]
        assert not untracked["truncated"]

        all_changes = (await http.get("/v1/workspace/git/diff")).json()
        assert "+print('two')" in all_changes["diff"]

        _git(root, "add", "app.py")
        for name, scope in (("app.py", "unstaged"), ("fresh.txt", "staged")):
            result = await http.get("/v1/workspace/git/diff", params={"path": name, "scope": scope})
            assert result.json()["diff"] == ""

        (root / "fresh.txt").write_text("line\n" * 401, encoding="utf-8")
        preview = await http.get("/v1/workspace/git/diff", params={"path": "fresh.txt"})
        assert preview.json()["truncated"] is True
        assert preview.json()["diff"].count("+line\n") == 400


async def test_non_repo_and_nested_repo_report_no_git(files_app):
    make_app, root = files_app
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    if (root.parent / ".git").exists():
        pytest.skip("parent directory is already a repository")
    nested = root / "nested"
    nested.mkdir()
    _git(root, "init")

    async with _client(make_app(nested)) as http:
        status = (await http.get("/v1/workspace/git/status")).json()
        assert status == {"is_repo": False, "branch": None, "changes": []}
        diff = (await http.get("/v1/workspace/git/diff")).json()
        assert diff["is_repo"] is False
        assert diff["diff"] == ""
