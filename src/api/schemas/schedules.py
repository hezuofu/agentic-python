from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing_extensions import Self

from api.schemas.tasks import JobStatus

ScheduleKind = Literal["once", "interval", "daily", "weekly", "monthly"]
_TIME = r"^([01]\d|2[0-3]):[0-5]\d$"
_ModelName = Annotated[
    str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
]


class ScheduleTrigger(BaseModel):
    """When a scheduled task runs.

    Wall-clock fields (``time_of_day``, ``weekdays``, ``day_of_month``) are
    interpreted in the server's configured schedule timezone. A naive ``run_at`` is read in
    that timezone too; an offset-aware value keeps its instant.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: ScheduleKind
    run_at: datetime | None = None
    time_of_day: str | None = Field(default=None, pattern=_TIME)
    weekdays: list[int] | None = None
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    interval_minutes: int | None = Field(default=None, ge=1, le=10_080)

    @field_validator("run_at", mode="before")
    @classmethod
    def parse_run_at(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value)
            except ValueError:
                raise ValueError("run_at must be an ISO 8601 datetime") from None
        return value

    @field_validator("weekdays")
    @classmethod
    def clean_weekdays(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        if not value or any(day < 0 or day > 6 for day in value):
            raise ValueError("weekdays must list unique values between 0 (Monday) and 6")
        return sorted(set(value))

    @model_validator(mode="after")
    def only_kind_fields(self) -> Self:
        fields = {
            "run_at": self.run_at,
            "time_of_day": self.time_of_day,
            "weekdays": self.weekdays,
            "day_of_month": self.day_of_month,
            "interval_minutes": self.interval_minutes,
        }
        required = {
            "once": {"run_at"},
            "interval": {"interval_minutes"},
            "daily": {"time_of_day"},
            "weekly": {"time_of_day", "weekdays"},
            "monthly": {"time_of_day", "day_of_month"},
        }[self.kind]
        missing = [name for name in required if fields[name] is None]
        if missing:
            raise ValueError(f"{self.kind} schedules require {', '.join(sorted(missing))}")
        extra = [
            name for name, value in fields.items() if name not in required and value is not None
        ]
        if extra:
            raise ValueError(f"{self.kind} schedules do not accept {', '.join(sorted(extra))}")
        return self


class ScheduleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=100)
    prompt: str = Field(min_length=1, max_length=16_000)
    model: _ModelName | None = None
    trigger: ScheduleTrigger
    enabled: bool = True

    @field_validator("name", "prompt")
    @classmethod
    def stripped(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("must not be blank")
        return text


class ScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str | None = Field(default=None, min_length=1, max_length=100)
    prompt: str | None = Field(default=None, min_length=1, max_length=16_000)
    model: _ModelName | None = None
    trigger: ScheduleTrigger | None = None
    enabled: bool | None = None

    @field_validator("name", "prompt")
    @classmethod
    def stripped(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            raise ValueError("must not be blank")
        return text


class ScheduleView(BaseModel):
    id: str
    name: str
    prompt: str
    model: str | None = None
    trigger: ScheduleTrigger
    enabled: bool
    next_run_at: str | None = None
    last_run_at: str | None = None
    last_status: JobStatus | None = None
    created_at: str
    updated_at: str


class ScheduleRunView(BaseModel):
    id: str
    schedule_id: str
    run_id: str
    trigger: Literal["schedule", "manual"]
    status: JobStatus
    scheduled_for: str | None = None
    created_at: str


class ScheduleDetail(ScheduleView):
    runs: list[ScheduleRunView] = Field(default_factory=list)
