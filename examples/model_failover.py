import asyncio

from agentic import (
    Agent,
    CircuitBreakerModel,
    ConcurrencyLimitedModel,
    FallbackModel,
    ModelResponse,
    Runner,
    ScriptedModel,
)


class UnavailableModel:
    async def generate(self, messages, tools=(), *, system=None):
        raise TimeoutError("Primary endpoint timed out")


async def main() -> None:
    primary = ConcurrencyLimitedModel(
        CircuitBreakerModel(UnavailableModel(), failure_threshold=1), max_concurrency=2
    )
    backup = ScriptedModel([ModelResponse(text="Reply from the backup model.")] * 2)
    agent = Agent("assistant", model=FallbackModel(primary, backup))
    for _ in range(2):
        print((await Runner.run(agent, "Hello")).final_output)
    backup.assert_complete()


if __name__ == "__main__":
    asyncio.run(main())
