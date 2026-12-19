from pydantic import BaseModel


class RunEvent(BaseModel):
    run_id: str


class TextDeltaEvent(RunEvent):
    turn: int
    text: str


class AgentEvent(RunEvent):
    agent: str


class ToolOutputEvent(RunEvent):
    call_id: str


class ToolCallEvent(ToolOutputEvent):
    tool_name: str
