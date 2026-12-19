from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .contracts import RetryStrategy
from .exceptions import ModelRefusalError

if TYPE_CHECKING:
    from .runtime import RunInvocation, RunNext, RunResult


@dataclass(slots=True)
class GuardrailFunctionOutput:
    output_info: Any = None
    tripwire_triggered: bool = False


@dataclass(slots=True)
class InputGuardrailResult:
    guardrail: str
    output: GuardrailFunctionOutput


@dataclass(slots=True)
class OutputGuardrailResult:
    guardrail: str
    output: GuardrailFunctionOutput


class GuardrailTripwireTriggered(RuntimeError):
    pass


class InputGuardrailTripwireTriggered(GuardrailTripwireTriggered):
    pass


class OutputGuardrailTripwireTriggered(GuardrailTripwireTriggered):
    pass


def _guardrail(phase, fn, name):
    def wrap(check):
        check.__agent_guardrail__ = phase
        check.__guardrail_name__ = name or check.__name__
        return check

    return wrap(fn) if fn is not None else wrap


def input_guardrail(fn=None, *, name=None):
    return _guardrail("input", fn, name)


def output_guardrail(fn=None, *, name=None):
    return _guardrail("output", fn, name)


async def evaluate(guardrails, context, agent, value, *, phase="input"):
    exc = InputGuardrailTripwireTriggered if phase == "input" else OutputGuardrailTripwireTriggered
    for check in guardrails:
        result = check(context, agent, value)
        if inspect.isawaitable(result):
            result = await result
        out = getattr(result, "output", result)
        if out and out.tripwire_triggered:
            name = getattr(check, "__guardrail_name__", None) or getattr(
                check, "__name__", type(check).__name__
            )
            raise exc(f"{name}: {out.output_info}")


@dataclass(slots=True)
class RetryPolicy:
    max_retries: int = 2
    backoff: float = 0.0
    retry_exceptions: tuple[type[Exception], ...] = (Exception,)

    def __post_init__(self):
        if not isinstance(self.max_retries, int) or self.max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer")
        if self.backoff < 0:
            raise ValueError("backoff must be non-negative")

    async def call(self, fn, *args, **kwargs):
        attempt = 0
        while True:
            try:
                result = fn(*args, **kwargs)
                return await result if inspect.isawaitable(result) else result
            except (PermissionError, ModelRefusalError, asyncio.CancelledError):
                raise
            except self.retry_exceptions:
                if attempt >= self.max_retries:
                    raise
                attempt += 1
                if self.backoff:
                    await asyncio.sleep(self.backoff * attempt)


@dataclass(frozen=True, slots=True)
class PolicyPlugin:
    """Apply checks across the entire run without changing any agent's lists."""

    input_guardrails: tuple[Callable[..., Any], ...] = ()
    output_guardrails: tuple[Callable[..., Any], ...] = ()
    retry_policy: RetryStrategy | None = None
    name: str = "policies"

    def __post_init__(self):
        for key in ("input_guardrails", "output_guardrails"):
            checks = tuple(getattr(self, key))
            if not all(callable(check) for check in checks):
                raise TypeError(f"{key} must contain callable checks")
            object.__setattr__(self, key, checks)

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        request.options["policies"] = (*request.options.get("policies", ()), self)
        if self.retry_policy is not None and request.options.get("retry_policy") is None:
            request.options["retry_policy"] = self.retry_policy
        return await call_next(request)

    async def check_input(self, context, agent, value):
        await evaluate(self.input_guardrails, context, agent, value)

    async def check_output(self, context, agent, value):
        await evaluate(self.output_guardrails, context, agent, value, phase="output")
