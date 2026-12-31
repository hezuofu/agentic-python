from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Awaitable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Protocol

from ..agent import Message, ModelResponse, ModelTextDelta
from ..contracts import Registry
from ..model import Model, ModelRouter
from ..util import _alias_modules
from .anthropic import AnthropicMessagesModel
from .cache import CachedModel
from .circuit_breaker import CircuitBreakerModel, ModelCircuitOpen
from .concurrency import ConcurrencyLimitedModel, ModelCapacityExceeded
from .fallback import FallbackModel, ModelEndpointError
from .http import ChatCompletionsHTTPModel, ChatCompletionsModel
from .output_schema import StructuredOutputModel
from .responses import ResponsesHTTPModel, ResponsesModel
from .spec import (
    PROVIDER_PARAMS,
    ModelAdapterFactory,
    ModelAdapterRegistry,
    ModelSpec,
    ProviderKind,
    SpecProvider,
    capabilities_for,
    register_model_adapter,
    spec_from_mapping,
)

if TYPE_CHECKING:
    from ..result import RunResult
    from ..runtime import RunInvocation, RunNext
    from ..testing.doubles import ScriptedModel as ScriptedModel

__all__ = [
    "Model",
    "CachedModel",
    "CircuitBreakerModel",
    "ConcurrencyLimitedModel",
    "ModelCapacityExceeded",
    "ModelCircuitOpen",
    "FallbackModel",
    "ModelEndpointError",
    "ModelResponse",
    "StreamingModel",
    "ModelProvider",
    "ModelTracing",
    "ModelCapabilities",
    "ModelSettings",
    "ModelRegistry",
    "ModelPlugin",
    "ModelResolver",
    "ModelRouter",
    "CallableModel",
    "ScriptedModel",
    "ChatCompletionsModel",
    "ChatCompletionsHTTPModel",
    "AnthropicMessagesModel",
    "ResponsesModel",
    "ResponsesHTTPModel",
    "ModelSpec",
    "ModelAdapterFactory",
    "ModelAdapterRegistry",
    "ProviderKind",
    "SpecProvider",
    "PROVIDER_PARAMS",
    "capabilities_for",
    "register_model_adapter",
    "spec_from_mapping",
    "StructuredOutputModel",
]


def __getattr__(name: str) -> Any:
    if name == "ScriptedModel":
        from ..testing.doubles import ScriptedModel

        return ScriptedModel
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class ModelTracing(Enum):
    DISABLED = 0
    ENABLED = 1
    ENABLED_WITHOUT_DATA = 2


class StreamingModel(Model, Protocol):
    """Yield text deltas followed by exactly one complete response per model turn."""

    def stream(
        self,
        messages: Sequence[Message],
        tools: Sequence[dict[str, Any]] = (),
        *,
        system: str | None = None,
    ) -> AsyncIterator[ModelTextDelta | ModelResponse]: ...


class ModelResolver(Protocol):
    def get_model(self, model_name: str | None) -> Model | Awaitable[Model]: ...


class ModelProvider(ModelResolver, Protocol):
    async def aclose(self) -> None: ...


@dataclass(slots=True)
class ModelCapabilities:
    streaming: bool = False
    tools: bool = True
    vision: bool = False
    audio: bool = False
    realtime: bool = False
    json_schema: bool = False


@dataclass(slots=True)
class ModelSettings:
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    timeout: float | None = None
    metadata: dict[str, Any] | None = None


class CallableModel:
    def __init__(self, fn):
        self.fn = fn

    async def generate(self, messages, tools=(), *, system=None):
        result = self.fn(messages, tools, system=system)
        return await result if inspect.isawaitable(result) else result


class ModelRegistry(Registry[Model]):
    kind = "model"

    def _validate(self, name, value):
        super()._validate(name, value)
        if not callable(getattr(value, "generate", None)):
            raise TypeError("Model requires generate()")

    def register(self, name: str, model: Model):
        self.add(name, model)
        return model

    def get(self, name: str) -> Model:
        try:
            return super().get(name)
        except KeyError:
            raise LookupError(f"unknown model: {name}") from None

    def get_model(self, model_name: str | None) -> Model:
        if model_name is None:
            raise LookupError("ModelRegistry requires a model_route or default_route")
        return self.get(model_name)


@dataclass(frozen=True, slots=True)
class ModelPlugin:
    """Resolve models per turn from a caller-owned registry or provider."""

    provider: ModelResolver
    default_route: str | None = None
    name: str = "models"

    def __post_init__(self) -> None:
        if not callable(getattr(self.provider, "get_model", None)):
            raise TypeError("Model provider requires get_model()")

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        options = request.options
        if options.get("model_router") is None and options.get("model") is None:
            options["model_router"] = ModelRouter(
                provider=self.provider, default_route=self.default_route
            )
        return await call_next(request)


# Keep old import paths without separate forwarding modules.
_alias_modules(__name__, "interface", "registry")
