"""Environment-backed defaults shared by the HTTP launchers."""

import os
from collections.abc import Callable, Iterable
from functools import partial

from agentic import Agent, AgentRuntime, ContextBudget, RuntimeComponents
from agentic.memory import MemoryPlugin, SQLiteLongTermMemory
from agentic.models import ChatCompletionsHTTPModel
from agentic.skills import LocalSkillCatalog
from api.limits import ChatLimits
from api.services.capabilities import ModelCatalog


def _context_budget_from_env() -> ContextBudget | None:
    max_name = "AGENTIC_CONTEXT_MAX_TOKENS"
    reserve_name = "AGENTIC_CONTEXT_RESERVE_OUTPUT_TOKENS"
    maximum = os.getenv(max_name, "").strip()
    reserve = os.getenv(reserve_name, "").strip()
    if not maximum:
        if reserve:
            raise ValueError(f"{reserve_name} requires {max_name}")
        return None
    try:
        return ContextBudget(max_tokens=int(maximum), reserve_output_tokens=int(reserve or "0"))
    except ValueError:
        raise ValueError(
            f"{max_name} must be a positive integer and {reserve_name} a non-negative "
            "integer smaller than the maximum"
        ) from None


def _default_runtime(
    context_budget: ContextBudget | None, skill_catalog: LocalSkillCatalog | None
) -> AgentRuntime:
    db_path = os.getenv("AGENTIC_MEMORY_DB_PATH", "").strip()
    plugins = [MemoryPlugin(SQLiteLongTermMemory(db_path))] if db_path else []
    return AgentRuntime(
        Agent(
            "chat",
            model=ChatCompletionsHTTPModel.from_env(),
            tool_sets=skill_catalog if skill_catalog is not None else [],
        ),
        plugins=plugins,
        components=RuntimeComponents(context_budget=context_budget),
    )


def resolve_defaults(
    runtime_factory: Callable[[], AgentRuntime] | None,
    *,
    use_default_runtime: bool,
    skill_catalog: LocalSkillCatalog | None,
    limits: ChatLimits | None,
    available_models: Iterable[str] | None,
) -> tuple[Callable[[], AgentRuntime] | None, ChatLimits, ModelCatalog]:
    if runtime_factory is None and use_default_runtime:
        runtime_factory = partial(_default_runtime, _context_budget_from_env(), skill_catalog)
    return (
        runtime_factory,
        ChatLimits.from_env() if limits is None else limits,
        ModelCatalog.from_env() if available_models is None else ModelCatalog(available_models),
    )
