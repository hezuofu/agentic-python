from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentic.models import ChatCompletionsHTTPModel
from api.schemas.capabilities import ModelView
from api.services.secrets import SecretError, decrypt_secret, encrypt_secret

_PARAMS = frozenset(
    {
        "timeout",
        "max_response_bytes",
        "extra_headers",
        "temperature",
        "max_tokens",
        "extra_body",
        "provider_name",
    }
)


class ModelStoreError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True, slots=True)
class ModelRecord:
    id: str
    name: str
    base_url: str
    api_key_enc: bytes | None
    params: dict[str, Any]
    is_default: bool
    enabled: bool


def _encrypt(plain: str) -> bytes:
    return encrypt_secret(plain)


def _decrypt(blob: bytes) -> str:
    try:
        return decrypt_secret(blob)
    except SecretError:
        raise ModelStoreError("invalid_model_key", 500) from None


class ModelStore:
    """Persist model endpoints and parameters; expose only safe metadata."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).resolve()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS models (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, base_url TEXT NOT NULL,
            api_key_enc BLOB, params TEXT NOT NULL DEFAULT '{}',
            is_default INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
            UNIQUE (name))""")
        return db

    @staticmethod
    def _row(row: sqlite3.Row) -> ModelRecord:
        return ModelRecord(
            id=row["id"],
            name=row["name"],
            base_url=row["base_url"],
            api_key_enc=row["api_key_enc"],
            params=json.loads(row["params"]),
            is_default=bool(row["is_default"]),
            enabled=bool(row["enabled"]),
        )

    def seed_from_env(self) -> None:
        """Populate the initial model catalog from AGENT_MODEL_* when empty."""
        base_url = os.getenv("AGENT_MODEL_BASE_URL", "").strip()
        api_key = os.getenv("AGENT_MODEL_API_KEY", "").strip()
        primary = os.getenv("AGENT_MODEL_MODEL", "").strip()
        if not (base_url and api_key and primary):
            return
        alternatives = [
            part.strip()
            for part in os.getenv("AGENT_MODEL_ALTERNATIVES", "").split(",")
            if part.strip()
        ]
        params: dict[str, Any] = {}
        for key in ("timeout", "max_response_bytes", "temperature", "max_tokens", "provider_name"):
            env_name = f"AGENT_MODEL_{key.upper()}"
            raw = os.getenv(env_name, "").strip()
            if not raw:
                continue
            if key == "provider_name":
                params[key] = raw
            else:
                params[key] = float(raw) if key in {"timeout", "temperature"} else int(raw)
        with closing(self._connect()) as db, db:
            if db.execute("SELECT 1 FROM models LIMIT 1").fetchone():
                return
            for index, name in enumerate(dict.fromkeys([primary, *alternatives])):
                db.execute(
                    "INSERT INTO models"
                    " (id, name, base_url, api_key_enc, params, is_default, enabled)"
                    " VALUES (?, ?, ?, ?, ?, ?, 1)",
                    (
                        uuid4().hex,
                        name,
                        base_url,
                        _encrypt(api_key),
                        json.dumps(params),
                        int(index == 0),
                    ),
                )

    def list(self) -> list[ModelView]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT name, is_default FROM models WHERE enabled=1"
                " ORDER BY is_default DESC, rowid"
            ).fetchall()
        return [ModelView(name=row["name"], default=bool(row["is_default"])) for row in rows]

    @property
    def default(self) -> str | None:
        models = self.list()
        return models[0].name if models else None

    def allows(self, name: str) -> bool:
        names = {item.name for item in self.list()}
        return name in names

    def details(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM models ORDER BY is_default DESC, rowid").fetchall()
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "base_url": row["base_url"],
                "params": json.loads(row["params"]),
                "is_default": bool(row["is_default"]),
                "enabled": bool(row["enabled"]),
                "has_key": row["api_key_enc"] is not None,
            }
            for row in rows
        ]

    def build_model(self, name: str | None = None) -> ChatCompletionsHTTPModel:
        with closing(self._connect()) as db:
            if name is None:
                row = db.execute(
                    "SELECT * FROM models WHERE enabled=1 ORDER BY is_default DESC, rowid LIMIT 1"
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM models WHERE name=? AND enabled=1", (name,)
                ).fetchone()
        if row is None:
            raise ModelStoreError("model_not_found", 404)
        record = self._row(row)
        if record.api_key_enc is None:
            raise ModelStoreError("model_key_missing", 422)
        params = {key: value for key, value in record.params.items() if key in _PARAMS}
        return ChatCompletionsHTTPModel(
            base_url=record.base_url,
            api_key=_decrypt(record.api_key_enc),
            model=record.name,
            **params,
        )

    def upsert(self, payload: dict[str, Any], *, model_id: str | None = None) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        base_url = str(payload.get("base_url", "")).strip()
        api_key = payload.get("api_key")
        params = payload.get("params") or {}
        is_default = bool(payload.get("is_default", False))
        enabled = bool(payload.get("enabled", True))
        if not name or len(name) > 200 or not base_url.startswith(("https://", "http://")):
            raise ModelStoreError("invalid_model", 422)
        if not isinstance(params, dict) or set(params) - _PARAMS:
            raise ModelStoreError("invalid_params", 422)
        if api_key is not None and not isinstance(api_key, str):
            raise ModelStoreError("invalid_model_key", 422)
        api_key = api_key.strip() if api_key is not None else None
        with closing(self._connect()) as db, db:
            existing = (
                db.execute("SELECT * FROM models WHERE id=?", (model_id,)).fetchone()
                if model_id
                else None
            )
            if model_id and existing is None:
                raise ModelStoreError("model_not_found", 404)
            if existing is not None and base_url != existing["base_url"] and not api_key:
                raise ModelStoreError("model_key_required_for_new_endpoint", 422)
            key_blob = (
                _encrypt(api_key) if api_key else (existing["api_key_enc"] if existing else None)
            )
            if key_blob is None:
                raise ModelStoreError("invalid_model_key", 422)
            if is_default:
                db.execute("UPDATE models SET is_default=0")
            if existing is not None:
                db.execute(
                    "UPDATE models SET name=?, base_url=?, api_key_enc=?, params=?,"
                    " is_default=?, enabled=? WHERE id=?",
                    (
                        name,
                        base_url,
                        key_blob,
                        json.dumps(params, ensure_ascii=False),
                        int(is_default),
                        int(enabled),
                        model_id,
                    ),
                )
                saved_id = model_id
            else:
                saved_id = uuid4().hex
                db.execute(
                    "INSERT INTO models"
                    " (id, name, base_url, api_key_enc, params, is_default, enabled)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        saved_id,
                        name,
                        base_url,
                        key_blob,
                        json.dumps(params, ensure_ascii=False),
                        int(is_default),
                        int(enabled),
                    ),
                )
        return next(item for item in self.details() if item["id"] == saved_id)

    def delete(self, model_id: str) -> bool:
        with closing(self._connect()) as db, db:
            cursor = db.execute("DELETE FROM models WHERE id=?", (model_id,))
        return cursor.rowcount > 0
