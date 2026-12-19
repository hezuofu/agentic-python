from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .agent import Agent, Message, ToolCall
from .governance import ApprovalDecision, ApprovalRequest
from .tenancy import (
    TenantAccessDenied,
    _check_agent,
    _check_review,
    _resource_key,
    _tenant_id,
    _tool_allowed,
)

if TYPE_CHECKING:
    from .runner import RunState


class RunCheckpointError(RuntimeError):
    """A run checkpoint is missing, incompatible, or cannot be advanced."""


@dataclass(frozen=True, slots=True)
class RunCheckpoint:
    run_id: str
    status: str
    pending_approval: ApprovalRequest | None = None
    model_selection: str | None = None


class SQLiteRunCheckpointStore:
    """Approval checkpoints in a trusted, file-backed SQLite database."""

    def __init__(self, path: str | Path, *, revision: str):
        if str(path) in ("", ":memory:"):
            raise ValueError("Run checkpoints require a SQLite file path")
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("A non-empty runtime revision is required")
        self.path = Path(path).resolve()
        self.revision = revision

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous = FULL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS agent_run_checkpoints (
                    run_id TEXT PRIMARY KEY NOT NULL,
                    revision TEXT NOT NULL,
                    root_agent TEXT NOT NULL,
                    status TEXT NOT NULL,
                    generation INTEGER NOT NULL DEFAULT 0,
                    payload TEXT
                )
            """)
            yield db

    async def get(self, run_id: str, *, root_agent: str | None = None) -> RunCheckpoint | None:
        """Read a checkpoint, optionally enforcing the entry agent and pending tool grants."""
        _check_review()
        row = await asyncio.to_thread(self._read, _resource_key("checkpoint", run_id))
        if row is None:
            return None
        status, revision, saved_root, _, payload = row
        if root_agent is not None:
            _check_agent(root_agent)
            if saved_root != root_agent:
                return None
            if revision != self.revision:
                raise RunCheckpointError("Checkpoint runtime revision does not match")
        request = None
        model_selection = None
        if status == "paused":
            saved = _decode(payload)
            model_selection = saved.get("model_selection")
            if model_selection is not None and not isinstance(model_selection, str):
                raise RunCheckpointError("Invalid checkpoint model selection")
            request = ApprovalRequest(**saved["request"])
            if root_agent is not None:
                agent = saved["agent_name"]
                if saved.get("tenant_id") != _tenant_id():
                    raise TenantAccessDenied("Checkpoint access denied")
                _check_agent(agent)
                if not _tool_allowed(agent, request.tool_name):
                    raise TenantAccessDenied("Tool access denied")
        return RunCheckpoint(run_id, status, request, model_selection)

    async def get_status(self, run_id: str, *, root_agent: str) -> str | None:
        """Read tenant-scoped status without access to approval details."""
        _check_agent(root_agent)
        row = await asyncio.to_thread(self._read, _resource_key("checkpoint", run_id))
        if row is None or row[2] != root_agent:
            return None
        if row[1] != self.revision:
            raise RunCheckpointError("Checkpoint runtime revision does not match")
        return cast(str, row[0])

    async def cancel_paused(self, run_id: str, *, root_agent: str) -> None:
        _check_agent(root_agent)
        await asyncio.to_thread(
            self._cancel_paused, _resource_key("checkpoint", run_id), root_agent
        )

    def _cancel_paused(self, key: str, root_agent: str) -> None:
        with self._connection() as db:
            changed = db.execute(
                "UPDATE agent_run_checkpoints SET status='cancelled', payload=NULL "
                "WHERE run_id=? AND revision=? AND root_agent=? AND status='paused'",
                (key, self.revision, root_agent),
            ).rowcount
            if not changed:
                raise RunCheckpointError("No paused checkpoint to cancel")

    def _read(self, run_id):
        with self._connection() as db:
            return db.execute(
                "SELECT status, revision, root_agent, generation, payload "
                "FROM agent_run_checkpoints WHERE run_id = ?",
                (run_id,),
            ).fetchone()

    def _start(self, run_id, root_agent):
        with self._connection() as db:
            changed = db.execute(
                "INSERT INTO agent_run_checkpoints (run_id, revision, root_agent, status) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(run_id) DO NOTHING",
                (run_id, self.revision, root_agent, "running"),
            ).rowcount
            if not changed:
                raise RunCheckpointError("Run ID already exists")

    def _claim(self, run_id, generation):
        with self._connection() as db:
            changed = db.execute(
                "UPDATE agent_run_checkpoints SET status = ?, generation = generation + 1 "
                "WHERE run_id = ? AND status = ? AND generation = ?",
                ("running", run_id, "paused", generation),
            ).rowcount
            if not changed:
                raise RunCheckpointError("Approval checkpoint was already consumed")

    def _finish(self, run_id, generation, status, payload=None):
        with self._connection() as db:
            changed = db.execute(
                "UPDATE agent_run_checkpoints SET status = ?, payload = ? "
                "WHERE run_id = ? AND status = ? AND generation = ?",
                (status, payload, run_id, "running", generation),
            ).rowcount
            if not changed:
                raise RunCheckpointError("Checkpoint is no longer owned by this execution")


def _snapshot(state: RunState, *, model_selection: str | None = None) -> str:
    (pending,) = state.pending_approvals
    try:
        value = {
            "version": 1,
            "input": state.input,
            "agent_name": state.agent_name,
            "model_selection": model_selection,
            "tenant_id": state._tenant_id,
            "turn": state.turn,
            "handoffs": state.handoffs,
            "usage": state.usage,
            "history": [_message_data(message) for message in state.history],
            "shared": state.shared,
            "approval_ids": sorted(state._approval_ids),
            "request": asdict(pending["request"]),
            "remaining": [_call_data(call) for call in pending["remaining"]],
            "visible": sorted(pending["visible"]) if pending["visible"] is not None else None,
        }
        return json.dumps(_json_value(value), allow_nan=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise RunCheckpointError("Paused state is not JSON serializable") from exc


def _call_data(call: ToolCall) -> dict[str, Any]:
    if not isinstance(call, ToolCall):
        raise TypeError("Expected a ToolCall")
    return {"name": call.name, "arguments": call.arguments, "id": call.id}


def _message_data(message: Message) -> dict[str, Any]:
    if not isinstance(message, Message):
        raise TypeError("Expected a Message")
    metadata = dict(message.metadata)
    if "tool_calls" in metadata:
        metadata["tool_calls"] = [_call_data(call) for call in metadata["tool_calls"]]
    if "tool_call" in metadata:
        metadata["tool_call"] = _call_data(metadata["tool_call"])
    return {
        "role": message.role,
        "content": message.content,
        "name": message.name,
        "tool_call_id": message.tool_call_id,
        "metadata": metadata,
    }


def _json_value(value: Any) -> Any:
    if value is None or type(value) in (str, int, float, bool):
        return value
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json_value(item) for key, item in value.items()}
    raise TypeError("Checkpoint values must use JSON types")


def _decode(payload: str) -> dict[str, Any]:
    value = json.loads(payload)
    if (
        not isinstance(value, dict)
        or type(value.get("version")) is not int
        or value["version"] != 1
    ):
        raise RunCheckpointError("Unsupported run checkpoint format")
    return value


def _restore_history(items: list[dict[str, Any]]) -> list[Message]:
    history = []
    for data in items:
        message = Message(**data)
        if "tool_calls" in message.metadata:
            message.metadata["tool_calls"] = [ToolCall(**c) for c in message.metadata["tool_calls"]]
        if "tool_call" in message.metadata:
            message.metadata["tool_call"] = ToolCall(**message.metadata["tool_call"])
        history.append(message)
    return history


def _restore_paused_state(payload, agent, agents, decision: ApprovalDecision, factory, context):
    saved = _decode(payload)
    if saved.get("tenant_id") != _tenant_id():
        raise TenantAccessDenied("Checkpoint access denied")
    request = ApprovalRequest(**saved["request"])
    if decision.request_id != request.id or type(decision.approved) is not bool:
        raise ValueError("Decision does not match the pending approval")
    name = saved["agent_name"]
    current = agent if name == agent.name else (agents or {}).get(name)
    if not isinstance(current, Agent) or current.name != name:
        raise RunCheckpointError("Supply the saved handoff agent in checkpoint_agents")
    remaining = [ToolCall(**call) for call in saved["remaining"]]
    if not remaining or (remaining[0].name, remaining[0].arguments) != (
        request.tool_name,
        request.arguments,
    ):
        raise RunCheckpointError("Pending tool call does not match the approval checkpoint")
    state = factory(input=saved["input"], context=context, agent_name=name)
    state._tenant_id = _tenant_id()
    state.turn, state.handoffs = saved["turn"], saved["handoffs"]
    state.usage, state.shared = saved["usage"], saved["shared"]
    state.history = _restore_history(saved["history"])
    state._approval_ids = set(saved["approval_ids"])
    state.paused = True
    visible = saved["visible"]
    state.pending_approvals = [
        {
            "request": request,
            "agent": current,
            "tool_call": remaining[0],
            "remaining": remaining,
            "visible": frozenset(visible) if visible is not None else None,
        }
    ]
    return state
