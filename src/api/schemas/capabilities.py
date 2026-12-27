"""Schemas for the application-layer capability screens.

These views expose engine state (long-term memory, skills, MCP tools and
agents) to the web client without changing the runtime contracts.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints


class CapabilityModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


_Key = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
_Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class MemoryInput(CapabilityModel):
    key: _Key
    value: JsonValue
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class MemoryView(CapabilityModel):
    key: str
    value: JsonValue
    metadata: dict[str, JsonValue]


class SkillView(CapabilityModel):
    name: str
    description: str
    version: str | None = None
    author: str | None = None
    source: str = "builtin"
    plugin_id: str | None = None
    enabled: bool = True


class SkillDetailView(SkillView):
    content: str


class SkillToggle(CapabilityModel):
    enabled: bool


class ConnectorToolView(CapabilityModel):
    name: str
    description: str
    input_schema: dict[str, JsonValue] | None = None
    annotations: dict[str, JsonValue] | None = None
    callable: bool = False


class ConnectorServerView(CapabilityModel):
    id: str
    name: str
    description: str
    transport: str
    url: str | None = None
    status: str
    error: str | None = None
    enabled: bool
    read_only: bool
    builtin: bool
    source: str
    plugin_id: str | None = None
    has_auth: bool = False
    header_names: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    timeout_ms: int | None = None
    tools: list[ConnectorToolView] = Field(default_factory=list)


class ConnectorServerInput(CapabilityModel):
    name: _Key
    description: str = ""
    url: str
    headers: dict[str, str] | None = None
    allowed_tools: list[str] | None = None
    timeout_ms: int | None = None
    enabled: bool = True


class ConnectorServerUpdate(CapabilityModel):
    name: _Key | None = None
    description: str | None = None
    url: str | None = None
    headers: dict[str, str] | None = None
    allowed_tools: list[str] | None = None
    timeout_ms: int | None = None
    enabled: bool | None = None


class PluginView(CapabilityModel):
    id: str
    name: str
    description: str
    version: str | None = None
    enabled: bool
    error: str | None = None
    skills: list[str]
    connectors: list[str]


class PluginToggle(CapabilityModel):
    enabled: bool


class ConnectorView(CapabilityModel):
    name: str
    description: str
    input_schema: dict[str, JsonValue] | None = None
    annotations: dict[str, JsonValue] | None = None
    callable: bool = False


class ConnectorCall(CapabilityModel):
    arguments: dict[str, JsonValue]


class AgentTaskInput(CapabilityModel):
    key: _Key
    agent: str
    task: _Title
    depends_on: list[str] = Field(default_factory=list)


class OrchestrateRequest(CapabilityModel):
    tasks: list[AgentTaskInput] = Field(min_length=1, max_length=64)
    max_concurrency: int = Field(default=4, ge=1, le=32)


class AgentOutcomeView(CapabilityModel):
    status: str
    output: JsonValue = None
    error_type: str | None = None
    blocked_by: list[str] = Field(default_factory=list)


class OrchestrateResult(CapabilityModel):
    outcomes: dict[str, AgentOutcomeView]


class AgentView(CapabilityModel):
    name: str
    description: str
    tools: list[str]


class ModelView(CapabilityModel):
    name: str
    default: bool
