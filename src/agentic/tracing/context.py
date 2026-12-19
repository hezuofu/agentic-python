"""Content-free accounting for the final model request."""

from collections.abc import Sequence

from ..agent import Message


def context_manifest(
    messages: Sequence[Message],
    *,
    messages_before_budget: int,
    tool_count: int,
    repair_count: int,
    builder_instructions: bool,
    codec_instructions: bool,
) -> dict[str, int | bool]:
    roles = dict.fromkeys(("system", "user", "assistant", "tool", "context", "other"), 0)
    for message in messages:
        role = message.role
        if role == "user" and message.metadata.get("context_memory"):
            roles["context"] += 1
        else:
            roles[role if role in roles and role != "context" else "other"] += 1
    return {
        "agentic.context.messages": len(messages),
        "agentic.context.messages.before_budget": messages_before_budget,
        "agentic.context.messages.repair": repair_count,
        "agentic.context.tools": tool_count,
        "agentic.context.instructions.builder": builder_instructions,
        "agentic.context.instructions.codec": codec_instructions,
        **{f"agentic.context.messages.role.{role}": count for role, count in roles.items()},
    }
