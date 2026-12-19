from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationInfo, field_validator

from .artifacts import ArtifactView
from .planning import Plan


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input: str = Field(min_length=1, max_length=16_000)
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    mode: Literal["execute", "plan_only"] = "execute"
    plan: Plan | None = None

    def run_input(self) -> str:
        if self.plan is None:
            return self.input
        return json.dumps({"request": self.input, "approved_plan": self.plan.model_dump()})

    @field_validator("input")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("input must not be blank")
        return value

    @field_validator("plan")
    @classmethod
    def execution_plan(cls, plan: Plan | None, info: ValidationInfo) -> Plan | None:
        if plan is not None and info.data.get("mode") == "plan_only":
            raise ValueError("An edited plan is accepted in execute mode")
        return plan


class ChatResult(BaseModel):
    run_id: str
    output: JsonValue
    usage: dict[str, int]
    context: dict[str, int | bool] | None = None
    estimated_cost_usd: float | None = None
    artifacts: list[ArtifactView] | None = None


class ChatError(BaseModel):
    code: str
    run_id: str | None = None
