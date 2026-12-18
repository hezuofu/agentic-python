from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from copy import deepcopy
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import BaseModel

from .policies import RetryPolicy
from .tenancy import _check_agent
from .tools import FunctionTool, _active_tool

if TYPE_CHECKING:
    from .agent import Agent
    from .context_budget import ContextBudget
    from .governance import TokenBudget

_remaining_depth: ContextVar[int | None] = ContextVar("subagent_remaining_depth", default=None)
_active_usage_account: ContextVar[Callable[[Any], None] | None] = ContextVar(
    "active_tool_usage_account", default=None
)


class SubagentDepthError(RuntimeError):
    """Delegation would exceed the current branch's nesting limit."""


class SubagentApprovalRequired(PermissionError):
    """A child run paused; its pending approval is not promoted to the parent."""


class _SubagentTool(FunctionTool):
    """A tool whose execution can include multiple non-idempotent operations."""


def make_subagent_tool(
    agent: Agent,
    name: str,
    description: str,
    *,
    max_turns: int,
    max_depth: int,
    token_budget: TokenBudget | None,
    context_budget: ContextBudget | None,
    context_factory: Callable[[], Any] | None,
    needs_approval: bool | Callable[..., Any],
    permissions: Iterable[str],
) -> FunctionTool:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Subagent tool requires a nonblank name")
    for option, value in (("max_turns", max_turns), ("max_depth", max_depth)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{option} must be a positive integer")
    if context_factory is not None and not callable(context_factory):
        raise TypeError("context_factory must be callable")

    async def delegate(task: str) -> Any:
        from .runner import Runner

        _check_agent(agent.name)
        if not task.strip():
            raise ValueError("Subagent task must not be blank")
        inherited = _remaining_depth.get()
        remaining = max_depth if inherited is None else min(inherited, max_depth)
        if remaining <= 0:
            raise SubagentDepthError("Subagent nesting limit exceeded")
        depth_token = _remaining_depth.set(remaining - 1)
        scope_token = _active_tool.set(None)
        account_parent = _active_usage_account.get()
        usage_token = _active_usage_account.set(None)
        try:
            context = context_factory() if context_factory is not None else None
            if inspect.isawaitable(context):
                context = await context
            child = agent.for_run()
            child.metadata = deepcopy(agent.metadata)
            result = await Runner.run(
                child,
                task,
                context=context,
                run_id=uuid4().hex,
                max_turns=max_turns,
                token_budget=token_budget,
                context_budget=context_budget,
                retry_policy=RetryPolicy(max_retries=0),
                _account_parent_usage=account_parent,
            )
            if result.state is not None and result.state.paused:
                raise SubagentApprovalRequired(f"Subagent {name} paused for an internal approval")
            output = result.final_output
            if isinstance(output, BaseModel):
                output = output.model_dump(mode="json")
            # The model and checkpoint store receive data, not a reference into child state.
            return json.loads(json.dumps(output, allow_nan=False))
        finally:
            _active_usage_account.reset(usage_token)
            _active_tool.reset(scope_token)
            _remaining_depth.reset(depth_token)

    return _SubagentTool(
        name,
        delegate,
        description or f"Delegate a focused task to {agent.name}",
        needs_approval=needs_approval,
        permissions=frozenset(permissions),
    )
