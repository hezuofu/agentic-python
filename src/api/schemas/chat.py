from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator
from typing_extensions import Self

from .artifacts import ArtifactView
from .planning import Plan


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    input: str | None = Field(default=None, min_length=1, max_length=16_000)
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    mode: Literal["execute", "plan_only", "continue"] = "execute"
    plan: Plan | None = None
    model: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$"
    )

    def run_input(self) -> str | None:
        if self.plan is None:
            return self.input
        return json.dumps({"request": self.input, "approved_plan": self.plan.model_dump()})

    @field_validator("input")
    @classmethod
    def nonblank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("input must not be blank")
        return value

    @model_validator(mode="after")
    def execution_request(self) -> Self:
        if self.mode == "continue":
            if self.session_id is None or self.input is not None or self.plan is not None:
                raise ValueError("Continuation requires a session ID and no input or plan")
        elif self.input is None:
            raise ValueError("Input is required")
        if self.plan is not None and self.mode != "execute":
            raise ValueError("An edited plan is accepted in execute mode")
        return self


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
