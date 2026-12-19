# Local Agent Skills

`LocalSkillCatalog` exposes names and descriptions of application-registered skills
in the `load_skill` tool schema. When the model selects a skill, the runtime checks
tool permissions and any configured approval before reading its Markdown body.
The body enters the conversation as a tool result.

Install the `skills` extra with `pip install 'agentic-framework[skills]'`. Put each
skill in `<root>/<name>/SKILL.md` with YAML frontmatter and a Markdown body.

```markdown
---
name: release-notes
description: Summarize changes for a release announcement.
---

Group changes by user impact and call out migration steps.
```

Register the catalog via `Agent(..., tool_sets=catalog)` or `ToolPlugin(catalog)`.
Grant `skills:read` through the run context only for authorized callers. Set
`needs_approval=True` to require normal runtime approval. Select a separate catalog
for each tenant or trust boundary if their skill names or descriptions are private.
Registered metadata is visible to the model even when body access is denied.

The catalog accepts explicitly listed names and bounds each body to 64 KiB by
default. Build a new catalog to refresh metadata. Keep the skill root and its
ancestors application-owned and read-only to agents and tenants. The loader
returns Markdown only. Configure any companion resources or tools separately.

```console
uv run --locked --extra skills python examples/local_skills.py
```
