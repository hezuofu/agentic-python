from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class FileEntry(BaseModel):
    path: str
    name: str
    kind: Literal["file", "dir"]
    size: int | None
    modified: float | None


class FileTree(BaseModel):
    path: str
    entries: list[FileEntry]
    truncated: bool


class FileContent(BaseModel):
    path: str
    size: int
    media: Literal["text", "binary"]
    text: str | None
    truncated: bool


class GitChange(BaseModel):
    path: str
    status: Literal["modified", "added", "deleted", "renamed", "untracked"]
    staged: bool


class GitStatus(BaseModel):
    is_repo: bool
    branch: str | None
    changes: list[GitChange]


class GitDiff(BaseModel):
    is_repo: bool
    path: str | None
    scope: Literal["all", "staged", "unstaged"]
    diff: str
    truncated: bool
