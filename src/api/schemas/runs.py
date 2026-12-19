from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue

RunStatus = Literal["running", "paused", "completed", "failed", "cancelled"]


class RunView(BaseModel):
    run_id: str
    status: RunStatus
    approval_required: bool


class ApprovalView(BaseModel):
    run_id: str
    request_id: str
    tool_name: str
    arguments: dict[str, JsonValue]
    reason: str


class ApprovalSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(min_length=1, max_length=4096)
    approved: bool
    reason: str = Field(default="", max_length=2000)


class SteeringSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    input: str = Field(min_length=1, max_length=16_000)
