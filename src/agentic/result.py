from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeAlias

from jsonschema import Draft202012Validator
from pydantic import TypeAdapter, ValidationError
from referencing import Registry

from .agent import Agent, Message, ModelResponse as ModelResponse, ToolCall
from .model import Model
from .models.output_schema import StructuredOutputModel, strict_output_schema
from .tools import RunContext

if TYPE_CHECKING:
    from .runner import RunState
    from .runtime import RunInvocation, RunNext
    from .testing import EvaluationResult


class OutputValidationError(ValueError):
    """A model answer failed the output contract and may be corrected."""


class OutputCodec(Protocol):
    def instructions(self, scope: RunContext) -> str | Awaitable[str]: ...
    def parse(self, scope: RunContext, text: str) -> Any: ...


class JsonOutput:
    def __init__(self, output_type: Any, *, native: bool = False):
        self.adapter = TypeAdapter(output_type)
        schema = self.adapter.json_schema()
        self.schema = json.dumps(schema, ensure_ascii=False)
        self._native_schema = strict_output_schema(schema) if native else None
        self._native_validator = (
            Draft202012Validator(self._native_schema, registry=Registry())
            if self._native_schema is not None
            else None
        )

    def instructions(self, scope: RunContext) -> str:
        if self._native_schema is not None:
            return "Return the final answer as JSON matching the requested output schema."
        return "Return the final answer as JSON matching this schema: " + self.schema

    def bind_model(self, model: Model) -> Model:
        if self._native_schema is None:
            return model
        if not isinstance(model, StructuredOutputModel):
            raise TypeError("Native JSON output requires a model supporting with_output_schema")
        return model.with_output_schema(deepcopy(self._native_schema))

    def parse(self, scope: RunContext, text: str) -> Any:
        try:
            parsed = self.adapter.validate_json(text, strict=True)
        except ValidationError as exc:
            raise OutputValidationError("Answer does not match the JSON schema") from exc
        if self._native_validator is not None and not self._native_validator.is_valid(
            json.loads(text)
        ):
            raise OutputValidationError("Answer does not match the native JSON schema")
        return parsed


@dataclass(frozen=True, slots=True)
class OutputPlugin:
    codec: OutputCodec
    max_repairs: int = 1
    name = "output"

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        request.options.setdefault("output_codec", self.codec)
        request.options.setdefault("max_output_repairs", self.max_repairs)
        return await call_next(request)


TResponseInputItem: TypeAlias = Message | dict[str, Any]
TResponseStreamEvent: TypeAlias = Any
_log = logging.getLogger(__name__)


@dataclass(slots=True)
class RunItem:
    type: str
    data: Any = None


@dataclass(slots=True)
class ToolCallItem(RunItem):
    pass


@dataclass(slots=True)
class ToolCallOutputItem(RunItem):
    pass


@dataclass(slots=True)
class MessageOutputItem(RunItem):
    pass


@dataclass(slots=True)
class HandoffCallItem(RunItem):
    pass


@dataclass(slots=True)
class HandoffOutputItem(RunItem):
    pass


@dataclass
class RawResponsesStreamEvent:
    """Streaming event from the LLM. These are 'raw' events, i.e. they are directly passed through
    from the LLM.
    """

    data: TResponseStreamEvent
    """The raw responses streaming event from the LLM."""

    type: Literal["raw_response_event"] = "raw_response_event"
    """The type of the event."""
    run_id: str = "run"
    turn: int = 0


@dataclass
class RunItemStreamEvent:
    """Streaming events that wrap a `RunItem`. As the agent processes the LLM response, it will
    generate these events for new messages, tool calls, tool outputs, handoffs, etc.
    """

    name: Literal[
        "message_output_created",
        "handoff_requested",
        # This is misspelled, but we can't change it because that would be a breaking change
        "handoff_occured",
        "tool_called",
        "tool_search_called",
        "tool_search_output_created",
        "tool_output",
        "reasoning_item_created",
        "mcp_approval_requested",
        "mcp_approval_response",
        "mcp_list_tools",
    ]
    """The name of the event."""

    item: RunItem
    """The item that was created."""

    type: Literal["run_item_stream_event"] = "run_item_stream_event"
    run_id: str = "run"


@dataclass
class AgentUpdatedStreamEvent:
    """Event that notifies that there is a new agent running."""

    new_agent: Agent
    """The new agent."""

    type: Literal["agent_updated_stream_event"] = "agent_updated_stream_event"


StreamEvent: TypeAlias = RawResponsesStreamEvent | RunItemStreamEvent | AgentUpdatedStreamEvent
"""A streaming event from an agent."""


@dataclass(slots=True)
class AgentToolInvocation:
    tool_name: str
    arguments: dict[str, Any]
    output: Any = None
    error: Exception | None = None


@dataclass(slots=True)
class RunResultBase:
    final_output: Any
    last_agent: Any
    new_items: list[Any] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    state: RunState | None = None


@dataclass(slots=True)
class RunResult(RunResultBase):
    evaluation: EvaluationResult | None = None
    events: tuple[StreamEvent, ...] = ()

    async def stream_events(self):
        for event in self.events:
            yield event


class RunResultStreaming:
    """Single-consumer run stream. Use as an async context manager when stopping early."""

    def __init__(self, events: AsyncIterator[StreamEvent], final: RunResult | None = None):
        self.events = events
        self.final = final

    @classmethod
    def _start(
        cls, run: Callable[[Callable[[StreamEvent], Awaitable[None]]], Awaitable[RunResult]]
    ) -> RunResultStreaming:
        async def consume() -> AsyncGenerator[StreamEvent, None]:
            queue: asyncio.Queue[StreamEvent] = asyncio.Queue(maxsize=1)

            async def produce() -> RunResult:
                return await run(queue.put)

            producer = asyncio.create_task(produce())
            try:
                while not producer.done() or not queue.empty():
                    if not queue.empty():
                        yield queue.get_nowait()
                        continue
                    next_event = asyncio.create_task(queue.get())
                    try:
                        ready, _ = await asyncio.wait(
                            (producer, next_event), return_when=asyncio.FIRST_COMPLETED
                        )
                        if next_event in ready:
                            yield next_event.result()
                    finally:
                        next_event.cancel()
                        with suppress(asyncio.CancelledError):
                            await next_event
                result.final = await producer
            finally:
                if not producer.done():
                    producer.cancel()
                await asyncio.gather(producer, return_exceptions=True)

        result = cls(consume())
        return result

    def stream_events(self) -> AsyncIterator[StreamEvent]:
        return self.events

    async def aclose(self) -> None:
        close = getattr(self.events, "aclose", None)
        if close is not None:
            await close()

    async def __aenter__(self) -> RunResultStreaming:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()


@dataclass(slots=True)
class ResultJournal:
    run_id: str
    listeners: tuple[Callable[[RunItemStreamEvent], Any], ...]
    events: list[RunItemStreamEvent] = field(default_factory=list)

    async def publish(self, event: RunItemStreamEvent) -> None:
        self.events.append(event)
        for listener in self.listeners:
            try:
                value = listener(deepcopy(event))
                if inspect.isawaitable(value):
                    await value
            except Exception:
                _log.exception("Result listener failed")

    async def tool_called(self, call: ToolCall) -> None:
        await self.publish(
            RunItemStreamEvent("tool_called", ToolCallItem("tool_call", call), run_id=self.run_id)
        )

    async def tool_output(self, call: ToolCall, output: Any) -> None:
        item = ToolCallOutputItem("tool_output", {"call_id": call.id, "output": output})
        await self.publish(RunItemStreamEvent("tool_output", item, run_id=self.run_id))

    async def handoff_requested(self, name: str) -> None:
        await self.publish(
            RunItemStreamEvent(
                "handoff_requested", HandoffCallItem("handoff_call", name), run_id=self.run_id
            )
        )

    async def handoff_completed(self, name: str) -> None:
        await self.publish(
            RunItemStreamEvent(
                "handoff_occured", HandoffOutputItem("handoff_output", name), run_id=self.run_id
            )
        )

    async def message(self, text: str) -> None:
        await self.publish(
            RunItemStreamEvent(
                "message_output_created",
                MessageOutputItem("message_output", text),
                run_id=self.run_id,
            )
        )


class _StreamingJournal(ResultJournal):
    def __init__(self, run_id: str, emit: Callable[[StreamEvent], Awaitable[None]]):
        super().__init__(run_id, ())
        self.emit = emit

    async def publish(self, event: RunItemStreamEvent) -> None:
        await self.emit(deepcopy(event))


class _ResultFanout:
    """Preserve a supplied sink alongside per-invocation event collection."""

    def __init__(self, sink, journal):
        self.sink = sink
        self.journal = journal

    async def tool_called(self, call):
        await self.sink.tool_called(call)
        await self.journal.tool_called(call)

    async def tool_output(self, call, output):
        await self.sink.tool_output(call, output)
        await self.journal.tool_output(call, output)

    async def handoff_requested(self, name):
        await self.sink.handoff_requested(name)
        await self.journal.handoff_requested(name)

    async def handoff_completed(self, name):
        await self.sink.handoff_completed(name)
        await self.journal.handoff_completed(name)

    async def message(self, text):
        await self.sink.message(text)
        await self.journal.message(text)


@dataclass(frozen=True, slots=True)
class ResultPlugin:
    """Collect per-invocation events and notify observers in registration order."""

    listeners: tuple[Callable[[StreamEvent], Any], ...] = ()
    name = "results"

    def __post_init__(self):
        object.__setattr__(self, "listeners", tuple(self.listeners))
        if not all(callable(listener) for listener in self.listeners):
            raise TypeError("Result listeners must be callable")

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        journal = ResultJournal(request.options.get("run_id", "run"), self.listeners)
        sink = request.options.get("result_journal")
        request.options["result_journal"] = (
            journal if sink is None else _ResultFanout(sink, journal)
        )
        result = await call_next(request)
        result.events = tuple(journal.events)
        return result
