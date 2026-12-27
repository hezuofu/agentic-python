import asyncio
import time
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest

from agentic import Agent, AgentRuntime, Message, ModelResponse
from agentic.tenancy import TenantPrincipal
from api.schemas.schedules import ScheduleRunView, ScheduleTrigger
from api.services.schedules import ScheduleService
from api.services.workspace import WorkspaceError

pytest.importorskip("fastapi")
httpx = pytest.importorskip("httpx")

PRINCIPAL = TenantPrincipal("tenant", "owner", {"chat": frozenset()}, True)
OTHER = TenantPrincipal("tenant", "other", {"chat": frozenset()}, True)
TZ8 = timezone(timedelta(hours=8))


class _Model:
    async def generate(self, messages, tools, *, system):
        last = next((item.content for item in reversed(messages) if isinstance(item, Message)), "")
        return ModelResponse(text=f"echo: {last}")

    async def stream(self, messages, tools, *, system):
        yield await self.generate(messages, tools, system=system)


class Clock:
    def __init__(self, moment: datetime) -> None:
        self.now = moment

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


def _service(tmp_path, *, clock, tz=timezone.utc, autostart=False):
    return ScheduleService(
        tmp_path / "schedules.db",
        clock=clock,
        tz=tz,
        autostart=autostart,
        principal_for=lambda tenant, subject: (
            PRINCIPAL if (tenant, subject) == (PRINCIPAL.tenant_id, PRINCIPAL.subject) else None
        ),
    )


def _app(tmp_path, service):
    from api.main import create_app

    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=_Model())),
        authenticate={"owner": PRINCIPAL, "other": OTHER}.get,
        schedule_service=service,
    )
    return app


def _client(app, token="owner"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://local",
        headers={"Authorization": f"Bearer {token}"},
    )


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


@pytest.mark.parametrize(
    ("now_local", "trigger", "expected_utc"),
    [
        (
            datetime(2026, 12, 28, 8, 30, tzinfo=TZ8),
            {"kind": "daily", "time_of_day": "09:00"},
            datetime(2026, 12, 28, 1, 0, tzinfo=timezone.utc),
        ),
        (
            datetime(2026, 12, 28, 9, 0, tzinfo=TZ8),
            {"kind": "daily", "time_of_day": "09:00"},
            datetime(2026, 12, 29, 1, 0, tzinfo=timezone.utc),
        ),
        (
            datetime(2026, 12, 29, 12, 0, tzinfo=TZ8),
            {"kind": "weekly", "time_of_day": "10:00", "weekdays": [0, 2, 4]},
            datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc),
        ),
        (
            datetime(2026, 1, 26, 9, 30, tzinfo=TZ8),
            {"kind": "weekly", "time_of_day": "09:00", "weekdays": [0]},
            datetime(2026, 2, 2, 1, 0, tzinfo=timezone.utc),
        ),
        (
            datetime(2027, 1, 31, 10, 0, tzinfo=TZ8),
            {"kind": "monthly", "time_of_day": "09:00", "day_of_month": 31},
            datetime(2027, 2, 28, 1, 0, tzinfo=timezone.utc),
        ),
        (
            datetime(2026, 12, 28, 9, 0, tzinfo=TZ8),
            {"kind": "interval", "interval_minutes": 90},
            datetime(2026, 12, 28, 2, 30, tzinfo=timezone.utc),
        ),
        (
            datetime(2026, 12, 28, 8, 0, tzinfo=TZ8),
            {"kind": "once", "run_at": "2026-12-28T09:30"},
            datetime(2026, 12, 28, 1, 30, tzinfo=timezone.utc),
        ),
    ],
)
def test_trigger_occurrences(tmp_path, now_local, trigger, expected_utc):
    clock = Clock(now_local.astimezone(timezone.utc))
    service = _service(tmp_path, clock=clock, tz=TZ8)
    parsed = ScheduleTrigger.model_validate(trigger)
    assert service._next(parsed, now_local.astimezone(timezone.utc)) == expected_utc


def test_timezone_config_and_dst_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTIC_SCHEDULE_TIMEZONE", "America/New_York")
    service = ScheduleService(tmp_path / "schedules.db", autostart=False)

    def next_run(base, kind="daily", **fields):
        return service._next(ScheduleTrigger(kind=kind, **fields), datetime.fromisoformat(base))

    # The skipped 02:30 does not shift the daily wall-clock time to 03:30.
    assert _iso(next_run("2026-03-08T06:00:00+00:00", time_of_day="02:30")) == (
        "2026-03-09T06:30:00+00:00"
    )
    assert _iso(
        next_run("2026-03-08T06:00:00+00:00", "weekly", weekdays=[6], time_of_day="02:30")
    ) == ("2026-03-15T06:30:00+00:00")
    assert _iso(
        next_run("2026-03-08T06:00:00+00:00", "monthly", day_of_month=8, time_of_day="02:30")
    ) == ("2026-04-08T06:30:00+00:00")
    assert _iso(next_run("2026-11-01T05:00:00+00:00", time_of_day="01:30")) == (
        "2026-11-01T05:30:00+00:00"
    )
    # Local time reads 01:00 again, but the earlier 01:30 occurrence has passed.
    assert _iso(next_run("2026-11-01T06:00:00+00:00", time_of_day="01:30")) == (
        "2026-11-02T06:30:00+00:00"
    )
    with pytest.raises(WorkspaceError, match="invalid_schedule"):
        next_run("2026-03-08T06:00:00+00:00", "once", run_at="2026-03-08T02:30:00")
    assert _iso(
        next_run("2026-11-01T05:00:00+00:00", "once", run_at="2026-11-01T01:30:00-05:00")
    ) == ("2026-11-01T06:30:00+00:00")
    monkeypatch.setenv("AGENTIC_SCHEDULE_TIMEZONE", "Unknown/Zone")
    with pytest.raises(ValueError, match="AGENTIC_SCHEDULE_TIMEZONE"):
        ScheduleService(tmp_path / "schedules.db", autostart=False)


@pytest.mark.parametrize("kind", ["once", "interval"])
async def test_two_pollers_dispatch_each_due_occurrence_only_once(tmp_path, kind):
    start = datetime(2026, 12, 28, 8, 30, tzinfo=timezone.utc)
    due = start + timedelta(minutes=1)
    barrier = Barrier(2, timeout=5)

    def principal_for(tenant, subject):
        # Force both threads to have selected the same unclaimed occurrence.
        barrier.wait()
        return PRINCIPAL

    class Poller(ScheduleService):
        def _dispatch(self, principal, row, *, trigger, scheduled_for, now):
            persisted = self.get(principal, row["id"])
            assert persisted.next_run_at != scheduled_for
            return ScheduleRunView(
                id="dispatch",
                schedule_id=row["id"],
                run_id="job",
                trigger=trigger,
                status="queued",
                scheduled_for=scheduled_for,
                created_at=_iso(now),
            ), None

    a, b = [
        Poller(
            tmp_path / "schedules.db",
            clock=Clock(start),
            tz=timezone.utc,
            principal_for=principal_for,
        )
        for _ in range(2)
    ]
    trigger = (
        ScheduleTrigger(kind="once", run_at=due)
        if kind == "once"
        else ScheduleTrigger(kind="interval", interval_minutes=1)
    )
    schedule = a.create(PRINCIPAL, name="test", prompt="hi", trigger=trigger)

    def poll(service):
        return asyncio.run(service.run_due(now=due))

    results = await asyncio.gather(asyncio.to_thread(poll, a), asyncio.to_thread(poll, b))
    records = [record for group in results for record in group]
    assert [record.scheduled_for for record in records] == [_iso(due)]
    persisted = a.get(PRINCIPAL, schedule.id)
    assert persisted.enabled == (kind == "interval")
    assert persisted.next_run_at == (
        _iso(due + timedelta(minutes=1)) if kind == "interval" else None
    )


async def test_schedules_use_shared_http_admission(tmp_path):
    from api.limits import ChatLimits
    from api.main import create_app

    service = _service(tmp_path, clock=Clock(datetime(2026, 12, 28, tzinfo=timezone.utc)))
    with pytest.raises(ValueError, match="Scheduled tasks require authentication"):
        create_app(schedule_service=service)
    app = create_app(
        lambda: AgentRuntime(Agent("chat", model=_Model())),
        authenticate={"owner": PRINCIPAL}.get,
        schedule_service=service,
        limits=ChatLimits(max_body_bytes=256, max_in_flight=1, body_timeout=0.2),
    )
    async with _client(app) as http:
        path = "/v1/schedules"
        payload = {
            "name": "test",
            "prompt": "hi",
            "trigger": {"kind": "interval", "interval_minutes": 1},
        }
        assert (await http.post(path, json={**payload, "prompt": "x" * 256})).json() == {
            "code": "body_too_large"
        }
        started = asyncio.Event()

        async def slow_body():
            started.set()
            yield b'{"name":'
            await asyncio.Future()

        pending = asyncio.create_task(http.post(path, content=slow_body()))
        await started.wait()
        assert (await http.get(path)).status_code == 503
        assert (await pending).json() == {"code": "body_timeout"}
        assert (await http.post(path, json=payload)).status_code == 201


def test_trigger_validation_rejects_bad_shapes():
    from api.schemas.schedules import ScheduleTrigger

    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate({"kind": "daily"})
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate({"kind": "daily", "time_of_day": "9:00"})
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate({"kind": "daily", "time_of_day": "09:00", "weekdays": [1]})
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate({"kind": "weekly", "time_of_day": "09:00", "weekdays": []})
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate({"kind": "weekly", "time_of_day": "09:00", "weekdays": [7]})
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate(
            {"kind": "monthly", "time_of_day": "09:00", "day_of_month": 32}
        )
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate({"kind": "interval", "interval_minutes": 0})
    with pytest.raises(ValueError):
        ScheduleTrigger.model_validate(
            {"kind": "interval", "interval_minutes": 5, "time_of_day": "09:00"}
        )
    ordered = ScheduleTrigger.model_validate(
        {"kind": "weekly", "time_of_day": "09:00", "weekdays": [4, 0, 4, 2]}
    )
    assert ordered.weekdays == [0, 2, 4]


@pytest.mark.asyncio
async def test_crud_filters_tenant_and_validates(tmp_path):
    now = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    clock = Clock(now)
    service = _service(tmp_path, clock=clock, tz=timezone.utc)
    app = _app(tmp_path, service)
    async with _client(app) as http:
        created = await http.post(
            "/v1/schedules",
            json={
                "name": " 早报整理 ",
                "prompt": "整理今天的早报",
                "trigger": {"kind": "daily", "time_of_day": "09:00"},
            },
        )
        assert created.status_code == 201, created.text
        schedule = created.json()
        assert schedule["name"] == "早报整理"
        assert schedule["enabled"] is True
        assert schedule["next_run_at"] == "2026-12-28T09:00:00+00:00"
        assert schedule["last_run_at"] is None and schedule["last_status"] is None
        schedule_id = schedule["id"]

        listed = await http.get("/v1/schedules")
        assert [item["id"] for item in listed.json()] == [schedule_id]

        detail = await http.get(f"/v1/schedules/{schedule_id}")
        assert detail.status_code == 200 and detail.json()["runs"] == []

        paused = await http.patch(f"/v1/schedules/{schedule_id}", json={"enabled": False})
        assert paused.json()["enabled"] is False
        assert paused.json()["next_run_at"] is None

        resumed = await http.patch(
            f"/v1/schedules/{schedule_id}",
            json={"enabled": True, "name": "晚报整理", "prompt": "整理晚报"},
        )
        body = resumed.json()
        assert body["enabled"] is True and body["name"] == "晚报整理"
        assert body["next_run_at"] == "2026-12-28T09:00:00+00:00"

        weekly = await http.patch(
            f"/v1/schedules/{schedule_id}",
            json={
                "trigger": {"kind": "weekly", "time_of_day": "10:00", "weekdays": [0, 4]},
                "model": "agnes-3.0-flash",
            },
        )
        body = weekly.json()
        assert body["trigger"]["kind"] == "weekly"
        assert body["trigger"]["weekdays"] == [0, 4]
        assert body["model"] == "agnes-3.0-flash"
        assert body["next_run_at"] == "2026-12-28T10:00:00+00:00"

        invalid = await http.post(
            "/v1/schedules",
            json={"name": "缺字段", "prompt": "x", "trigger": {"kind": "monthly"}},
        )
        assert invalid.status_code == 422
        blank = await http.post(
            "/v1/schedules",
            json={
                "name": "   ",
                "prompt": "x",
                "trigger": {"kind": "daily", "time_of_day": "09:00"},
            },
        )
        assert blank.status_code == 422
        past = await http.post(
            "/v1/schedules",
            json={
                "name": "过期",
                "prompt": "x",
                "trigger": {"kind": "once", "run_at": "2026-12-27T09:00"},
            },
        )
        assert past.status_code == 422 and past.json()["code"] == "schedule_in_past"

        async with _client(app, token="other") as other:
            assert (await other.get("/v1/schedules")).json() == []
            assert (await other.get(f"/v1/schedules/{schedule_id}")).status_code == 404
            assert (await other.post(f"/v1/schedules/{schedule_id}/run")).status_code == 404

        removed = await http.delete(f"/v1/schedules/{schedule_id}")
        assert removed.status_code == 204
        assert (await http.get(f"/v1/schedules/{schedule_id}")).status_code == 404


@pytest.mark.asyncio
async def test_manual_run_tracks_task_and_keeps_schedule(tmp_path):
    now = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    clock = Clock(now)
    service = _service(tmp_path, clock=clock, tz=timezone.utc)
    app = _app(tmp_path, service)
    async with _client(app) as http:
        schedule = (
            await http.post(
                "/v1/schedules",
                json={
                    "name": "手动验证",
                    "prompt": "检查服务状态",
                    "trigger": {"kind": "daily", "time_of_day": "09:00"},
                },
            )
        ).json()
        schedule_id = schedule["id"]

        triggered = await http.post(f"/v1/schedules/{schedule_id}/run")
        assert triggered.status_code == 202
        run = triggered.json()
        assert run["trigger"] == "manual"
        assert run["scheduled_for"] is None
        assert len(run["run_id"]) == 32

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            runs = (await http.get(f"/v1/schedules/{schedule_id}/runs")).json()
            assert runs[0]["run_id"] == run["run_id"]
            if runs[0]["status"] not in ("queued", "running"):
                break
            await asyncio.sleep(0.02)
        assert runs[0]["status"] == "completed"

        detail = (await http.get(f"/v1/schedules/{schedule_id}")).json()
        assert detail["last_status"] == "completed"
        assert detail["last_run_at"] == _iso(now)
        assert detail["next_run_at"] == "2026-12-28T09:00:00+00:00"
        assert detail["runs"][0]["status"] == "completed"

        task = (await http.get(f"/v1/tasks/{run['run_id']}")).json()
        assert task["status"] == "completed"
        assert task["result"]["output"] == "echo: 检查服务状态"


@pytest.mark.asyncio
async def test_due_schedule_fires_advances_and_skips_paused(tmp_path):
    start = datetime(2026, 12, 28, 8, 30, tzinfo=timezone.utc)
    clock = Clock(start)
    service = _service(tmp_path, clock=clock, tz=timezone.utc)
    app = _app(tmp_path, service)
    async with _client(app) as http:
        daily = (
            await http.post(
                "/v1/schedules",
                json={
                    "name": "每日任务",
                    "prompt": "生成日报",
                    "trigger": {"kind": "daily", "time_of_day": "09:00"},
                },
            )
        ).json()
        once = (
            await http.post(
                "/v1/schedules",
                json={
                    "name": "单次任务",
                    "prompt": "只跑一次",
                    "trigger": {"kind": "once", "run_at": "2026-12-28T08:45"},
                },
            )
        ).json()
        interval = (
            await http.post(
                "/v1/schedules",
                json={
                    "name": "间隔任务",
                    "prompt": "巡检",
                    "trigger": {"kind": "interval", "interval_minutes": 30},
                },
            )
        ).json()
        paused = (
            await http.post(
                "/v1/schedules",
                json={
                    "name": "暂停任务",
                    "prompt": "不要执行",
                    "trigger": {"kind": "daily", "time_of_day": "09:00"},
                    "enabled": False,
                },
            )
        ).json()

        assert await service.run_due() == []

        clock.now = datetime(2026, 12, 28, 9, 0, 30, tzinfo=timezone.utc)
        fired = await service.run_due()
        assert {item.schedule_id for item in fired} == {daily["id"], once["id"], interval["id"]}
        assert all(item.trigger == "schedule" for item in fired)
        after_interval = (await http.get(f"/v1/schedules/{interval['id']}")).json()
        assert after_interval["next_run_at"] == "2026-12-28T09:30:30+00:00"
        assert after_interval["runs"][0]["scheduled_for"] == "2026-12-28T09:00:00+00:00"

        after_daily = (await http.get(f"/v1/schedules/{daily['id']}")).json()
        assert after_daily["next_run_at"] == "2026-12-29T09:00:00+00:00"
        assert after_daily["last_status"] in ("queued", "running", "completed")
        assert after_daily["runs"][0]["scheduled_for"] == "2026-12-28T09:00:00+00:00"

        after_once = (await http.get(f"/v1/schedules/{once['id']}")).json()
        assert after_once["enabled"] is False
        assert after_once["next_run_at"] is None
        assert after_once["last_run_at"] == _iso(clock.now)

        assert (await service.run_due()) == []

        # A long outage collapses missed daily runs into one execution and
        # schedules the next run strictly in the future.
        clock.now = datetime(2027, 1, 3, 12, 0, tzinfo=timezone.utc)
        missed = await service.run_due()
        assert {item.schedule_id for item in missed} == {daily["id"], interval["id"]}
        after_miss = (await http.get(f"/v1/schedules/{daily['id']}")).json()
        assert after_miss["next_run_at"] == "2027-01-04T09:00:00+00:00"
        after_interval = (await http.get(f"/v1/schedules/{interval['id']}")).json()
        assert after_interval["next_run_at"] == "2027-01-03T12:30:00+00:00"
        assert after_interval["runs"][0]["scheduled_for"] == "2026-12-28T09:30:30+00:00"

        detail_paused = (await http.get(f"/v1/schedules/{paused['id']}")).json()
        assert detail_paused["runs"] == [] and detail_paused["last_run_at"] is None

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            runs = (await http.get(f"/v1/schedules/{daily['id']}/runs")).json()
            if all(item["status"] not in ("queued", "running") for item in runs):
                break
            await asyncio.sleep(0.02)
        assert all(item["status"] == "completed" for item in runs)


@pytest.mark.asyncio
async def test_schedule_survives_disabled_principal_and_limits(tmp_path):
    now = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    service = ScheduleService(
        tmp_path / "schedules.db",
        clock=lambda: now,
        tz=timezone.utc,
        autostart=False,
        principal_for=lambda tenant, subject: None,
    )
    app = _app(tmp_path, service)
    async with _client(app) as http:
        created = await http.post(
            "/v1/schedules",
            json={
                "name": "无人认领",
                "prompt": "x",
                "trigger": {"kind": "once", "run_at": "2026-12-28T01:00"},
            },
        )
        assert created.status_code == 201
        clock_service = service
        clock_service.clock = lambda: datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc)
        assert await service.run_due() == []
        detail = (await http.get(f"/v1/schedules/{created.json()['id']}")).json()
        assert detail["runs"] == [] and detail["enabled"] is True

        with pytest.raises(WorkspaceError) as excinfo:
            for index in range(101):
                service.create(
                    PRINCIPAL,
                    name=f"任务{index}",
                    prompt="x",
                    trigger=service._trigger(
                        {
                            "kind": "daily",
                            "time_of_day": "09:00",
                            "run_at": None,
                            "weekdays": None,
                            "day_of_month": None,
                            "interval_minutes": None,
                        }
                    ),
                )
        assert excinfo.value.code == "schedule_limit"
