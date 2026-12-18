from __future__ import annotations

import inspect
import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from ..agent import Agent, Handoff, Message, handoff
from ..contracts import NamedRegistry, RegistryAPI
from ..tools import FunctionTool
from .a2a_v1 import A2AClient, A2AProtocolError, A2AV1Agent, connect_a2a

if TYPE_CHECKING:
    from ..runner import RunResult
    from ..runtime import RunInvocation, RunNext

__all__ = [
    "Agent",
    "Handoff",
    "handoff",
    "HandoffInputData",
    "default_handoff_history_mapper",
    "nest_handoff_history",
    "AgentSkill",
    "AgentCard",
    "A2ATask",
    "A2ATransport",
    "A2AAgent",
    "A2AClient",
    "A2AProtocolError",
    "A2AV1Agent",
    "connect_a2a",
    "A2ARegistry",
    "A2AToolProvider",
    "HandoffPlugin",
]


@dataclass(slots=True)
class HandoffInputData:
    input_history: Any
    pre_handoff_items: tuple = ()
    new_items: tuple = ()


async def default_handoff_history_mapper(data: HandoffInputData):
    return list(data.pre_handoff_items) + list(data.new_items)


async def nest_handoff_history(data: HandoffInputData):
    return await default_handoff_history_mapper(data)


@dataclass(slots=True)
class AgentSkill:
    id: str
    name: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)


@dataclass(slots=True)
class AgentCard:
    name: str
    url: str
    description: str = ""
    version: str = "1.0.0"
    skills: list[AgentSkill] = field(default_factory=list)
    capabilities: dict[str, Any] = field(default_factory=dict)
    default_input_modes: list[str] = field(default_factory=lambda: ["text/plain"])
    default_output_modes: list[str] = field(default_factory=lambda: ["text/plain"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "description": self.description,
            "version": self.version,
            "skills": [vars_skill(skill) for skill in self.skills],
            "capabilities": self.capabilities,
            "defaultInputModes": self.default_input_modes,
            "defaultOutputModes": self.default_output_modes,
        }


@dataclass(slots=True)
class A2ATask:
    id: str
    context_id: str
    status: str
    message: dict[str, Any]
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    error: dict[str, Any] | None = None


class A2ATransport(Protocol):
    async def send(self, agent_url: str, payload: dict[str, Any]) -> dict[str, Any]: ...


def vars_skill(skill: AgentSkill) -> dict[str, Any]:
    return {
        "id": skill.id,
        "name": skill.name,
        "description": skill.description,
        "tags": skill.tags,
        "examples": skill.examples,
    }


class A2AAgent:
    """A remote agent client; the transport owns network and authentication policy."""

    def __init__(
        self, name: str, url: str, transport: A2ATransport, *, card: AgentCard | None = None
    ):
        if not name.strip() or not url.strip() or not callable(getattr(transport, "send", None)):
            raise ValueError("A2A agent requires a name, URL and transport.send()")
        self.name, self.url, self.transport = name, url, transport
        self.card = card or AgentCard(name=name, url=url)

    def to_function_tool(self) -> FunctionTool:
        return A2AToolProvider(A2ARegistry().register(self)).tool(self.name)

    async def invoke(
        self,
        message: Any,
        *,
        context_id: str | None = None,
        task_id: str | None = None,
        method: str = "message/send",
        context: Any = None,
    ) -> dict[str, Any]:
        del context
        if isinstance(message, Message):
            role, parts = (
                ("user" if message.role == "user" else "agent"),
                [{"kind": "text", "text": str(message.content)}],
            )
        elif isinstance(message, str):
            role, parts = "user", [{"kind": "text", "text": message}]
        elif isinstance(message, dict):
            role, parts = message.get("role", "user"), message.get("parts", [])
            if not isinstance(parts, list):
                raise TypeError("A2A message parts must be a list")
        else:
            raise TypeError("message must be str, Message, or A2A message object")
        payload = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
            "params": {
                "message": {
                    "messageId": str(uuid.uuid4()),
                    "role": role,
                    "parts": parts,
                    "contextId": context_id or str(uuid.uuid4()),
                    "taskId": task_id or str(uuid.uuid4()),
                }
            },
        }
        response = await self.transport.send(self.url, payload)
        if not isinstance(response, dict):
            raise TypeError("A2A transport must return a dictionary")
        if "error" in response:
            raise RuntimeError(f"A2A request failed: {response['error']}")
        return response.get("result", response)


class A2ARegistry(NamedRegistry[A2AAgent | A2AV1Agent]):
    kind = "A2A agent"

    @property
    def agents(self) -> dict[str, A2AAgent | A2AV1Agent]:
        return self._entries

    def _validate(self, name, value):
        if not isinstance(value, A2AAgent | A2AV1Agent):
            raise TypeError("Expected A2AAgent")
        super()._validate(name, value)

    def register(self, agent: A2AAgent | A2AV1Agent) -> A2ARegistry:
        self.add(getattr(agent, "name", ""), agent)
        return self

    def as_function_tools(self):
        return A2AToolProvider(self).as_function_tools()


class A2AToolProvider:
    """Expose registered remote agents as approval-aware function tools."""

    def __init__(
        self,
        registry: RegistryAPI[A2AAgent | A2AV1Agent],
        *,
        needs_approval: bool | Callable[..., Any] = False,
        permissions: Iterable[str] = (),
        context_id: Any = None,
    ):
        self.registry = registry
        self.needs_approval = needs_approval
        self.permissions = frozenset(permissions)
        self.context_id = context_id

    def tool(self, name: str) -> FunctionTool:
        target = self.registry.get(name)

        async def invoke(message: str) -> str:
            context_id = self.context_id
            if callable(context_id):
                context_id = context_id(message)
                if inspect.isawaitable(context_id):
                    context_id = await context_id
            result = await target.invoke(message, context_id=context_id)
            return json.dumps(result, ensure_ascii=False)

        return FunctionTool(
            name,
            invoke,
            target.card.description or f"Invoke remote agent {name}",
            needs_approval=self.needs_approval,
            permissions=self.permissions,
        )

    def as_function_tools(self) -> list[FunctionTool]:
        return [self.tool(name) for name in self.registry.names()]


@dataclass(frozen=True, slots=True)
class HandoffPlugin:
    """Resolve declared local links by name on demand, without mutating the graph."""

    registry: Any
    name: str = "handoffs"

    def __post_init__(self):
        if not callable(getattr(self.registry, "get", None)):
            raise TypeError("Handoff registry requires get(name)")

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        request.options.setdefault("handoff_registry", self.registry)
        return await call_next(request)


async def resolve_handoff(source: Agent, name: str, registry: Any) -> Agent:
    for link in source.handoffs:
        target = link.agent
        if isinstance(target, str):
            if target != name or registry is None:
                continue
            target = registry.get(name)
            if inspect.isawaitable(target):
                target = await target
            if target is None:
                break
            if not isinstance(target, Agent):
                raise TypeError("Handoff registry must resolve local Agents")
            return target
        if target.name == name:
            return target
    raise ValueError(f"Unknown handoff target {name}")
