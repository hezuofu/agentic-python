from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

CATEGORIES = frozenset(
    {"general", "appearance", "shortcuts", "profiles", "files", "capabilities", "mcp"}
)
FILE_BACKENDS = ("local", "server")


class ConfigError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


class ConfigStore:
    """Category-scoped key/value settings persisted as JSON rows."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS config (
            category TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
            PRIMARY KEY (category, key))""")
        return db

    @staticmethod
    def _check_category(category: str) -> None:
        if category not in CATEGORIES:
            raise ConfigError("invalid_category", 422)

    @staticmethod
    def _check_key(key: str) -> None:
        if not key or len(key) > 128 or "\x00" in key:
            raise ConfigError("invalid_key", 422)

    def get(self, category: str) -> dict[str, Any]:
        self._check_category(category)
        with closing(self._connect()) as db:
            return {
                row["key"]: json.loads(row["value"])
                for row in db.execute(
                    "SELECT key, value FROM config WHERE category=? ORDER BY key", (category,)
                )
            }

    def put(self, category: str, values: Mapping[str, Any]) -> dict[str, Any]:
        self._check_category(category)
        for key in values:
            self._check_key(key)
        if category == "files" and "default_backend" in values:
            backend = values["default_backend"]
            if not isinstance(backend, str) or backend not in FILE_BACKENDS:
                raise ConfigError("invalid_storage_backend", 422)
        try:
            encoded = [
                (category, key, json.dumps(value, ensure_ascii=False))
                for key, value in values.items()
            ]
        except (TypeError, ValueError):
            raise ConfigError("invalid_value", 422) from None
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO config (category, key, value) VALUES (?, ?, ?) "
                "ON CONFLICT(category, key) DO UPDATE SET value=excluded.value",
                encoded,
            )
        return self.get(category)

    @contextmanager
    def edit_list(self, category: str, key: str) -> Iterator[list[Any]]:
        self._check_category(category)
        self._check_key(key)
        if category == "files" and key == "default_backend":
            raise ConfigError("invalid_storage_backend", 422)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT value FROM config WHERE category=? AND key=?", (category, key)
            ).fetchone()
            value = json.loads(row["value"]) if row else None
            items = value if isinstance(value, list) else []
            yield items
            db.execute(
                "INSERT INTO config (category, key, value) VALUES (?, ?, ?) "
                "ON CONFLICT(category, key) DO UPDATE SET value=excluded.value",
                (category, key, json.dumps(items, ensure_ascii=False)),
            )

    def delete(self, category: str, key: str) -> bool:
        self._check_category(category)
        self._check_key(key)
        with closing(self._connect()) as db, db:
            cursor = db.execute("DELETE FROM config WHERE category=? AND key=?", (category, key))
        return cursor.rowcount > 0
