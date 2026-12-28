"""Governed model catalog: one spec per route, one adapter per protocol."""

from __future__ import annotations

import inspect
import os
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..agent import Model
from .anthropic import AnthropicMessagesModel
from .http import ChatCompletionsModel
from .responses import ResponsesModel
from .wire import validate_base_url

__all__ = ["PROVIDER_PARAMS", "ModelSpec", "ProviderKind", "SpecProvider", "spec_from_mapping"]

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
    kind = ProviderKind(provider)
    return {
        "streaming": True,
        "tools": True,
        "vision": False,
        "json_schema": kind is not ProviderKind.ANTHROPIC,
    }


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
    provider: ProviderKind = ProviderKind.CHAT_COMPLETIONS
    api_key: str | None = field(default=None, repr=False)
    api_key_env: str | None = None
    display_name: str | None = None
    description: str = ""
    capabilities: Mapping[str, bool] = field(default_factory=dict)
    params: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.provider, ProviderKind):
            try:
                object.__setattr__(self, "provider", ProviderKind(self.provider))
            except ValueError:
                raise ValueError(f"unknown provider: {self.provider!r}") from None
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
        validate_provider_params(self.provider, self.params)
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
        params = dict(self.params)
        base_url = self.base_url.rstrip("/")
        if self.provider is ProviderKind.ANTHROPIC:
            return AnthropicMessagesModel(
                base_url=base_url,
                api_key=key,
                model=self.model,
                max_tokens=params.pop("max_tokens", 4096),
                **params,
            )
        if self.provider is ProviderKind.RESPONSES:
            return ResponsesModel(
                base_url=base_url,
                api_key=key,
                model=self.model,
                **params,
            )
        return ChatCompletionsModel(
            base_url=base_url,
            api_key=key,
            model=self.model,
            **params,
        )

    def view(self, *, default: bool = False) -> dict[str, Any]:
        return {
            "route": self.route,
            "provider": self.provider.value,
            "model": self.model,
            "display_name": self.display_name or self.route,
            "description": self.description,
            "capabilities": self.effective_capabilities,
            "default": default,
        }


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

    async def aclose(self) -> None:
        for model in self._models.values():
            closer = getattr(model, "aclose", None) or getattr(model, "close", None)
            if closer is None:
                continue
            result = closer()
            if inspect.isawaitable(result):
                await result
        self._models.clear()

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
        provider=ProviderKind(payload.get("provider", ProviderKind.CHAT_COMPLETIONS.value)),
        api_key=payload.get("api_key"),
        api_key_env=payload.get("api_key_env"),
        display_name=payload.get("display_name"),
        description=str(payload.get("description", "")),
        capabilities=dict(payload.get("capabilities") or {}),
        params=dict(payload.get("params") or {}),
    )
