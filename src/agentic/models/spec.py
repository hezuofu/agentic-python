"""Governed model catalog: one spec per route, one adapter per protocol."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from .._resources import _ResourceScope
from ..model import Model
from .anthropic import AnthropicMessagesModel
from .http import ChatCompletionsModel
from .responses import ResponsesModel
from .wire import validate_base_url

__all__ = [
    "PROVIDER_PARAMS",
    "ModelAdapterFactory",
    "ModelAdapterRegistry",
    "ModelSpec",
    "ProviderKind",
    "SpecProvider",
    "register_model_adapter",
    "spec_from_mapping",
]

_ROUTE = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:/")


class ProviderKind(str, Enum):
    """Wire protocol a spec's model endpoint speaks."""

    CHAT_COMPLETIONS = "chat_completions"
    ANTHROPIC = "anthropic"
    RESPONSES = "responses"


PROVIDER_PARAMS: dict[str, frozenset[str]] = {
    ProviderKind.CHAT_COMPLETIONS.value: frozenset(
        {
            "temperature",
            "max_tokens",
            "timeout",
            "max_response_bytes",
            "extra_headers",
            "extra_body",
            "provider_name",
        }
    ),
    ProviderKind.ANTHROPIC.value: frozenset(
        {
            "temperature",
            "max_tokens",
            "timeout",
            "max_response_bytes",
            "extra_headers",
            "extra_body",
            "anthropic_version",
        }
    ),
    ProviderKind.RESPONSES.value: frozenset(
        {
            "temperature",
            "max_output_tokens",
            "timeout",
            "max_response_bytes",
            "extra_headers",
            "extra_body",
            "instructions",
        }
    ),
}


def validate_provider_params(provider: ProviderKind, params: Mapping[str, Any]) -> None:
    unknown = set(params) - PROVIDER_PARAMS[provider.value]
    if unknown:
        raise ValueError(f"params not supported by {provider.value}: {', '.join(sorted(unknown))}")
    for key, value in params.items():
        if key in {"max_tokens", "max_output_tokens", "max_response_bytes"}:
            optional = key == "max_output_tokens" or (
                key == "max_tokens" and provider is ProviderKind.CHAT_COMPLETIONS
            )
            valid = (optional and value is None) or (type(value) is int and 0 < value < sys.maxsize)
        elif key in {"timeout", "temperature"}:
            valid = (key == "temperature" and value is None) or (
                type(value) in (int, float)
                and -sys.maxsize < value < sys.maxsize
                and (key != "timeout" or value > 0)
            )
        elif key == "extra_headers":
            valid = value is None or (
                isinstance(value, dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
            )
        elif key == "extra_body":
            valid = value is None or isinstance(value, dict)
        else:
            valid = isinstance(value, str) or (key != "anthropic_version" and value is None)
        if not valid:
            raise ValueError(f"invalid value for {key}")


def capabilities_for(provider: str | ProviderKind) -> dict[str, bool]:
    """Return the protocol's default capability set for a provider."""
    return dict(_MODEL_ADAPTERS.resolve(provider).capabilities)


def _provider_name(provider: str | ProviderKind) -> str:
    return provider.value if isinstance(provider, ProviderKind) else str(provider)


class ModelAdapterFactory(Protocol):
    """Build and describe one model wire protocol."""

    @property
    def provider(self) -> str: ...

    @property
    def params(self) -> frozenset[str]: ...

    @property
    def capabilities(self) -> Mapping[str, bool]: ...

    def validate_params(self, params: Mapping[str, Any]) -> None: ...

    def build(self, spec: ModelSpec, api_key: str | None) -> Model: ...


class ModelAdapterRegistry:
    """Explicit registry of model protocol factories."""

    def __init__(self) -> None:
        self._factories: dict[str, ModelAdapterFactory] = {}

    def register(self, factory: ModelAdapterFactory) -> ModelAdapterFactory:
        name = _provider_name(factory.provider)
        if not name:
            raise ValueError("model adapter provider cannot be empty")
        if name in self._factories:
            raise ValueError(f"Duplicate model adapter: {name}")
        self._factories[name] = factory
        return factory

    def resolve(self, provider: str | ProviderKind) -> ModelAdapterFactory:
        name = _provider_name(provider)
        try:
            return self._factories[name]
        except KeyError:
            raise ValueError(f"unknown provider: {name}") from None


_MODEL_ADAPTERS = ModelAdapterRegistry()


def register_model_adapter(factory: ModelAdapterFactory) -> ModelAdapterFactory:
    """Register a process-wide protocol factory before constructing its specs."""
    return _MODEL_ADAPTERS.register(factory)


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """A named, governed route to one model endpoint.

    ``route`` is the only identifier a user or an API body may send; it is not
    derived from the provider model name, so operators can rename or re-point a
    route without breaking stored conversations.
    """

    route: str
    model: str
    base_url: str
    provider: ProviderKind | str = ProviderKind.CHAT_COMPLETIONS
    api_key: str | None = field(default=None, repr=False)
    api_key_env: str | None = None
    display_name: str | None = None
    description: str = ""
    capabilities: Mapping[str, bool] = field(default_factory=dict)
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.provider, ProviderKind):
            try:
                provider: ProviderKind | str = ProviderKind(self.provider)
            except ValueError:
                provider = str(self.provider)
            object.__setattr__(self, "provider", provider)
        factory = _MODEL_ADAPTERS.resolve(self.provider)
        if not isinstance(self.route, str) or not 1 <= len(self.route) <= 128:
            raise ValueError("route must contain 1 to 128 characters")
        if not set(self.route) <= _ROUTE or self.route[0] in "._:/":
            raise ValueError("route must be a slug of letters, digits, and . _ : /")
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("model must not be empty")
        validate_base_url(self.base_url)
        if self.api_key is not None and (
            not isinstance(self.api_key, str) or not self.api_key.strip()
        ):
            raise ValueError("api_key must not be blank")
        if self.api_key is None and self.api_key_env is None:
            raise ValueError("a spec needs api_key or api_key_env")
        if self.api_key_env is not None and (
            not isinstance(self.api_key_env, str) or not self.api_key_env.strip()
        ):
            raise ValueError("api_key_env must name an environment variable")
        unknown = set(self.params) - factory.params
        if unknown:
            raise ValueError(
                f"params not supported by {_provider_name(self.provider)}: {sorted(unknown)}"
            )
        factory.validate_params(self.params)
        object.__setattr__(self, "params", dict(self.params))
        object.__setattr__(self, "capabilities", dict(self.capabilities))

    @property
    def effective_capabilities(self) -> dict[str, bool]:
        merged = capabilities_for(self.provider)
        merged.update(self.capabilities)
        return merged

    def _key(self) -> str:
        if self.api_key is not None:
            return self.api_key.strip()
        value = os.getenv(self.api_key_env or "", "").strip()
        if not value:
            raise ValueError(f"model spec {self.route} has no API key in its environment")
        return value

    def build(self) -> Model:
        """Build the adapter for this spec; secrets are read at call time."""
        key = self._key()
        return _MODEL_ADAPTERS.resolve(self.provider).build(self, key)

    def view(self, *, default: bool = False) -> dict[str, Any]:
        return {
            "route": self.route,
            "provider": _provider_name(self.provider),
            "model": self.model,
            "display_name": self.display_name or self.route,
            "description": self.description,
            "capabilities": self.effective_capabilities,
            "default": default,
        }


class _BuiltinAdapterFactory:
    def __init__(self, provider: ProviderKind) -> None:
        self.provider = provider
        self.params = PROVIDER_PARAMS[provider.value]
        self.capabilities = {
            "streaming": True,
            "tools": True,
            "vision": False,
            "json_schema": provider is not ProviderKind.ANTHROPIC,
        }

    def validate_params(self, params: Mapping[str, Any]) -> None:
        validate_provider_params(self.provider, params)

    def build(self, spec: ModelSpec, api_key: str | None) -> Model:
        raise NotImplementedError


class _ChatCompletionsAdapterFactory(_BuiltinAdapterFactory):
    def build(self, spec: ModelSpec, api_key: str | None) -> Model:
        assert api_key is not None
        return ChatCompletionsModel(
            base_url=spec.base_url.rstrip("/"),
            api_key=api_key,
            model=spec.model,
            **dict(spec.params),
        )


class _AnthropicAdapterFactory(_BuiltinAdapterFactory):
    def build(self, spec: ModelSpec, api_key: str | None) -> Model:
        assert api_key is not None
        params = dict(spec.params)
        return AnthropicMessagesModel(
            base_url=spec.base_url.rstrip("/"),
            api_key=api_key,
            model=spec.model,
            max_tokens=params.pop("max_tokens", 4096),
            **params,
        )


class _ResponsesAdapterFactory(_BuiltinAdapterFactory):
    def build(self, spec: ModelSpec, api_key: str | None) -> Model:
        assert api_key is not None
        return ResponsesModel(
            base_url=spec.base_url.rstrip("/"),
            api_key=api_key,
            model=spec.model,
            **dict(spec.params),
        )


for _provider in ProviderKind:
    _factory_type = {
        ProviderKind.CHAT_COMPLETIONS: _ChatCompletionsAdapterFactory,
        ProviderKind.ANTHROPIC: _AnthropicAdapterFactory,
        ProviderKind.RESPONSES: _ResponsesAdapterFactory,
    }[_provider]
    _MODEL_ADAPTERS.register(_factory_type(_provider))


class SpecProvider:
    """Resolve route names to adapters, building each route at most once."""

    def __init__(
        self,
        specs: Iterable[ModelSpec] = (),
        *,
        default_route: str | None = None,
    ) -> None:
        self._specs: dict[str, ModelSpec] = {}
        self._models: dict[str, Model] = {}
        self.default_route: str | None = None
        for spec in specs:
            self.register(spec)
        if default_route is not None:
            if default_route not in self._specs:
                raise LookupError(f"unknown default model route: {default_route}")
            self.default_route = default_route

    def register(self, spec: ModelSpec) -> SpecProvider:
        if not isinstance(spec, ModelSpec):
            raise TypeError("SpecProvider accepts ModelSpec entries")
        if spec.route in self._specs:
            raise ValueError(f"Duplicate model route: {spec.route}")
        self._specs[spec.route] = spec
        if self.default_route is None:
            self.default_route = spec.route
        return self

    def specs(self) -> tuple[ModelSpec, ...]:
        return tuple(self._specs.values())

    def views(self) -> list[dict[str, Any]]:
        return [
            spec.view(default=spec.route == self.default_route) for spec in self._specs.values()
        ]

    def get_model(self, model_name: str | None = None) -> Model:
        route = model_name if model_name is not None else self.default_route
        if route is None:
            raise LookupError("SpecProvider has no model routes")
        spec = self._specs.get(route)
        if spec is None:
            raise LookupError(f"unknown model: {route}")
        model = self._models.get(route)
        if model is None:
            model = spec.build()
            self._models[route] = model
        return model

    async def _close_with(self, scope: Any) -> None:
        for model in tuple(self._models.values()):
            await scope.close(model)
        self._models.clear()

    async def aclose(self) -> None:
        await _ResourceScope().aclose(self)

    def __len__(self) -> int:
        return len(self._specs)

    def __contains__(self, route: object) -> bool:
        return route in self._specs


def spec_from_mapping(payload: Mapping[str, Any]) -> ModelSpec:
    """Build a spec from operator-supplied data, rejecting unknown fields."""
    known = {
        "route",
        "model",
        "base_url",
        "provider",
        "api_key",
        "api_key_env",
        "display_name",
        "description",
        "capabilities",
        "params",
    }
    unknown = set(payload) - known
    if unknown:
        raise ValueError(f"unknown model spec fields: {', '.join(sorted(unknown))}")
    return ModelSpec(
        route=str(payload["route"]),
        model=str(payload["model"]),
        base_url=str(payload["base_url"]),
        provider=payload.get("provider", ProviderKind.CHAT_COMPLETIONS.value),
        api_key=payload.get("api_key"),
        api_key_env=payload.get("api_key_env"),
        display_name=payload.get("display_name"),
        description=str(payload.get("description", "")),
        capabilities=dict(payload.get("capabilities") or {}),
        params=dict(payload.get("params") or {}),
    )
