from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints


class TitleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class BranchRequest(TitleRequest):
    version: int = Field(ge=0)
    before_message: int | None = Field(default=None, ge=0)


class ProjectView(BaseModel):
    id: str
    title: str


class SessionView(BaseModel):
    id: str
    project_id: str
    title: str
    version: int


class SessionHistory(SessionView):
    history: list[HistoryMessage]


class HistoryMessage(BaseModel):
    role: str
    content: JsonValue
    name: str | None
    tool_call_id: str | None
    metadata: dict[str, JsonValue]


class SessionVersion(BaseModel):
    version: int
    run_id: str | None


class StepView(BaseModel):
    turn: int
    agent: str
