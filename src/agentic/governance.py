from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .contracts import ApprovalService, AuditSink

if TYPE_CHECKING:
    from .runner import RunResult
    from .runtime import RunInvocation, RunNext


@dataclass(slots=True)
class AuditEvent:
    name: str
    timestamp: float
    run_id: str
    attributes: dict[str, Any] = field(default_factory=dict)


class AuditLogger:
    def __init__(self, sink=None):
        self.events = []
        self.sink = sink

    async def record(self, name, run_id, **attributes):
        import inspect
        import time

        e = AuditEvent(name, time.time(), run_id, attributes)
        self.events.append(e)
        if self.sink:
            r = self.sink(e)
            if inspect.isawaitable(r):
                await r
        return e


@dataclass(slots=True)
class TokenBudget:
    max_total: int | None = None
    max_input: int | None = None
    max_output: int | None = None
    on_exceeded: str = "raise"


class BudgetExceeded(RuntimeError):
    pass


class BudgetManager:
    def __init__(self, budget=None):
        self.budget = budget or TokenBudget()
        self.input = 0
        self.output = 0

    def account(self, usage):
        if isinstance(usage, dict):
            i = usage.get("input_tokens", usage.get("prompt_tokens", 0))
            o = usage.get("output_tokens", usage.get("completion_tokens", 0))
        else:
            i = getattr(usage, "input_tokens", 0)
            o = getattr(usage, "output_tokens", 0)
        self.input += i
        self.output += o
        b = self.budget
        if b.max_input is not None and self.input > b.max_input:
            raise BudgetExceeded("input token budget exceeded")
        if b.max_output is not None and self.output > b.max_output:
            raise BudgetExceeded("output token budget exceeded")
        if b.max_total is not None and self.input + self.output > b.max_total:
            raise BudgetExceeded("total token budget exceeded")


@dataclass(slots=True)
class ApprovalRequest:
    id: str
    tool_name: str
    arguments: dict[str, Any]
    reason: str = ""


@dataclass(slots=True)
class ApprovalDecision:
    request_id: str
    approved: bool
    reviewer: str | None = None
    reason: str = ""


class ApprovalRejected(PermissionError):
    """A reviewer rejected a pending tool call."""


class HITLController:
    def __init__(self, review=None):
        self.review = review
        self.decisions = {}

    async def request(self, req):
        import inspect

        if self.review is None:
            return None
        d = self.review(req)
        d = await d if inspect.isawaitable(d) else d
        if isinstance(d, bool):
            d = ApprovalDecision(req.id, d)
        self.decisions[req.id] = d
        return d


@dataclass(frozen=True, slots=True)
class GovernancePlugin:
    audit: AuditSink | None = None
    token_budget: TokenBudget | None = None
    hitl: ApprovalService | None = None
    name: str = field(default="governance", init=False)

    async def invoke(self, request: RunInvocation, call_next: RunNext) -> RunResult:
        for key in ("audit", "token_budget", "hitl"):
            if request.options.get(key) is None:
                request.options[key] = getattr(self, key)
        return await call_next(request)
