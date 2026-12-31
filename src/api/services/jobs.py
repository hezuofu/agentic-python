from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import uuid4

from agentic.tenancy import TenantPrincipal
from api.schemas.chat import ChatError
from api.schemas.tasks import JobResult, JobStatus, TaskView

from .task_store import SQLiteTaskStore
from .workspace import WorkspaceError


@dataclass(slots=True)
class Job:
    id: str
    owner: tuple[str, str]
    status: JobStatus = "queued"
    revision: int = 0
    result: JobResult | None = None
    session_id: str | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[None] | None = None
    cancel_resume: Callable[[], None] | None = None
    persist: Callable[[tuple[str, str], TaskView], None] | None = None

    def update(self, status: JobStatus, result: JobResult | None = None) -> None:
        if self.persist is not None:
            self.persist(
                self.owner,
                TaskView(
                    run_id=self.id,
                    status=status,
                    revision=self.revision + 1,
                    result=result,
                    session_id=self.session_id,
                ),
            )
        self.status, self.result = status, result
        self.revision += 1
        self.changed.set()
        self.changed = asyncio.Event()

    def view(self) -> TaskView:
        return TaskView(
            run_id=self.id,
            status=self.status,
            revision=self.revision,
            result=self.result,
            session_id=self.session_id,
        )

    def start_resume(self) -> None:
        if self.status != "paused":
            raise WorkspaceError("task_not_paused", 409)
        self.update("running")


class JobQueue:
    """Bounded background runs owned by one HTTP application."""

    def __init__(self, capacity: int, store: SQLiteTaskStore | None = None) -> None:
        self.capacity = capacity
        self.store = store
        self.jobs: dict[str, Job] = {}
        self.closed = False

    async def restore(self, checkpoint_status: Callable[[Job], Awaitable[str | None]]) -> None:
        if self.store is None:
            return
        for owner, view in self.store.load():
            job = Job(
                view.run_id,
                owner,
                view.status,
                view.revision,
                view.result,
                view.session_id,
                persist=self.store.save,
            )
            if job.status in ("queued", "running", "paused"):
                status = await checkpoint_status(job)
                if status == "paused":
                    if job.status != "paused":
                        job.update("paused", ChatError(code="approval_required", run_id=job.id))
                elif status == "cancelled":
                    job.update("cancelled")
                else:
                    job.update("failed", ChatError(code="task_interrupted", run_id=job.id))
            self.jobs[job.id] = job

    def ensure_capacity(self) -> None:
        active = sum(
            job.task is not None or job.cancel_resume is not None for job in self.jobs.values()
        )
        if self.closed or active >= self.capacity:
            raise WorkspaceError("task_capacity", 503)

    @staticmethod
    def _owner(principal: TenantPrincipal) -> tuple[str, str]:
        return principal.tenant_id, principal.subject

    def get(self, principal: TenantPrincipal, key: str) -> Job:
        job = self.jobs.get(key)
        if job is None or job.owner != self._owner(principal):
            raise WorkspaceError("task_not_found", 404)
        return job

    def list_tasks(self, principal: TenantPrincipal) -> list[TaskView]:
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
        session_id: str | None = None,
    ) -> Job:
        self.ensure_capacity()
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
            if self.store is not None:
                self.store.delete(old.id)
            del self.jobs[old.id]
        job = Job(uuid4().hex, self._owner(principal), session_id=session_id)
        if self.store is not None:
            job.persist = self.store.save
            job.persist(job.owner, job.view())

        async def execute() -> None:
            try:
                job.update("running")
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
