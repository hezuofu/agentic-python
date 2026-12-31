"""Provider-neutral model protocol and model routing."""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol, cast

if TYPE_CHECKING:
    from .agent import Agent, Message, ModelResponse


def _bind_agent_types(agent: type, message: type, response: type) -> None:
    """Expose protocol annotation types after agent.py finishes defining them."""
    globals().update(Agent=agent, Message=message, ModelResponse=response)


class Model(Protocol):
    async def generate(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> ModelResponse: ...


class ModelRouter:
    def __init__(self, default=None, *, provider=None, default_route: str | None = None):
        self.provider = provider
        self.default_route = default_route
        self.default = default
        self.routes: dict[str, Any] = {}

    def register(self, key, model):
        self.routes[key] = model
        return self

    async def _close_with(self, scope: Any) -> None:
        """Let the runtime close the complete routing graph with shared deduplication."""
        await scope.close(self.provider)
        await scope.close(self.default)
        for model in tuple(self.routes.values()):
            await scope.close(model)

    def resolve(self, agent, context=None):
        if callable(getattr(agent, "router", None)):
            return agent.router(agent, context)
        key = agent.metadata.get("model_route")
        if key in self.routes:
            return self.routes[key]
        if self.provider is not None:
            return self.provider.get_model(key if key is not None else self.default_route)
        return self.default if self.default is not None else agent.model

    @staticmethod
    async def validate_model(model: Any, agent: Agent) -> Model:
        if inspect.isawaitable(model):
            model = await model
        if model is None:
            raise ValueError(f"No model resolved for agent {agent.name}")
        if not callable(getattr(model, "generate", None)):
            raise TypeError(f"Invalid model for agent {agent.name}: expected generate()")
        return cast(Model, model)
