from typing import Literal

from pydantic import BaseModel

from .chat import ChatError, ChatResult

JobStatus = Literal["queued", "running", "paused", "completed", "failed", "cancelled"]
JobResult = ChatResult | ChatError


class TaskView(BaseModel):
    run_id: str
    status: JobStatus
    revision: int
    result: JobResult | None
    session_id: str | None = None
