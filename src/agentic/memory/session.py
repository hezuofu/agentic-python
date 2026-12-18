from __future__ import annotations

import asyncio
import dataclasses
import inspect
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass as plain_dataclass, fields, replace
from typing import Any, Literal, Protocol, TypeGuard, TypeVar, runtime_checkable

from pydantic.dataclasses import dataclass
from typing_extensions import TypedDict

from .._config_coercion import (
    _dataclass_input_values,
    _declared_dataclass_type,
    coerce_dataclass_config,
)
from ..agent import Message as TResponseInputItem


def resolve_session_limit(
    explicit_limit: int | None,
    settings: SessionSettings | dict[str, Any] | None,
) -> int | None:
    """Return an explicit limit, or fall back to the session settings' limit.

    ``None`` selects the default; if both are absent, return ``None`` (unlimited).
    Zero and negative explicit limits are preserved. A session implementation
    should return no items for those values. This helper selects a limit; it does
    not slice or fetch history. Dictionary settings use :func:`coerce_session_settings`.
    """
    if explicit_limit is not None:
        return explicit_limit
    if settings is not None:
        return coerce_session_settings(settings).limit
    return None


@dataclass
class SessionSettings:
    """Settings for session operations.

    This class holds optional session configuration parameters that can be used
    when interacting with session methods.
    """

    limit: int | None = None
    """Maximum number of items to retrieve. If None, retrieves all items."""

    def resolve(self, override: SessionSettings | dict[str, Any] | None) -> SessionSettings:
        """Produce a new SessionSettings by overlaying any non-None values from the
        override on top of this instance."""
        if override is None:
            return self
        override_fields = (
            set(_dataclass_input_values(override, type(self)))
            if isinstance(override, dict)
            else None
        )
        override = _coerce_session_settings(override, settings_type=type(self))

        changes = {
            field.name: getattr(override, field.name)
            for field in fields(self)
            if (override_fields is None or field.name in override_fields)
            and getattr(override, field.name) is not None
        }

        return replace(self, **changes)

    def to_dict(self) -> dict[str, Any]:
        """Convert settings to a dictionary."""
        return dataclasses.asdict(self)


def coerce_session_settings(
    value: SessionSettings | dict[str, Any],
) -> SessionSettings:
    """Normalize a settings object or dictionary to :class:`SessionSettings`.

    Existing settings instances (including subclasses) are returned unchanged.
    Dictionary inputs reject unknown fields with ``TypeError``. Known fields use
    the ``SessionSettings`` constructor's Pydantic validation; invalid field values
    raise its validation errors.
    Callers that accept ``None`` should create ``SessionSettings()`` for that case.
    """
    return _coerce_session_settings(value, settings_type=SessionSettings)


def _coerce_session_settings(
    value: SessionSettings | dict[str, Any],
    *,
    settings_type: type[SessionSettings],
) -> SessionSettings:
    return coerce_dataclass_config(value, settings_type, parameter_name="session")


def _declared_session_settings_type(
    owner_type: type[Any],
    field_name: str,
) -> type[SessionSettings]:
    return _declared_dataclass_type(owner_type, field_name, SessionSettings)


_T = TypeVar("_T")


async def await_session_mutation(awaitable: Awaitable[_T]) -> _T:
    """Wait for a session mutation to settle before propagating caller cancellation.

    Once this coroutine starts, cancellation of its caller does not cancel the
    supplied awaitable. Repeated cancellation requests are deferred until the
    operation finishes. Without caller cancellation, return the result or raise
    the operation's exception. With caller cancellation, retrieve the operation's
    outcome and raise the first caller cancellation instead, even if the operation
    failed. The caller must not interpret that cancellation as a rolled-back write.

    This helper does not provide a timeout, transaction, retry, or mutual exclusion.
    A stuck operation can delay cancellation indefinitely; configure timeouts on
    the underlying client. Independently cancelling the supplied operation can
    still interrupt it. Cancellation before this coroutine starts is not covered.
    """
    task = asyncio.ensure_future(awaitable)
    cancellation: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.wait({task})
        except asyncio.CancelledError as exc:
            if cancellation is None:
                cancellation = exc

    try:
        result = task.result()
    except BaseException:
        if cancellation is not None:
            raise cancellation from None
        raise
    if cancellation is not None:
        raise cancellation from None
    return result


# Preserve internal imports while sharing one implementation with adapter authors.
_await_mutation = await_session_mutation


@plain_dataclass(frozen=True)
class _CompactionSnapshot:
    """Bounded logical history with a backend-owned atomic suffix replacement."""

    items: list[TResponseInputItem]
    complete: bool
    replace_suffix: Callable[[int, list[TResponseInputItem]], Awaitable[bool]]


@runtime_checkable
class Session(Protocol):
    """Protocol for session implementations.

    Session stores conversation history for a specific session, allowing
    agents to maintain context without requiring explicit manual memory management.
    """

    session_id: str
    session_settings: SessionSettings | None = None

    async def get_items(self, limit: int | None = None) -> list[TResponseInputItem]:
        """Retrieve the conversation history for this session.

        Args:
            limit: Maximum number of items to retrieve. If None, retrieves all items.
                   When specified, returns the latest N items in chronological order.

        Returns:
            List of input items representing the conversation history
        """
        ...

    async def add_items(self, items: list[TResponseInputItem]) -> None:
        """Add new items to the conversation history.

        Args:
            items: List of input items to add to the history
        """
        ...

    async def pop_item(self) -> TResponseInputItem | None:
        """Remove and return the most recent item from the session.

        Returns:
            The most recent item if it exists, None if the session is empty
        """
        ...

    async def clear_session(self) -> None:
        """Clear all items for this session."""
        ...


class SessionABC(ABC):
    """Abstract base class for session implementations.

    Session stores conversation history for a specific session, allowing
    agents to maintain context without requiring explicit manual memory management.

    This ABC is intended for internal use and as a base class for concrete implementations.
    Third-party libraries should implement the Session protocol instead.
    """

    session_id: str
    session_settings: SessionSettings | None = None

    # Only the matching get_items implementation can describe its default replay window.
    _windowed_get_items: Callable[..., Awaitable[list[TResponseInputItem]]] | None = None

    def _take_history_window(self) -> _HistoryWindow | None:
        """Claim the Runner's window only for the exact built-in read it called."""
        window = _current_history_window.get()
        if (
            window is not None
            and inspect.ismethod(window.reader)
            and window.reader == self._windowed_get_items
        ):
            window.reader = None
            return window
        return None

    @abstractmethod
    async def get_items(self, limit: int | None = None) -> list[TResponseInputItem]:
        """Retrieve the conversation history for this session.

        Args:
            limit: Maximum number of items to retrieve. If None, retrieves all items.
                   When specified, returns the latest N items in chronological order.

        Returns:
            List of input items representing the conversation history
        """
        ...

    @abstractmethod
    async def add_items(self, items: list[TResponseInputItem]) -> None:
        """Add new items to the conversation history.

        Args:
            items: List of input items to add to the history
        """
        ...

    @abstractmethod
    async def pop_item(self) -> TResponseInputItem | None:
        """Remove and return the most recent item from the session.

        Returns:
            The most recent item if it exists, None if the session is empty
        """
        ...

    @abstractmethod
    async def clear_session(self) -> None:
        """Clear all items for this session."""
        ...


@plain_dataclass
class _HistoryWindow:
    """The limit applied by one default history read, across transparent wrappers."""

    reader: Callable[..., Awaitable[list[TResponseInputItem]]] | None = None
    limit: int | None = None


_current_history_window: ContextVar[_HistoryWindow | None] = ContextVar(
    "_current_history_window", default=None
)


class OpenAIResponsesCompactionArgs(TypedDict, total=False):
    """Arguments for the run_compaction method."""

    response_id: str
    """The ID of the last response to use for compaction."""

    compaction_mode: Literal["previous_response_id", "input", "auto"]
    """How to provide history for compaction.

    - "auto": Use input when the last response was not stored or no response ID is available.
    - "previous_response_id": Use server-managed response history.
    - "input": Send locally stored session items as input.
    """

    store: bool
    """Whether the last model response was stored on the server.

    When set to False, compaction should avoid "previous_response_id" unless explicitly requested.
    """

    force: bool
    """Whether to force compaction even if the threshold is not met."""


@runtime_checkable
class OpenAIResponsesCompactionAwareSession(Session, Protocol):
    """Protocol for session implementations that support responses compaction."""

    async def run_compaction(self, args: OpenAIResponsesCompactionArgs | None = None) -> None:
        """Run the compaction process for the session."""
        ...


def is_openai_responses_compaction_aware_session(
    session: Session | None,
) -> TypeGuard[OpenAIResponsesCompactionAwareSession]:
    """Check if a session supports responses compaction."""
    if session is None:
        return False
    try:
        run_compaction = getattr(session, "run_compaction", None)
    except Exception:
        return False
    return callable(run_compaction)


def _session_method_accepts_wrapper(method: Any) -> bool:
    """Return whether a session method opts into receiving ``wrapper``.

    The public ``Session`` protocol keeps its released signatures so existing structural
    implementations remain type-compatible. Custom sessions can opt in by adding a ``wrapper``
    parameter that can be passed by keyword.
    """
    try:
        parameters = inspect.signature(method).parameters.values()
    except Exception:
        return False

    return any(
        parameter.name == "wrapper"
        and parameter.kind
        in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        for parameter in parameters
    )


def _session_accepts_wrapper(session: Any) -> bool:
    """Return whether every history operation accepts ``wrapper``."""
    try:
        methods = (
            session.get_items,
            session.add_items,
            session.pop_item,
            session.clear_session,
        )
    except Exception:
        return False
    return all(_session_method_accepts_wrapper(method) for method in methods)


def _get_session_wrapper(
    session: Any,
    wrapper: Any | None,
) -> Any | None:
    """Return ``wrapper`` only for sessions with a complete context-aware contract."""
    if wrapper is None or not _session_accepts_wrapper(session):
        return None
    return wrapper


async def _call_session_method(
    method: Any,
    /,
    *args: Any,
    wrapper: Any | None = None,
    **kwargs: Any,
) -> Any:
    """Call a session method with its legacy shape unless it opts into ``wrapper``."""
    if wrapper is not None and _session_method_accepts_wrapper(method):
        kwargs["wrapper"] = wrapper
    result = method(*args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


SessionInputCallback = Callable[
    [list[TResponseInputItem], list[TResponseInputItem]],
    list[TResponseInputItem] | Awaitable[list[TResponseInputItem]],
]
"""A function that combines session history with new input items.

Args:
    history_items: The list of items from the session history.
    new_items: The list of new input items for the current turn.

Returns:
    A list of combined items to be used as input for the agent. Can be sync or async.
"""


class InMemorySession(SessionABC):
    def __init__(
        self,
        session_id: str = "default",
        *,
        session_settings: SessionSettings | dict[str, Any] | None = None,
    ):
        self.session_id = session_id
        self.session_settings = (
            coerce_session_settings(session_settings) if session_settings is not None else None
        )
        self.items: list[TResponseInputItem] = []

    async def get_items(self, limit: int | None = None) -> list[TResponseInputItem]:
        limit = resolve_session_limit(limit, self.session_settings)
        if limit is None:
            return self.items.copy()
        return self.items[-limit:] if limit > 0 else []

    async def add_items(self, items: list[TResponseInputItem]) -> None:
        self.items.extend(items)

    async def pop_item(self) -> TResponseInputItem | None:
        return self.items.pop() if self.items else None

    async def clear_session(self) -> None:
        self.items.clear()
