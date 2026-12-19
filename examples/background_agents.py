import asyncio

from agentic import Agent, AgentTask, BackgroundAgentRuns, ModelResponse, ScriptedModel


async def main() -> None:
    reviewer = Agent("reviewer", model=ScriptedModel([ModelResponse(text="Ready to publish.")]))
    async with BackgroundAgentRuns(max_batches=2, max_concurrency=2) as executor:
        review = executor.start([AgentTask("review", reviewer, "Review the release notes.")])
        print("Review submitted.")
        outcomes = await review.wait()
        print(outcomes["review"].output)


if __name__ == "__main__":
    asyncio.run(main())
