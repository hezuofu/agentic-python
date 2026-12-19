"""Read/adapt engine state for the application-layer capability screens."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from collections.abc import AsyncGenerator, Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import Any

from agentic.agent import Agent
from agentic.mcp import MCPRegistry
from agentic.memory import SQLiteLongTermMemory
from agentic.memory.long_term import MemoryRecord
from agentic.orchestration import AgentTask, ParallelAgents
from agentic.skills import LocalSkillCatalog
from agentic.tenancy import TenantAccessDenied, TenantPrincipal, _check_agent, tenant_scope
from api.schemas.capabilities import (
    AgentOutcomeView,
    AgentView,
    ConnectorView,
    MemoryView,
    ModelView,
    SkillView,
)


class ModelCatalog:
    """Models available on the configured Chat Completions endpoint."""

    def __init__(self, names: Iterable[str] = ()) -> None:
        cleaned = tuple(dict.fromkeys(name.strip() for name in names if name and name.strip()))
        self.names = cleaned
        self.default = cleaned[0] if cleaned else None

    @classmethod
    def from_env(cls, *, prefix: str = "AGENT_MODEL_") -> ModelCatalog:
        primary = os.getenv(f"{prefix}MODEL", "").strip()
        alternatives = [part.strip() for part in os.getenv(f"{prefix}ALTERNATIVES", "").split(",")]
        ordered = [primary, *alternatives] if primary else alternatives
        return cls(ordered)

    def list(self) -> list[ModelView]:
        return [ModelView(name=name, default=name == self.default) for name in self.names]

    def allows(self, name: str) -> bool:
        return not self.names or name in self.names


class CapabilityError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _memory_to_view(record: MemoryRecord) -> MemoryView:
    return MemoryView(key=record.key, value=record.value, metadata=dict(record.metadata))


class MemoryBrowser:
    """List, add and remove tenant-scoped long-term memories over a SQLite file."""

    def __init__(self, path: str | Path, *, namespace: str = "default") -> None:
        if not str(path).strip() or str(path) == ":memory:":
            raise ValueError("A durable SQLite file path is required")
        if not isinstance(namespace, str) or not namespace.strip():
            raise ValueError("A non-empty memory namespace is required")
        self._path = Path(path).expanduser().resolve()
        self._namespace = namespace

    def _memory(self) -> SQLiteLongTermMemory:
        # Must be constructed inside tenant_scope so it binds the active tenant.
        return SQLiteLongTermMemory(self._path, namespace=self._namespace)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path, timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def list(self, principal: TenantPrincipal, *, limit: int = 100) -> list[MemoryView]:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise CapabilityError("invalid_limit", 422)
        with tenant_scope(principal), closing(self._connect()) as db:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='agentic_memory_records'"
            ).fetchone()
            if exists is None:
                return []
            rows = db.execute(
                """SELECT r.key, r.value, r.metadata FROM agentic_memory_records AS r
                LEFT JOIN agentic_memory_expirations AS e USING (tenant, namespace, key)
                WHERE r.tenant = ? AND r.namespace = ?
                    AND (e.expires_at IS NULL OR e.expires_at > CAST(strftime('%s','now') AS REAL))
                ORDER BY r.key LIMIT ?""",
                (principal.tenant_id, self._namespace, limit),
            ).fetchall()
        return [
            MemoryView(
                key=row["key"],
                value=json.loads(row["value"]),
                metadata=json.loads(row["metadata"]),
            )
            for row in rows
        ]

    async def search(
        self, principal: TenantPrincipal, query: str, *, limit: int = 20
    ) -> list[MemoryView]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise CapabilityError("invalid_limit", 422)
        if not isinstance(query, str):
            raise CapabilityError("invalid_query", 422)
        with tenant_scope(principal):
            records = await self._memory().search(query, limit=limit)
        return [_memory_to_view(record) for record in records]

    async def add(
        self,
        principal: TenantPrincipal,
        key: str,
        value: Any,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        with tenant_scope(principal):
            await self._memory().store(key, value, **(metadata or {}))

    async def delete(self, principal: TenantPrincipal, key: str) -> bool:
        with tenant_scope(principal):
            return bool(await self._memory().delete(key))


class SkillBrowser:
    def __init__(self, catalog: LocalSkillCatalog | None, agent: str) -> None:
        self._catalog = catalog
        self._agent = agent

    def list(self, principal: TenantPrincipal | None) -> list[SkillView]:
        if self._catalog is None or principal is None:
            return []
        if "load_skill" not in principal.agents.get(self._agent, ()):
            return []
        return [
            SkillView(name=item.name, description=item.description)
            for item in self._catalog.metadata
        ]


class ConnectorBrowser:
    def __init__(
        self, registry: MCPRegistry | None, agent: str, direct_tools: Iterable[str], timeout: float
    ) -> None:
        self._registry = registry
        self._agent = agent
        self._direct_tools = frozenset(direct_tools)
        self._timeout = timeout

    def list(self, principal: TenantPrincipal | None) -> list[ConnectorView]:
        if self._registry is None or principal is None:
            return []
        allowed = principal.agents.get(self._agent, ())
        return [
            ConnectorView(
                name=tool.name,
                description=tool.description,
                input_schema=tool.input_schema,
                annotations=tool.annotations,
                callable=tool.name in self._direct_tools,
            )
            for tool in self._registry.list_tools()
            if tool.name in allowed
        ]

    async def invoke(
        self, principal: TenantPrincipal | None, name: str, arguments: dict[str, Any]
    ) -> Any:
        if (
            principal is None
            or name not in principal.agents.get(self._agent, ())
            or name not in self._direct_tools
        ):
            raise CapabilityError("connector_forbidden", 403)
        if self._registry is None:
            raise CapabilityError("connectors_unavailable", 409)
        try:
            with tenant_scope(principal):
                return await asyncio.wait_for(
                    self._registry.call_tool(name, arguments), timeout=self._timeout
                )
        except asyncio.TimeoutError:
            raise CapabilityError("connector_timeout", 504) from None
        except KeyError:
            raise CapabilityError("connector_not_found", 404) from None
        except Exception as exc:
            raise CapabilityError("connector_call_failed", 400) from exc


class AgentBrowser:
    """Expose the configured agents and run bounded, isolated orchestrations."""

    def __init__(self, agents: Mapping[str, Agent] | None, principal_agent: str = "chat") -> None:
        self._agents = dict(agents or {})
        self._principal_agent = principal_agent

    def list(self, principal: TenantPrincipal | None) -> list[AgentView]:
        if principal is None:
            return []
        views: list[AgentView] = []
        for name, agent in sorted(self._agents.items()):
            if name not in principal.agents:
                continue
            description = agent.metadata.get("description")
            if not isinstance(description, str):
                description = agent.instructions if isinstance(agent.instructions, str) else ""
            views.append(
                AgentView(
                    name=name,
                    description=description,
                    tools=[
                        tool.name
                        for tool in agent.tools
                        if hasattr(tool, "name") and tool.name in principal.agents[name]
                    ],
                )
            )
        return views

    def _build_batch(self, principal: TenantPrincipal, tasks: Iterable[Any]) -> list[AgentTask]:
        if not self._agents:
            raise CapabilityError("agents_unavailable", 409)
        batch: list[AgentTask] = []
        for item in tasks:
            if item.agent not in self._agents:
                raise CapabilityError("agent_not_found", 404)
            try:
                with tenant_scope(principal):
                    _check_agent(item.agent)
            except TenantAccessDenied as exc:
                raise CapabilityError("agent_forbidden", 403) from exc
            batch.append(
                AgentTask(
                    key=item.key,
                    agent=self._agents[item.agent],
                    task=item.task,
                    depends_on=tuple(item.depends_on),
                )
            )
        return batch

    @staticmethod
    def _view(outcomes: Mapping[str, Any]) -> dict[str, AgentOutcomeView]:
        return {
            key: AgentOutcomeView(
                status=outcome.status,
                output=outcome.output,
                error_type=outcome.error_type,
                blocked_by=list(outcome.blocked_by),
            )
            for key, outcome in outcomes.items()
        }

    async def orchestrate(
        self, principal: TenantPrincipal, tasks: Iterable[Any], max_concurrency: int
    ) -> dict[str, AgentOutcomeView]:
        batch = self._build_batch(principal, tasks)
        runner = ParallelAgents(max_concurrency=max_concurrency)
        try:
            with tenant_scope(principal):
                outcomes = await runner.run_with_outcomes(batch)
        except ValueError as exc:
            raise CapabilityError("invalid_orchestration", 400) from exc
        return self._view(outcomes)

    async def orchestrate_stream(
        self, principal: TenantPrincipal, tasks: Iterable[Any], max_concurrency: int
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Yield live lifecycle events, then the terminal result and complete.

        The engine callback runs in the same event loop as the caller, so a
        queue is a safe bridge from the synchronous observer to this generator.
        """
        batch = self._build_batch(principal, tasks)
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        runner = ParallelAgents(max_concurrency=max_concurrency)

        def on_event(event: str, payload: dict[str, Any]) -> None:
            queue.put_nowait({"event": event, "data": payload})

        async def execute() -> None:
            try:
                with tenant_scope(principal):
                    outcomes = await runner.run_with_outcomes(batch, on_event=on_event)
                views = self._view(outcomes)
                queue.put_nowait(
                    {
                        "event": "result",
                        "data": {
                            "outcomes": {key: view.model_dump() for key, view in views.items()}
                        },
                    }
                )
            except ValueError as exc:
                queue.put_nowait(
                    {
                        "event": "error",
                        "data": {"code": "invalid_orchestration", "message": str(exc)},
                    }
                )
            except BaseException as exc:  # pragma: no cover - defensive streaming guard
                queue.put_nowait(
                    {
                        "event": "error",
                        "data": {"code": "orchestration_failed", "message": str(exc)},
                    }
                )
            finally:
                queue.put_nowait({"event": "complete", "data": {}})

        worker = asyncio.create_task(execute())
        try:
            while True:
                message = await queue.get()
                yield message
                if message["event"] == "complete":
                    break
        finally:
            if not worker.done():
                worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
