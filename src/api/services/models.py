from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentic.models import (
    PROVIDER_PARAMS,
    AnthropicMessagesModel,
    ChatCompletionsModel,
    Model,
    ProviderKind,
    ResponsesModel,
    capabilities_for,
)
from agentic.models.spec import validate_provider_params
from agentic.models.wire import validate_base_url
from api.schemas.capabilities import ModelView
from api.services.secrets import SecretError, decrypt_secret, encrypt_secret


class ModelStoreError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True, slots=True)
class ModelRecord:
    id: str
    name: str
    model: str
    base_url: str
    api_key_enc: bytes | None
    params: dict[str, Any]
    is_default: bool
    enabled: bool
    provider: str = ProviderKind.CHAT_COMPLETIONS.value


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
            provider TEXT NOT NULL DEFAULT 'chat_completions',
            model TEXT NOT NULL,
            UNIQUE (name))""")
        if not {"provider", "model"} <= self._columns(db):
            with db:
                db.execute("BEGIN IMMEDIATE")
                columns = self._columns(db)
                if "provider" not in columns:
                    db.execute(
                        "ALTER TABLE models ADD COLUMN provider TEXT NOT NULL"
                        " DEFAULT 'chat_completions'"
                    )
                if "model" not in columns:
                    db.execute("ALTER TABLE models ADD COLUMN model TEXT NOT NULL DEFAULT ''")
                    db.execute("UPDATE models SET model=name")
        return db

    @staticmethod
    def _columns(db: sqlite3.Connection) -> set[str]:
        return {row["name"] for row in db.execute("PRAGMA table_info(models)")}

    @staticmethod
    def _row(row: sqlite3.Row) -> ModelRecord:
        return ModelRecord(
            id=row["id"],
            name=row["name"],
            model=row["model"],
            base_url=row["base_url"],
            api_key_enc=row["api_key_enc"],
            params=json.loads(row["params"]),
            is_default=bool(row["is_default"]),
            enabled=bool(row["enabled"]),
            provider=row["provider"],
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
        with closing(self._connect()) as db, db:
            if db.execute("SELECT 1 FROM models LIMIT 1").fetchone():
                return
            provider = os.getenv("AGENT_MODEL_PROVIDER", "").strip()
            try:
                kind = ProviderKind(provider) if provider else ProviderKind.CHAT_COMPLETIONS
            except ValueError:
                raise ModelStoreError("invalid_provider", 500) from None
            params = self._seed_params(kind)
            try:
                base_url = validate_base_url(base_url)
            except ValueError:
                raise ModelStoreError("invalid_model", 500) from None
            for index, name in enumerate(dict.fromkeys([primary, *alternatives])):
                db.execute(
                    "INSERT INTO models"
                    " (id, name, model, base_url, api_key_enc, params,"
                    " is_default, enabled, provider)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (
                        uuid4().hex,
                        name,
                        name,
                        base_url,
                        _encrypt(api_key),
                        json.dumps(params),
                        int(index == 0),
                        kind.value,
                    ),
                )

    @staticmethod
    def _seed_params(kind: ProviderKind) -> dict[str, Any]:
        params: dict[str, Any] = {}
        try:
            for key in sorted(PROVIDER_PARAMS[kind.value] - {"extra_body", "extra_headers"}):
                raw = os.getenv(f"AGENT_MODEL_{key.upper()}", "").strip()
                if not raw:
                    continue
                if key in {"timeout", "temperature"}:
                    params[key] = float(raw)
                elif key in {"max_tokens", "max_output_tokens", "max_response_bytes"}:
                    params[key] = int(raw)
                else:
                    params[key] = raw
            validate_provider_params(kind, params)
        except ValueError:
            raise ModelStoreError("invalid_params", 500) from None
        return params

    def list_models(self) -> list[ModelView]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT name, is_default, provider FROM models WHERE enabled=1"
                " ORDER BY is_default DESC, rowid"
            ).fetchall()
        return [ModelView(name=row["name"], default=bool(row["is_default"])) for row in rows]

    @property
    def default(self) -> str | None:
        models = self.list_models()
        return models[0].name if models else None

    def allows(self, name: str) -> bool:
        names = {item.name for item in self.list_models()}
        return name in names

    def details(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM models ORDER BY is_default DESC, rowid").fetchall()
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "model": row["model"],
                "base_url": row["base_url"],
                "params": json.loads(row["params"]),
                "is_default": bool(row["is_default"]),
                "enabled": bool(row["enabled"]),
                "has_key": row["api_key_enc"] is not None,
                "provider": row["provider"],
                "capabilities": capabilities_for(row["provider"]),
            }
            for row in rows
        ]

    def build_model(self, name: str | None = None) -> Model:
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
        try:
            kind = ProviderKind(record.provider)
        except ValueError:
            raise ModelStoreError("invalid_provider", 500) from None
        params = {
            key: value for key, value in record.params.items() if key in PROVIDER_PARAMS[kind.value]
        }
        key = _decrypt(record.api_key_enc)
        base_url = record.base_url.rstrip("/")
        if kind is ProviderKind.ANTHROPIC:
            return AnthropicMessagesModel(
                base_url=base_url,
                api_key=key,
                model=record.model,
                max_tokens=params.pop("max_tokens", 4096),
                **params,
            )
        if kind is ProviderKind.RESPONSES:
            return ResponsesModel(
                base_url=base_url,
                api_key=key,
                model=record.model,
                **params,
            )
        return ChatCompletionsModel(
            base_url=base_url,
            api_key=key,
            model=record.model,
            **params,
        )

    def upsert(self, payload: dict[str, Any], *, model_id: str | None = None) -> dict[str, Any]:
        raw_name = payload.get("name")
        raw_url = payload.get("base_url")
        model = payload.get("model")
        api_key = payload.get("api_key")
        params = payload.get("params", {})
        is_default = bool(payload.get("is_default", False))
        enabled = bool(payload.get("enabled", True))
        provider = payload.get("provider")
        if not isinstance(raw_name, str) or not 1 <= len(name := raw_name.strip()) <= 200:
            raise ModelStoreError("invalid_model", 422)
        if "model" in payload:
            if not isinstance(model, str) or not 1 <= len(model := model.strip()) <= 200:
                raise ModelStoreError("invalid_model", 422)
        if not isinstance(raw_url, str):
            raise ModelStoreError("invalid_model", 422)
        base_url = raw_url.strip()
        try:
            validate_base_url(base_url)
        except ValueError:
            raise ModelStoreError("invalid_model", 422) from None
        if not isinstance(params, dict):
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
            selected = (
                provider
                if provider is not None
                else (
                    existing["provider"]
                    if existing is not None
                    else ProviderKind.CHAT_COMPLETIONS.value
                )
            )
            try:
                kind = ProviderKind(str(selected))
            except ValueError:
                raise ModelStoreError("invalid_provider", 422) from None
            try:
                validate_provider_params(kind, params)
                serialized_params = json.dumps(params, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError):
                raise ModelStoreError("invalid_params", 422) from None
            if model is None:
                model = existing["model"] if existing is not None else name
            key_blob = (
                _encrypt(api_key) if api_key else (existing["api_key_enc"] if existing else None)
            )
            if key_blob is None:
                raise ModelStoreError("invalid_model_key", 422)
            if is_default:
                db.execute("UPDATE models SET is_default=0")
            if existing is not None:
                db.execute(
                    "UPDATE models SET name=?, model=?, base_url=?, api_key_enc=?, params=?,"
                    " is_default=?, enabled=?, provider=? WHERE id=?",
                    (
                        name,
                        model,
                        base_url,
                        key_blob,
                        serialized_params,
                        int(is_default),
                        int(enabled),
                        kind.value,
                        model_id,
                    ),
                )
                saved_id = model_id
            else:
                saved_id = uuid4().hex
                db.execute(
                    "INSERT INTO models"
                    " (id, name, model, base_url, api_key_enc, params,"
                    " is_default, enabled, provider)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        saved_id,
                        name,
                        model,
                        base_url,
                        key_blob,
                        serialized_params,
                        int(is_default),
                        int(enabled),
                        kind.value,
                    ),
                )
        return next(item for item in self.details() if item["id"] == saved_id)

    def delete(self, model_id: str) -> bool:
        with closing(self._connect()) as db, db:
            cursor = db.execute("DELETE FROM models WHERE id=?", (model_id,))
        return cursor.rowcount > 0
