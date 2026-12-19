import asyncio

from agentic import Agent, AgentTask, ModelResponse, ParallelAgents, ScriptedModel


async def main() -> None:
    draft = "The library opens at nine."
    clarity = Agent("clarity", model=ScriptedModel([ModelResponse(text="Clear and concise.")]))
    accuracy = Agent(
        "accuracy", model=ScriptedModel([ModelResponse(text="Confirm weekend hours.")])
    )
    editor = Agent(
        "editor", model=ScriptedModel([ModelResponse(text="Publish after checking weekend hours.")])
    )
    results = await ParallelAgents(2).run(
        [
            AgentTask("clarity", clarity, draft),
            AgentTask("accuracy", accuracy, draft),
            AgentTask("edit", editor, "Combine the reviews.", depends_on=("clarity", "accuracy")),
        ]
    )
    for key, output in results.items():
        print(f"{key}: {output}")


if __name__ == "__main__":
    asyncio.run(main())
