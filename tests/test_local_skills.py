import os
import subprocess
from types import SimpleNamespace

import pytest

from agentic import (
    Agent,
    ApprovalDecision,
    LocalSkillCatalog,
    ModelResponse,
    Runner,
    ScriptedModel,
    SkillError,
    SkillMetadata,
    ToolCall,
)

_HEADER = "---\nname: release-notes\ndescription: >-\n  Draft release notes.\n---\n"
_BODY = "Group changes by impact.\n"


@pytest.fixture
def skill_file(tmp_path):
    directory = tmp_path / "release-notes"
    directory.mkdir()
    path = directory / "SKILL.md"
    path.write_bytes((_HEADER + _BODY).encode())
    return path


def _catalog(path, **kwargs):
    return LocalSkillCatalog(path.parent.parent, ["release-notes"], **kwargs)


def _call():
    return ModelResponse(tool_calls=[ToolCall("load_skill", {"name": "release-notes"}, "load")])


async def test_catalog_discloses_metadata_then_body(skill_file):
    catalog = _catalog(skill_file)
    assert catalog.metadata == (SkillMetadata("release-notes", "Draft release notes."),)
    (skill_file.parent.parent / "unregistered").mkdir()

    class Model:
        async def generate(self, messages, tools=(), *, system=None):
            (schema,) = tools
            assert "Draft release notes." in schema["description"]
            assert _BODY.strip() not in schema["description"]
            assert schema["parameters"]["properties"]["name"]["enum"] == ["release-notes"]
            if messages[-1].role == "user":
                return _call()
            assert messages[-1].role == "tool"
            assert messages[-1].content == _BODY
            return ModelResponse(text="done")

    agent = Agent("editor", model=Model(), tool_sets=catalog)
    result = await Runner.run(agent, "draft", context=SimpleNamespace(permissions={"skills:read"}))
    assert result.final_output == "done"


async def test_catalog_approval_and_permissions_precede_read(skill_file, monkeypatch):
    catalog = _catalog(skill_file, needs_approval=True)
    original = catalog._read
    reads = []

    def record(name, *, body):
        reads.append(body)
        return original(name, body=body)

    monkeypatch.setattr(catalog, "_read", record)
    agent = Agent(
        "editor",
        model=ScriptedModel([_call(), _call(), ModelResponse(text="done")]),
        tool_sets=catalog,
    )
    with pytest.raises(PermissionError, match="skills:read"):
        await Runner.run(agent, "draft")
    context = SimpleNamespace(permissions={"skills:read"})
    paused = await Runner.run(agent, "draft", context=context)
    assert paused.state.paused and reads == []
    result = await Runner.run(
        agent, ApprovalDecision("load", True), state=paused.state, context=context
    )
    assert result.final_output == "done" and reads == [True]


@pytest.mark.parametrize(
    ("frontmatter", "error"),
    [
        ("no frontmatter", "Missing"),
        ("---\n" + "x" * 16385, "oversized"),
        ("---\nname: [\n---\n", "Invalid"),
        (_HEADER.replace("release-notes", "other"), "match its directory"),
        (_HEADER.replace(">-\n  Draft release notes.", "''"), "description"),
    ],
)
def test_catalog_rejects_invalid_frontmatter(skill_file, frontmatter, error):
    skill_file.write_bytes(frontmatter.encode())
    with pytest.raises(SkillError, match=error):
        _catalog(skill_file)


def test_catalog_uses_explicit_unique_names(skill_file):
    root = skill_file.parent.parent
    assert LocalSkillCatalog(root, []).as_function_tools() == ()
    with pytest.raises(SkillError, match="Duplicate"):
        LocalSkillCatalog(root, ["release-notes", "release-notes"])
    with pytest.raises(SkillError, match="Invalid skill name"):
        LocalSkillCatalog(root, ["../release-notes"])


@pytest.mark.parametrize(
    ("replacement", "error"),
    [
        (None, "Cannot read"),
        (_HEADER.encode() + b"\xff", "Cannot read"),
        (_HEADER.encode() + b"x" * 65, "exceeds byte limit"),
        (_HEADER.replace("Draft", "Publish").encode(), "metadata changed"),
    ],
)
async def test_catalog_handles_body_errors(skill_file, replacement, error):
    (tool,) = _catalog(skill_file, max_body_bytes=64).as_function_tools()
    with pytest.raises(SkillError, match="Unknown"):
        await tool.invoke({"name": "../release-notes"})
    if replacement is None:
        skill_file.unlink()
    else:
        skill_file.write_bytes(replacement)
    with pytest.raises(SkillError, match=error):
        await tool.invoke({"name": "release-notes"})


async def test_catalog_rejects_replaced_symlink(skill_file, tmp_path):
    (tool,) = _catalog(skill_file).as_function_tools()
    target = tmp_path / "outside.md"
    skill_file.rename(target)
    try:
        skill_file.symlink_to(target)
    except OSError as exc:
        pytest.skip(f"Symlinks are unavailable: {exc}")
    with pytest.raises(SkillError, match="regular directory and file"):
        await tool.invoke({"name": "release-notes"})


@pytest.mark.skipif(os.name != "nt", reason="Directory junctions are Windows-specific")
async def test_catalog_rejects_replaced_junction(skill_file, tmp_path):
    (tool,) = _catalog(skill_file).as_function_tools()
    directory = skill_file.parent
    target = tmp_path / "replacement"
    directory.rename(target)
    subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(directory), str(target)],
        check=True,
        capture_output=True,
    )
    try:
        with pytest.raises(SkillError, match="regular directory and file"):
            await tool.invoke({"name": "release-notes"})
    finally:
        directory.rmdir()
