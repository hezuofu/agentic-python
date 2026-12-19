import asyncio

from agentic import Agent, CachedModel, ModelResponse, Runner, ScriptedModel


async def main() -> None:
    model = ScriptedModel([ModelResponse(text="billing")])
    agent = Agent("classifier", model=CachedModel(model))
    for _ in range(2):
        result = await Runner.run(agent, "Classify: I need a copy of my invoice.")
        print(result.final_output)
    model.assert_complete()


if __name__ == "__main__":
    asyncio.run(main())
