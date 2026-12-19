import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from agentic import (
    Agent,
    ApprovalDecision,
    ModelResponse,
    Runner,
    ScriptedModel,
    SQLiteRunCheckpointStore,
    ToolCall,
    function_tool,
)


@function_tool(needs_approval=True)
def confirm() -> str:
    return "confirmed"


async def main():
    with TemporaryDirectory() as folder:
        path = Path(folder) / "runs.sqlite"
        run_id = uuid4().hex
        first = Agent(
            "demo",
            tools=[confirm],
            model=ScriptedModel(
                [
                    ModelResponse(tool_calls=[ToolCall("confirm", {}, "confirmation")]),
                ]
            ),
        )
        await Runner.run(
            first,
            "Request confirmation",
            run_id=run_id,
            checkpoint_store=SQLiteRunCheckpointStore(path, revision="demo"),
        )
        reopened = SQLiteRunCheckpointStore(path, revision="demo")
        checkpoint = await reopened.get(run_id)
        assert checkpoint is not None and checkpoint.pending_approval is not None
        resumed = Agent(
            "demo", tools=[confirm], model=ScriptedModel([ModelResponse(text="confirmed")])
        )
        result = await Runner.run(
            resumed,
            ApprovalDecision(checkpoint.pending_approval.id, True),
            run_id=run_id,
            checkpoint_store=reopened,
        )
        print(result.final_output)


if __name__ == "__main__":
    asyncio.run(main())
