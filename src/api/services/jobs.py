from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import uuid4

from agentic.tenancy import TenantPrincipal
from api.schemas.chat import ChatError
from api.schemas.tasks import JobResult, JobStatus, TaskView

from .workspace import WorkspaceError


@dataclass(slots=True)
class Job:
    id: str
    owner: tuple[str, str]
    status: JobStatus = "queued"
    revision: int = 0
    result: JobResult | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None

    def update(self, status: JobStatus, result: JobResult | None = None) -> None:
        self.status, self.result = status, result
        self.revision += 1
        self.changed.set()
        self.changed = asyncio.Event()

    def view(self) -> TaskView:
        return TaskView(
            run_id=self.id, status=self.status, revision=self.revision, result=self.result
        )

    def start_resume(self) -> None:
        if self.status != "paused":
            raise WorkspaceError("task_not_paused", 409)
        self.update("running")


class JobQueue:
    """Bounded background runs owned by one HTTP application."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.jobs: dict[str, Job] = {}
        self.closed = False

    @staticmethod
    def _owner(principal: TenantPrincipal) -> tuple[str, str]:
        return principal.tenant_id, principal.subject

    def get(self, principal: TenantPrincipal, key: str) -> Job:
        job = self.jobs.get(key)
        if job is None or job.owner != self._owner(principal):
            raise WorkspaceError("task_not_found", 404)
        return job

    def list(self, principal: TenantPrincipal) -> list[TaskView]:
        owner = self._owner(principal)
        return [job.view() for job in reversed(self.jobs.values()) if job.owner == owner]

    def approval_job(self, principal: TenantPrincipal, key: str) -> Job | None:
        job = self.jobs.get(key)
        if job is None or job.owner[0] != principal.tenant_id:
            return None
        if job.status != "paused" or job.task is not None:
            raise WorkspaceError("task_not_paused", 409)
        return job

    def submit(
        self,
        principal: TenantPrincipal,
        run: Callable[[str], Awaitable[tuple[JobStatus, JobResult]]],
    ) -> Job:
        if self.closed or sum(job.task is not None for job in self.jobs.values()) >= self.capacity:
            raise WorkspaceError("task_capacity", 503)
        if len(self.jobs) >= 128:
            old = next(
                (
                    job
                    for job in self.jobs.values()
                    if job.task is None and job.status in ("completed", "failed", "cancelled")
                ),
                None,
            )
            if old is None:
                raise WorkspaceError("task_capacity", 503)
            del self.jobs[old.id]
        job = Job(uuid4().hex, self._owner(principal))

        async def execute() -> None:
            job.update("running")
            try:
                status, result = await run(job.id)
                job.update(status, result)
            except asyncio.CancelledError:
                job.update("cancelled")
                raise
            except Exception:
                job.update("failed", ChatError(code="run_failed", run_id=job.id))

        self.jobs[job.id] = job
        job.task = asyncio.create_task(execute())

        def settled(task: asyncio.Task[None]) -> None:
            if task.cancelled() and job.status != "cancelled":
                job.update("cancelled")
            job.task = None

        job.task.add_done_callback(settled)
        return job

    async def close(self) -> None:
        self.closed = True
        active = [job.task for job in self.jobs.values() if job.task is not None]
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)
