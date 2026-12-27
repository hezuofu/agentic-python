from agentic import Agent, AgentRuntime, ModelResponse, ToolCall, function_tool
from api.services.artifacts import ArtifactStore, tool_file_artifacts


async def test_only_tool_written_files_become_artifacts(tmp_path):
    @function_tool
    def write_file(path: str, content: str) -> dict:
        return {"path": path, "content": content}

    class Model:
        async def generate(self, messages, tools, *, system):
            return ModelResponse(text="plain assistant answer")

        async def stream(self, messages, tools, *, system):
            yield await self.generate(messages, tools, system=system)

    runtime = AgentRuntime(Agent("chat", model=Model(), tools=[write_file]))
    store = ArtifactStore(tmp_path / "artifacts.db")
    assert store.publish is tool_file_artifacts

    # Assistant text alone never produces an artifact.
    plain = await runtime.run("hello")
    assert plain.final_output == "plain assistant answer"
    assert tool_file_artifacts(plain) == []

    # A tool that writes or modifies a file declares it via {"path", "content"}.
    from agentic import Message

    class WritingModel(Model):
        async def generate(self, messages, tools, *, system):
            if any(isinstance(item, Message) and item.role == "tool" for item in messages):
                return ModelResponse(text="done")
            return ModelResponse(
                tool_calls=[
                    ToolCall(
                        "write_file",
                        {"path": "docs/report.md", "content": "created by tool"},
                        "1",
                    )
                ]
            )

    written = await AgentRuntime(Agent("chat", model=WritingModel(), tools=[write_file])).run(
        "write a report"
    )
    artifacts = tool_file_artifacts(written)
    assert [item.name for item in artifacts] == ["docs/report.md"]
    assert artifacts[0].content == b"created by tool"
    assert artifacts[0].media_type == "text/plain"
    assert written.final_output == "done"
