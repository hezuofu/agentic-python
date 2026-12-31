# Repository Guidelines

## Project Structure

- `src/agentic/` contains the provider-neutral Python agent framework. Keep framework logic here rather than in the API package.
- `src/api/` is the sibling FastAPI package. Wire services in `main.py`, share authentication in `dependencies.py`, declare endpoints in `routers/`, define Pydantic request and response models in `schemas/`, and keep runtime coordination and persistence in `services/`.
- `tests/` covers the runtime and loopback protocols. `integration_tests/` covers external services. `docs/` and `examples/` contain the site sources and runnable samples. `frontend/` is the independent React, TypeScript, and Vite workspace.

## User Data Ownership

- Each authenticated user has one implicit private area, like a personal root folder. A workspace is an internal data boundary, not a separate domain entity or a user-facing feature. Do not add workspace creation, listing, switching, or management.
- Projects, conversations, tasks, generated artifacts, and knowledge documents belong to that user's area. Projects organize data inside the area; they are not isolation boundaries. Conversations without a project still belong to their user.
- Derive ownership and access from the authenticated `(tenant_id, subject)` on the server. Do not accept a client-supplied `workspace_id` to select or authorize the user's area. Internal names such as `WorkspaceStore` do not imply a separate workspace entity.

## Development Commands

Python 3.10 or newer is required. Run these commands from the repository root:

- `uv run --locked --group test --extra api --extra a2a --extra mcp --extra docker --extra temporal --extra otel pytest` runs the default suite. Pass `integration_tests/` explicitly and configure the service required by the selected tests.
- `ruff check src tests integration_tests examples scripts` checks lint rules. Use `ruff format --check` with the same paths to verify formatting.
- `uv run --locked --no-dev --group docs mkdocs build --strict` builds the documentation.
- `uv build` builds the wheel and source distribution using Hatchling.
- `pip install -e ".[api]"` installs the HTTP service. With `.env` configured, `python -m uvicorn api.main:create_app --factory --env-file .env` starts it on loopback.
- In `frontend/`, run `npm ci`, `npm run lint`, `npm run format:check`, and `npm run build`. With Chromium installed through Playwright, `npm test` exercises the built client against a loopback FastAPI service.

## Coding Style

Use four-space indentation, `snake_case` for modules and functions, and `PascalCase` for classes. Follow Ruff's 100-character line length and keep code compatible with Python 3.10. Preserve the separation between the framework and the API layer.

## Design Principles

- **Object-oriented:** Use classes to encapsulate state, behavior, and resource lifecycles. Define dependencies through explicit interfaces and prefer composition over inheritance. Keep stateless helpers as functions.
- **Modular:** Give each module a clear responsibility and a small public API. Keep dependency direction explicit and avoid circular imports and coupling to implementation details.
- **Plugin-based:** Put optional integrations and replaceable behavior behind existing extension points such as `RuntimePlugin`, `RuntimeComponents`, or `ToolProvider`. Inject or register implementations explicitly; keep provider-specific code out of `Runner`.

## Testing and Delivery

Name files `test_*.py` and test functions `test_*`. Pytest runs async tests through `pytest-asyncio` in auto mode. Add deterministic regression tests for changed behavior and failure paths without requiring live provider credentials. Coverage is configured for both packages, with no numeric minimum. For module changes, define acceptance criteria up front and verify the full requested scope, including integration, error handling, tests, and documentation where applicable. Report any criteria you could not verify.

## Commits and Pull Requests

Use a short, imperative subject and a detailed body for every commit. Record what changed and where, why it changed, and any behavior, compatibility, or configuration impact. Include verification commands and results, and state what was not verified. Do not rely on the subject alone.

Never include `Co-Authored-By` anywhere in a commit message, regardless of capitalization. Check the full message when creating or amending a commit, including any automatically generated trailers.

In pull requests, summarize the change, link related issues when available, and report verification commands and results. Include screenshots for visible UI changes.
