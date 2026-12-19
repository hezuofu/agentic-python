import asyncio
from pathlib import Path
from types import SimpleNamespace

from agentic import Agent, LocalSkillCatalog, ModelResponse, Runner, ScriptedModel, ToolCall


async def main() -> None:
    catalog = LocalSkillCatalog(Path(__file__).with_name("skills"), ["release-notes"])
    model = ScriptedModel(
        [
            ModelResponse(tool_calls=[ToolCall("load_skill", {"name": "release-notes"}, "skill")]),
            ModelResponse(text="Release notes drafted."),
        ]
    )
    result = await Runner.run(
        Agent("editor", model=model, tool_sets=catalog),
        "Draft release notes.",
        context=SimpleNamespace(permissions={"skills:read"}),
    )
    for message in result.state.history:
        if message.role == "tool":
            print(message.content)
    print(result.final_output)


if __name__ == "__main__":
    asyncio.run(main())
