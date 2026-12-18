from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Literal

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

with workflow.unsafe.imports_passed_through():
    from ..governance import ApprovalDecision, ApprovalRequest


RUN_SEGMENT = "agentic.run_segment.v1"


@dataclass(frozen=True)
class TemporalRunInput:
    agent_name: str
    revision: str
    input: Any
    activity_timeout_seconds: int = 300
    approval_timeout_seconds: int = 86_400
    tenant_id: str | None = None
    subject: str | None = None


@dataclass(frozen=True)
class TemporalRunResult:
    status: Literal["completed", "approval_timed_out"]
    output: Any = None
    usage: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SegmentInput:
    agent_name: str
    revision: str
    input: Any = None
    checkpoint: str | None = None
    decision: ApprovalDecision | None = None
    tenant_id: str | None = None
    subject: str | None = None


@dataclass(frozen=True)
class SegmentResult:
    usage: dict[str, int]
    output: Any = None
    checkpoint: str | None = None
    approval: ApprovalRequest | None = None


@workflow.defn(name="agentic.run.v1")
class TemporalAgentWorkflow:
    def __init__(self) -> None:
        self._approval: ApprovalRequest | None = None
        self._decision: ApprovalDecision | None = None

    @workflow.query
    def pending_approval(self) -> ApprovalRequest | None:
        return self._approval if self._decision is None else None

    @workflow.update
    def decide(self, decision: ApprovalDecision) -> None:
        self._validate_decision(decision)
        self._decision = decision

    @decide.validator
    def _validate_decision(self, decision: ApprovalDecision) -> None:
        if (
            self._approval is None
            or self._decision is not None
            or decision.request_id != self._approval.id
            or type(decision.approved) is not bool
        ):
            raise ApplicationError(
                "Decision does not match an available approval", non_retryable=True
            )

    @workflow.run
    async def run(self, request: TemporalRunInput) -> TemporalRunResult:
        for text in (request.agent_name, request.revision):
            if not isinstance(text, str) or not text.strip():
                raise ApplicationError("Agent name and revision are required", non_retryable=True)
        for seconds in (request.activity_timeout_seconds, request.approval_timeout_seconds):
            if type(seconds) is not int or not 0 < seconds <= 365 * 86_400:
                raise ApplicationError("Timeout must be 1 to 31536000 seconds", non_retryable=True)

        segment = SegmentInput(
            request.agent_name,
            request.revision,
            request.input,
            tenant_id=request.tenant_id,
            subject=request.subject,
        )
        while True:
            result = await workflow.execute_activity(
                RUN_SEGMENT,
                segment,
                result_type=SegmentResult,
                start_to_close_timeout=timedelta(seconds=request.activity_timeout_seconds),
                # An interrupted segment may already have executed an external side effect.
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
            if result.approval is None and result.checkpoint is None:
                return TemporalRunResult("completed", result.output, result.usage)
            if result.approval is None or result.checkpoint is None:
                raise ApplicationError(
                    "Activity returned an incomplete approval", non_retryable=True
                )
            self._approval = result.approval
            try:
                await workflow.wait_condition(
                    lambda: self._decision is not None,
                    timeout=timedelta(seconds=request.approval_timeout_seconds),
                )
                decision = self._decision
            except asyncio.TimeoutError:
                return TemporalRunResult("approval_timed_out", usage=result.usage)
            finally:
                self._approval = None
                self._decision = None
            segment = SegmentInput(
                request.agent_name,
                request.revision,
                checkpoint=result.checkpoint,
                decision=decision,
                tenant_id=request.tenant_id,
                subject=request.subject,
            )
