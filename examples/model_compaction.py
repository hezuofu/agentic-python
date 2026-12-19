import asyncio

from agentic import ContextCompressor, Message, ModelHistorySummarizer, ModelResponse, ScriptedModel


async def main() -> None:
    model = ScriptedModel([ModelResponse(text="The user prefers a short release announcement.")])
    compressor = ContextCompressor(2, summarizer=ModelHistorySummarizer(model))
    history = [
        Message("user", "Keep the release announcement short."),
        Message("assistant", "I will keep it brief."),
        Message("user", "Draft the opening line."),
    ]
    for message in await compressor.compress(history):
        print(message.content)
    model.assert_complete()


if __name__ == "__main__":
    asyncio.run(main())
