from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_Step = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    steps: list[_Step] = Field(min_length=1, max_length=20)
