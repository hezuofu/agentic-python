from __future__ import annotations

import asyncio
import calendar
import json
import logging
import os
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import closing, suppress
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from tzlocal import get_localzone

from agentic.tenancy import TenantPrincipal
from api.schemas.chat import ChatRequest
from api.schemas.schedules import (
    ScheduleDetail,
    ScheduleRunView,
    ScheduleTrigger,
    ScheduleView,
)
from api.schemas.tasks import JobStatus
from api.services.workspace import WorkspaceError

if TYPE_CHECKING:
    from api.services.runs import RunService

logger = logging.getLogger(__name__)

_MAX_SCHEDULES = 100
_MAX_RUNS = 200


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class ScheduleCalendar:
    """Translate wall-clock triggers into unambiguous UTC occurrences."""

    def __init__(self, zone: tzinfo) -> None:
        self.zone = zone

    @classmethod
    def from_environment(cls) -> ScheduleCalendar:
        configured = os.getenv("AGENTIC_SCHEDULE_TIMEZONE", "").strip()
        if configured:
            try:
                return cls(ZoneInfo(configured))
            except (ValueError, ZoneInfoNotFoundError):
                raise ValueError("AGENTIC_SCHEDULE_TIMEZONE must be an IANA timezone") from None
        return cls(get_localzone())

    def _wall_time(self, value: datetime) -> datetime | None:
        # On overlap, choose the first occurrence. On a gap, the wall time is invalid.
        candidate = value.replace(tzinfo=self.zone, fold=0).astimezone(timezone.utc)
        if candidate.astimezone(self.zone).replace(tzinfo=None) != value:
            return None
        return candidate

    def to_utc(self, value: datetime) -> datetime:
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc)
        candidate = self._wall_time(value)
        if candidate is None:
            raise WorkspaceError("invalid_schedule", 422)
        return candidate

    def next(self, trigger: ScheduleTrigger, base: datetime) -> datetime:
        base = base.astimezone(timezone.utc)
        if trigger.kind == "interval":
            assert trigger.interval_minutes is not None
            return base + timedelta(minutes=trigger.interval_minutes)
        if trigger.kind == "once":
            assert trigger.run_at is not None
            return self.to_utc(trigger.run_at)

        hour, minute = map(int, (trigger.time_of_day or "00:00").split(":"))
        local = base.astimezone(self.zone)

        def at(day: date) -> datetime | None:
            return self._wall_time(datetime(day.year, day.month, day.day, hour, minute))

        if trigger.kind in {"daily", "weekly"}:
            for offset in range(15):
                day = local.date() + timedelta(days=offset)
                if trigger.kind == "weekly" and day.weekday() not in (trigger.weekdays or ()):
                    continue
                candidate = at(day)
                if candidate is not None and candidate > base:
                    return candidate
        elif trigger.kind == "monthly":
            assert trigger.day_of_month is not None
            year, month = local.year, local.month
            for _ in range(24):
                last = calendar.monthrange(year, month)[1]
                candidate = at(date(year, month, min(trigger.day_of_month, last)))
                if candidate is not None and candidate > base:
                    return candidate
                year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        raise WorkspaceError("invalid_schedule", 422)


class ScheduleService:
    """Persisted scheduled tasks that submit background agent runs on time."""

    def __init__(
        self,
        path: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
        tz: tzinfo | None = None,
        principal_for: Callable[[str, str], TenantPrincipal | None] | None = None,
        autostart: bool = True,
        interval: float = 15.0,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.calendar = (
            ScheduleCalendar(tz) if tz is not None else ScheduleCalendar.from_environment()
        )
        self.principal_for = principal_for
        self.autostart = autostart
        self.interval = interval
        self.runner: RunService | None = None
        self._task: asyncio.Task[None] | None = None

    # ---- storage -----------------------------------------------------------

    def _open(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute(
                """CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY, tenant TEXT NOT NULL, subject TEXT NOT NULL,
                    name TEXT NOT NULL, prompt TEXT NOT NULL, model TEXT,
                    kind TEXT NOT NULL, run_at TEXT, time_of_day TEXT, weekdays TEXT,
                    day_of_month INTEGER, interval_minutes INTEGER,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    next_run_at TEXT, last_run_at TEXT, last_status TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS schedule_runs (
                    id TEXT PRIMARY KEY, schedule_id TEXT NOT NULL, tenant TEXT NOT NULL,
                    subject TEXT NOT NULL, run_id TEXT NOT NULL,
                    trigger TEXT NOT NULL, status TEXT NOT NULL,
                    scheduled_for TEXT, created_at TEXT NOT NULL)"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS schedule_owner ON schedules (tenant, subject)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS schedule_run_owner "
                "ON schedule_runs (tenant, subject, schedule_id, created_at)"
            )
        except Exception:
            db.close()
            raise
        return db

    def bind(self, runner: RunService) -> None:
        self.runner = runner

    def _now(self) -> datetime:
        value = self.clock()
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    def _utc(self, value: datetime) -> datetime:
        return self.calendar.to_utc(value)

    # ---- trigger math ------------------------------------------------------

    def _next(self, trigger: ScheduleTrigger, base: datetime) -> datetime:
        return self.calendar.next(trigger, base)

    def _first_run(self, trigger: ScheduleTrigger, now: datetime) -> datetime:
        if trigger.kind == "once":
            assert trigger.run_at is not None
            moment = self._utc(trigger.run_at)
            if moment <= now:
                raise WorkspaceError("schedule_in_past", 422)
            return moment
        return self._next(trigger, now)

    def _columns(self, trigger: ScheduleTrigger) -> tuple[Any, ...]:
        run_at = _stamp(self._utc(trigger.run_at)) if trigger.run_at is not None else None
        weekdays = json.dumps(trigger.weekdays) if trigger.weekdays is not None else None
        return (
            trigger.kind,
            run_at,
            trigger.time_of_day,
            weekdays,
            trigger.day_of_month,
            trigger.interval_minutes,
        )

    @staticmethod
    def _trigger(row: Mapping[str, Any] | sqlite3.Row) -> ScheduleTrigger:
        return ScheduleTrigger(
            kind=row["kind"],
            run_at=_parse_utc(row["run_at"]),
            time_of_day=row["time_of_day"],
            weekdays=json.loads(row["weekdays"]) if row["weekdays"] else None,
            day_of_month=row["day_of_month"],
            interval_minutes=row["interval_minutes"],
        )

    # ---- views -------------------------------------------------------------

    def _view(self, row: Mapping[str, Any]) -> ScheduleView:
        return ScheduleView(
            id=row["id"],
            name=row["name"],
            prompt=row["prompt"],
            model=row["model"],
            trigger=self._trigger(row),
            enabled=bool(row["enabled"]),
            next_run_at=row["next_run_at"],
            last_run_at=row["last_run_at"],
            last_status=row["last_status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _run_view(row: Mapping[str, Any]) -> ScheduleRunView:
        return ScheduleRunView(
            id=row["id"],
            schedule_id=row["schedule_id"],
            run_id=row["run_id"],
            trigger=row["trigger"],
            status=row["status"],
            scheduled_for=row["scheduled_for"],
            created_at=row["created_at"],
        )

    def _sync(self, db, principal: TenantPrincipal, schedule_id: str | None = None) -> None:
        if self.runner is None:
            return
        sql = (
            "SELECT id, schedule_id, run_id FROM schedule_runs "
            "WHERE tenant=? AND subject=? AND status IN ('queued','running','paused')"
        )
        args: list[Any] = [principal.tenant_id, principal.subject]
        if schedule_id is not None:
            sql += " AND schedule_id=?"
            args.append(schedule_id)
        for row in db.execute(sql, args).fetchall():
            current = self.runner.job_status(principal, row["run_id"])
            if current is None:
                continue
            db.execute(
                "UPDATE schedule_runs SET status=? WHERE id=? AND status<>?",
                (current, row["id"], current),
            )
            latest = db.execute(
                "SELECT status FROM schedule_runs WHERE schedule_id=? AND tenant=? AND subject=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (row["schedule_id"], principal.tenant_id, principal.subject),
            ).fetchone()
            if latest is not None:
                db.execute(
                    "UPDATE schedules SET last_status=? WHERE id=?",
                    (latest["status"], row["schedule_id"]),
                )

    @staticmethod
    def _row(
        db, principal: TenantPrincipal, schedule_id: str, *, missing: str = "schedule_not_found"
    ):
        row = db.execute(
            "SELECT * FROM schedules WHERE id=? AND tenant=? AND subject=?",
            (schedule_id, principal.tenant_id, principal.subject),
        ).fetchone()
        if row is None:
            raise WorkspaceError(missing, 404)
        return row

    # ---- CRUD --------------------------------------------------------------

    def list_schedules(self, principal: TenantPrincipal) -> list[ScheduleView]:
        with closing(self._open()) as db, db:
            self._sync(db, principal)
            rows = db.execute(
                "SELECT * FROM schedules WHERE tenant=? AND subject=? "
                "ORDER BY created_at DESC, rowid DESC",
                (principal.tenant_id, principal.subject),
            ).fetchall()
        return [self._view(row) for row in rows]

    def get(self, principal: TenantPrincipal, schedule_id: str) -> ScheduleDetail:
        with closing(self._open()) as db, db:
            self._sync(db, principal, schedule_id)
            row = self._row(db, principal, schedule_id)
            runs = db.execute(
                "SELECT * FROM schedule_runs WHERE schedule_id=? AND tenant=? AND subject=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 20",
                (schedule_id, principal.tenant_id, principal.subject),
            ).fetchall()
        return ScheduleDetail(
            **self._view(row).model_dump(), runs=[self._run_view(r) for r in runs]
        )

    def create(
        self,
        principal: TenantPrincipal,
        *,
        name: str,
        prompt: str,
        trigger: ScheduleTrigger,
        model: str | None = None,
        enabled: bool = True,
    ) -> ScheduleView:
        now = self._now()
        next_run = _stamp(self._first_run(trigger, now)) if enabled else None
        key = uuid4().hex
        stamp = _stamp(now)
        kind, run_at, time_of_day, weekdays, day_of_month, interval = self._columns(trigger)
        with closing(self._open()) as db, db:
            count = db.execute(
                "SELECT COUNT(*) FROM schedules WHERE tenant=? AND subject=?",
                (principal.tenant_id, principal.subject),
            ).fetchone()[0]
            if count >= _MAX_SCHEDULES:
                raise WorkspaceError("schedule_limit", 409)
            db.execute(
                "INSERT INTO schedules VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    principal.tenant_id,
                    principal.subject,
                    name,
                    prompt,
                    model,
                    kind,
                    run_at,
                    time_of_day,
                    weekdays,
                    day_of_month,
                    interval,
                    int(enabled),
                    next_run,
                    None,
                    None,
                    stamp,
                    stamp,
                ),
            )
            row = self._row(db, principal, key)
        return self._view(row)

    def update(
        self, principal: TenantPrincipal, schedule_id: str, changes: Mapping[str, Any]
    ) -> ScheduleView:
        now = self._now()
        with closing(self._open()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._sync(db, principal, schedule_id)
            row = self._row(db, principal, schedule_id)
            trigger = self._trigger(row)
            trigger_changed = False
            if "trigger" in changes:
                value = changes["trigger"]
                if value is None:
                    raise WorkspaceError("invalid_schedule", 422)
                trigger = (
                    value
                    if isinstance(value, ScheduleTrigger)
                    else ScheduleTrigger.model_validate(value)
                )
                trigger_changed = True

            def required(key: str) -> str:
                value = changes.get(key)
                if not isinstance(value, str) or not value.strip():
                    raise WorkspaceError("invalid_schedule", 422)
                return value.strip()

            name = required("name") if "name" in changes else row["name"]
            prompt = required("prompt") if "prompt" in changes else row["prompt"]
            model = row["model"] if "model" not in changes else changes["model"]

            enabled = bool(row["enabled"])
            if "enabled" in changes:
                value = changes["enabled"]
                if type(value) is not bool:
                    raise WorkspaceError("invalid_schedule", 422)
                enabled = value

            if not enabled:
                next_run = None
            elif trigger_changed or enabled != bool(row["enabled"]) or row["next_run_at"] is None:
                next_run = _stamp(self._first_run(trigger, now))
            else:
                next_run = row["next_run_at"]

            kind, run_at, time_of_day, weekdays, day_of_month, interval = self._columns(trigger)
            db.execute(
                "UPDATE schedules SET name=?, prompt=?, model=?, kind=?, run_at=?, "
                "time_of_day=?, weekdays=?, day_of_month=?, interval_minutes=?, enabled=?, "
                "next_run_at=?, updated_at=? WHERE id=?",
                (
                    name,
                    prompt,
                    model,
                    kind,
                    run_at,
                    time_of_day,
                    weekdays,
                    day_of_month,
                    interval,
                    int(enabled),
                    next_run,
                    _stamp(now),
                    schedule_id,
                ),
            )
            updated = self._row(db, principal, schedule_id)
        return self._view(updated)

    def delete(self, principal: TenantPrincipal, schedule_id: str) -> None:
        with closing(self._open()) as db, db:
            self._row(db, principal, schedule_id)
            db.execute(
                "DELETE FROM schedule_runs WHERE schedule_id=? AND tenant=? AND subject=?",
                (schedule_id, principal.tenant_id, principal.subject),
            )
            db.execute(
                "DELETE FROM schedules WHERE id=? AND tenant=? AND subject=?",
                (schedule_id, principal.tenant_id, principal.subject),
            )

    def runs(
        self, principal: TenantPrincipal, schedule_id: str, limit: int = 50
    ) -> list[ScheduleRunView]:
        with closing(self._open()) as db, db:
            self._row(db, principal, schedule_id)
            self._sync(db, principal, schedule_id)
            rows = db.execute(
                "SELECT * FROM schedule_runs WHERE schedule_id=? AND tenant=? AND subject=? "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (schedule_id, principal.tenant_id, principal.subject, min(limit, _MAX_RUNS)),
            ).fetchall()
        return [self._run_view(row) for row in rows]

    # ---- dispatch ----------------------------------------------------------

    def _dispatch(
        self,
        principal: TenantPrincipal,
        row: Mapping[str, Any] | sqlite3.Row,
        *,
        trigger: Literal["schedule", "manual"],
        scheduled_for: str | None,
        now: datetime,
    ) -> tuple[ScheduleRunView, WorkspaceError | None]:
        failure: WorkspaceError | None = None
        run_id = ""
        status: JobStatus = "failed"
        try:
            if self.runner is None:
                raise WorkspaceError("schedule_unavailable", 503)
            model = row["model"]
            job = self.runner.submit_task(
                principal, ChatRequest(input=str(row["prompt"]), model=model)
            )
            run_id, status = job.id, job.status
        except WorkspaceError as exc:
            failure = exc
        except Exception:
            logger.exception("Scheduled task %s could not be submitted", row["id"])
            failure = WorkspaceError("schedule_dispatch_failed", 409)
        created = _stamp(now)
        record = ScheduleRunView(
            id=uuid4().hex,
            schedule_id=row["id"],
            run_id=run_id,
            trigger=trigger,
            status=status,
            scheduled_for=scheduled_for,
            created_at=created,
        )
        with closing(self._open()) as db, db:
            db.execute(
                "INSERT INTO schedule_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record.id,
                    record.schedule_id,
                    principal.tenant_id,
                    principal.subject,
                    record.run_id,
                    record.trigger,
                    record.status,
                    record.scheduled_for,
                    record.created_at,
                ),
            )
            db.execute(
                "UPDATE schedules SET last_run_at=?, last_status=? WHERE id=?",
                (created, status, row["id"]),
            )
            keep = db.execute(
                "SELECT id FROM schedule_runs WHERE schedule_id=? ORDER BY created_at DESC, "
                "rowid DESC LIMIT -1 OFFSET ?",
                (row["id"], _MAX_RUNS),
            ).fetchall()
            for stale in keep:
                db.execute("DELETE FROM schedule_runs WHERE id=?", (stale["id"],))
        return record, failure

    async def run_now(
        self, principal: TenantPrincipal, schedule_id: str, *, now: datetime | None = None
    ) -> ScheduleRunView:
        moment = self._now() if now is None else now
        with closing(self._open()) as db, db:
            self._sync(db, principal, schedule_id)
            row = self._row(db, principal, schedule_id)
        record, failure = self._dispatch(
            principal, row, trigger="manual", scheduled_for=None, now=moment
        )
        if failure is not None:
            raise failure
        return record

    async def run_due(
        self, *, now: datetime | None = None, limit: int = 20
    ) -> list[ScheduleRunView]:
        moment = self._now() if now is None else now
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        moment = moment.astimezone(timezone.utc)
        stamp = _stamp(moment)
        with closing(self._open()) as db:
            due = db.execute(
                "SELECT * FROM schedules WHERE enabled=1 AND next_run_at IS NOT NULL "
                "AND next_run_at<=? ORDER BY next_run_at LIMIT ?",
                (stamp, limit),
            ).fetchall()
        dispatched: list[ScheduleRunView] = []
        for row in due:
            principal = (
                self.principal_for(row["tenant"], row["subject"])
                if self.principal_for is not None
                else None
            )
            if principal is None:
                continue
            claimed = self._claim_due(row["id"], row["next_run_at"], moment)
            if claimed is None:
                continue
            record, _ = self._dispatch(
                principal,
                claimed,
                trigger="schedule",
                scheduled_for=row["next_run_at"],
                now=moment,
            )
            dispatched.append(record)
        return dispatched

    def _claim_due(self, schedule_id: str, expected: str, moment: datetime) -> sqlite3.Row | None:
        with closing(self._open()) as db, db:
            # Look at the current trigger under the same write lock used to advance it.
            db.execute("BEGIN IMMEDIATE")
            row: sqlite3.Row | None = db.execute(
                "SELECT * FROM schedules WHERE id=? AND enabled=1 AND next_run_at=?",
                (schedule_id, expected),
            ).fetchone()
            if row is None:
                return None
            trigger = self._trigger(row)
            recurring = trigger.kind != "once"
            upcoming = _stamp(self._next(trigger, moment)) if recurring else None
            db.execute(
                "UPDATE schedules SET enabled=?, next_run_at=? WHERE id=?",
                (int(recurring), upcoming, schedule_id),
            )
            return row

    # ---- background loop ---------------------------------------------------

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="schedule-poller")

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_due()
            except Exception:
                logger.exception("Scheduled task tick failed")
            await asyncio.sleep(self.interval)

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
