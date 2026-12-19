import asyncio
import json

import pytest

from agentic import ModelResponse, ScriptedModel, ToolCall
from agentic.testing import benchmark


@pytest.mark.parametrize("timeout", [0, float("inf"), True])
async def test_invalid_case_deadline(timeout):
    with pytest.raises(ValueError, match="timeout"):
        await benchmark.run_benchmark(timeout=timeout)


async def test_scripted_cases_verify_both_answers_and_evidence():
    report = await benchmark.run_benchmark()
    assert report["suite"] == "agentic-local-v2"
    assert report["mode"] == "scripted"
    assert report["pass_rate"] == 1
    assert [case["usage"]["tool_calls"] for case in report["cases"]] == [1, 2, 2]
    assert all(
        case["scores"] == {"answer": 1, "evidence": 1, "trajectory": 1} for case in report["cases"]
    )


async def test_correct_answers_are_not_enough_when_evidence_is_missing():
    replies = iter(("17", "C-491", "done"))
    report = await benchmark.run_benchmark(
        lambda: ScriptedModel([ModelResponse(text=next(replies))])
    )
    assert report["mode"] == "provider"
    assert report["pass_rate"] == 0
    assert all(
        case["scores"] == {"answer": 1, "evidence": 0, "trajectory": 0} for case in report["cases"]
    )


async def test_wrong_artifact_fails_even_when_tool_was_approved():
    models = iter(
        [
            *[benchmark._scripted(task) for task in benchmark._TASKS[:2]],
            ScriptedModel(
                [
                    ModelResponse(
                        tool_calls=[ToolCall("read_document", {"key": "allocation"}, "read")]
                    ),
                    ModelResponse(
                        tool_calls=[ToolCall("write_artifact", {"text": "incorrect"}, "write")]
                    ),
                    ModelResponse(text="done"),
                ]
            ),
        ]
    )
    report = await benchmark.run_benchmark(lambda: next(models))
    artifact = report["cases"][-1]
    assert artifact["scores"] == {"answer": 1, "evidence": 0, "trajectory": 1}
    assert not artifact["passed"] and artifact["error"] is None


async def test_timeouts_are_reported_per_case_and_models_close():
    closed = []

    class Pending:
        async def generate(self, *args, **kwargs):
            await asyncio.Event().wait()

        async def aclose(self):
            closed.append(self)

    report = await benchmark.run_benchmark(Pending, timeout=0.05)
    assert [case["error"] for case in report["cases"]] == ["timeout"] * 3
    assert len({id(model) for model in closed}) == 3


def test_command_prints_json_and_gates_errors_even_at_zero_threshold(monkeypatch, capsys):
    assert benchmark.main([]) == 0
    assert json.loads(capsys.readouterr().out)["pass_rate"] == 1

    def fail():
        raise RuntimeError("private credential")

    monkeypatch.setattr(benchmark.ChatCompletionsHTTPModel, "from_env", fail)
    assert benchmark.main(["--provider", "--min-pass-rate", "0"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out)["cases"][0]["error"] == "RuntimeError"
    assert "private credential" not in out + err


def test_gate_detects_incorrect_output_without_execution_error(monkeypatch, capsys):
    def wrong_answer():
        return ScriptedModel([ModelResponse(text="wrong")])

    monkeypatch.setattr(benchmark.ChatCompletionsHTTPModel, "from_env", wrong_answer)
    assert benchmark.main(["--provider"]) == 1
    assert "below the configured minimum" in capsys.readouterr().err
    assert benchmark.main(["--provider", "--min-pass-rate", "0"]) == 0
