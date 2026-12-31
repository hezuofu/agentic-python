from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Literal, cast

from api.schemas.workspace_files import (
    FileContent,
    FileEntry,
    FileTree,
    GitChange,
    GitDiff,
    GitStatus,
)

_MAX_ENTRIES = 400
_MAX_BYTES = 200_000
_MAX_DIFF_BYTES = 200_000
_GIT_TIMEOUT = 10.0
_DiffScope = Literal["all", "staged", "unstaged"]
_ChangeStatus = Literal["modified", "added", "deleted", "renamed", "untracked"]


def _read_prefix(path: Path) -> tuple[bytes, bool]:
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    return raw[:_MAX_BYTES], len(raw) > _MAX_BYTES


class FilesError(Exception):
    """A rejected workspace filesystem request."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class WorkspaceFiles:
    """Read-only, root-jailed view of one directory plus its git changes."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe(self, relative: str | None) -> tuple[Path, str]:
        cleaned = (relative or ".").strip().replace("\\", "/").lstrip("/")
        parts = [part for part in cleaned.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise FilesError("invalid_path", 400)
        target = self.root.joinpath(*parts).resolve() if parts else self.root
        if target != self.root and self.root not in target.parents:
            raise FilesError("path_outside_root", 400)
        return target, ("." if target == self.root else target.relative_to(self.root).as_posix())

    def tree(self, path: str | None = None) -> FileTree:
        target, label = self._safe(path)
        if not target.exists():
            raise FilesError("path_not_found", 404)
        if not target.is_dir():
            raise FilesError("not_a_directory", 400)
        entries: list[FileEntry] = []
        try:
            children = list(target.iterdir())
        except OSError as error:  # pragma: no cover - depends on host permissions
            raise FilesError("path_unreadable", 403) from error
        children.sort(key=lambda item: (item.is_file(), item.name.casefold()))
        visible = [child for child in children if child.name != ".git"]
        for child in visible:
            relative = child.relative_to(self.root).as_posix()
            try:
                stat = child.stat()
            except OSError:  # pragma: no cover - broken symlink on the host
                continue
            entries.append(
                FileEntry(
                    path=relative,
                    name=child.name,
                    kind="dir" if child.is_dir() else "file",
                    size=None if child.is_dir() else stat.st_size,
                    modified=stat.st_mtime,
                )
            )
            if len(entries) >= _MAX_ENTRIES:
                break
        return FileTree(path=label, entries=entries, truncated=len(visible) > len(entries))

    def read(self, path: str | None) -> FileContent:
        target, label = self._safe(path)
        if not target.exists():
            raise FilesError("path_not_found", 404)
        if not target.is_file():
            raise FilesError("not_a_file", 400)
        size = target.stat().st_size
        try:
            clipped, truncated = _read_prefix(target)
        except OSError as error:  # pragma: no cover - depends on host permissions
            raise FilesError("path_unreadable", 403) from error
        if b"\x00" in clipped:
            return FileContent(
                path=label, size=size, media="binary", text=None, truncated=truncated
            )
        try:
            text = clipped.decode("utf-8")
        except UnicodeDecodeError:
            if truncated:
                text = clipped.decode("utf-8", errors="replace")
            else:
                return FileContent(
                    path=label, size=size, media="binary", text=None, truncated=False
                )
        return FileContent(path=label, size=size, media="text", text=text, truncated=truncated)

    def _git(self, *args: str) -> bytes | None:
        try:
            result = subprocess.run(
                ["git", "--no-pager", *args],
                cwd=str(self.root),
                capture_output=True,
                check=False,
                timeout=_GIT_TIMEOUT,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        return result.stdout

    def _is_repo(self) -> bool:
        raw = self._git("rev-parse", "--show-toplevel")
        if raw is None:
            return False
        toplevel = raw.decode("utf-8", errors="replace").strip()
        if not toplevel:
            return False
        try:
            return Path(toplevel).resolve() == self.root
        except OSError:  # pragma: no cover - defensive
            return False

    def git_status(self) -> GitStatus:
        if not self._is_repo():
            return GitStatus(is_repo=False, branch=None, changes=[])
        branch_raw = self._git("rev-parse", "--abbrev-ref", "HEAD")
        branch = branch_raw.decode("utf-8", errors="replace").strip() if branch_raw else None
        raw = self._git("status", "--porcelain=v1", "-z")
        if raw is None:
            return GitStatus(is_repo=True, branch=branch, changes=[])
        return GitStatus(
            is_repo=True, branch=branch, changes=_parse_status(raw.decode("utf-8", "replace"))
        )

    def git_diff(self, path: str | None, scope: str) -> GitDiff:
        scope_value: _DiffScope = "all"
        if scope in ("staged", "unstaged"):
            scope_value = cast(_DiffScope, scope)
        if not self._is_repo():
            return GitDiff(is_repo=False, path=path, scope=scope_value, diff="", truncated=False)
        label: str | None = None
        if path:
            _, label = self._safe(path)
        args = ["diff", "--no-color", "--no-ext-diff", "--no-textconv"]
        if scope_value == "staged":
            args.append("--cached")
        elif scope_value == "all":
            args.append("HEAD")
        if label:
            args.extend(["--", f":(literal){label}"])
        raw = self._git(*args)
        source_truncated = False
        if raw is None:
            diff = ""
        elif label and not raw and scope_value != "staged" and self._is_untracked(label):
            diff, source_truncated = self._untracked_diff(label)
        else:
            diff = raw.decode("utf-8", errors="replace")
        clipped = diff[:_MAX_DIFF_BYTES]
        return GitDiff(
            is_repo=True,
            path=label,
            scope=scope_value,
            diff=clipped,
            truncated=source_truncated or len(diff) > len(clipped),
        )

    def _is_untracked(self, label: str) -> bool:
        raw = self._git(
            "ls-files", "--others", "--exclude-standard", "-z", "--", f":(literal){label}"
        )
        return raw is not None and label.encode("utf-8") in raw.split(bytes(1))

    def _untracked_diff(self, label: str) -> tuple[str, bool]:
        """Render an untracked file as an all-additions diff so the panel has something to show."""
        target = self.root / label
        if not target.is_file():
            return "", False
        try:
            raw, truncated = _read_prefix(target)
        except OSError:  # pragma: no cover - depends on host permissions
            return "", False
        lines = raw.decode("utf-8", errors="replace").splitlines()
        body = "".join(f"+{line}\n" for line in lines[:_MAX_ENTRIES])
        diff = f"diff --git a/{label} b/{label}\nnew file\n--- /dev/null\n+++ b/{label}\n{body}"
        return diff, truncated or len(lines) > _MAX_ENTRIES


def _parse_status(output: str) -> list[GitChange]:
    parts = output.split("\x00")
    changes: list[GitChange] = []
    index = 0
    while index < len(parts):
        entry = parts[index]
        index += 1
        if len(entry) < 4:
            continue
        code = entry[:2]
        path = entry[3:]
        if code[0] in {"R", "C"}:
            index += 1  # porcelain keeps the original path in the next record
        staged = code[0] not in {" ", "?"}
        status = _status_name(code)
        if path and all(item.path != path for item in changes):
            changes.append(GitChange(path=path, status=status, staged=staged))
    return changes


def _status_name(code: str) -> _ChangeStatus:
    letters = f"{code[0]}{code[1]}"
    if "?" in letters:
        return "untracked"
    if "D" in letters:
        return "deleted"
    if "R" in letters:
        return "renamed"
    if "A" in letters:
        return "added"
    return "modified"
