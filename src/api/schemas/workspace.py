from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator
from typing_extensions import Self


class TitleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class SessionPatch(BaseModel):
    """Either field may be sent alone; at least one must be present."""

    model_config = ConfigDict(extra="forbid", strict=True)
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    archived: bool | None = None

    @model_validator(mode="after")
    def not_empty(self) -> Self:
        if self.title is None and self.archived is None:
            raise ValueError("At least one of title or archived is required")
        return self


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
    updated_at: float
    archived: bool


class SessionSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


class SessionSearchHit(SessionView):
    project_title: str
    message_index: int | None = None
    excerpt: str | None = None


class SessionSearchPage(BaseModel):
    items: list[SessionSearchHit]
    next_offset: int | None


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
