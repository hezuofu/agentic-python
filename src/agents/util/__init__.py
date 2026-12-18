import sys as _sys
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, TypeAlias

from typing_extensions import TypeVar

T = TypeVar("T")
MaybeAwaitable: TypeAlias = Awaitable[T] | T


def get_callable_name(func: Callable[..., Any]) -> str:
    """Use callable metadata, a partial's function, or the callable's class name."""
    try:
        return func.__name__
    except AttributeError:
        if not callable(func):
            raise
        if isinstance(func, partial):
            return get_callable_name(func.func)
        return type(func).__name__


async def noop_coroutine() -> None:
    pass


def _alias_modules(package: str, *names: str, **targets: Any) -> None:
    """Publish historical module paths without loading a second implementation."""
    parent = _sys.modules[package]
    for name in names:
        targets[name] = parent
    for name, module in targets.items():
        setattr(parent, name, module)
        _sys.modules[f"{package}.{name}"] = module


_alias_modules(__name__, "_types", "_callable", "_coro")
