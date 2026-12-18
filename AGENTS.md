# Repository Guidelines

## Project Structure

- `src/agentic/` contains the provider-neutral Python agent framework. Keep framework logic here rather than in the API package.
- `src/api/` is the sibling FastAPI package for stateless JSON and SSE chat routes.
- `tests/` covers the core runtime, HTTP model integration, and MCP runtime. `frontend/` is a placeholder with no build, dev server, or assets.

## Development Commands

Python 3.10 or newer is required. Run these commands from the repository root:

- `uv run --no-project --python 3.11 --with-editable . --with pytest --with pytest-asyncio --with aiosqlite python -m pytest` runs the suite with an editable install. In an environment with those dependencies installed, use `python -m pytest`.
- `ruff check src tests` checks lint rules; `ruff format --check src tests` verifies formatting. Run `ruff format src tests` to apply formatting.
- `uv build` builds the wheel and source distribution using Hatchling.
- `pip install -e ".[api]"` installs the HTTP service. With `.env` configured, `python -m uvicorn api.main:create_app --factory --env-file .env` starts it on loopback.

## Coding Style

Use four-space indentation, `snake_case` for modules and functions, and `PascalCase` for classes. Follow Ruff's 100-character line length and keep code compatible with Python 3.10. Preserve the separation between the framework and the API layer.

## Testing and Delivery

Name files `test_*.py` and test functions `test_*`. Pytest runs async tests through `pytest-asyncio` in auto mode. Add deterministic regression tests for changed behavior and failure paths without requiring live provider credentials. Coverage is configured for both packages, with no numeric minimum. For module changes, define acceptance criteria up front and verify the full requested scope, including integration, error handling, tests, and documentation where applicable. Report any criteria you could not verify.

## Commits and Pull Requests

Use short, imperative commit subjects, such as `Organize src into api and agentic packages`. In pull requests, summarize the change, link related issues when available, and report verification commands and results. Include screenshots for visible UI changes.
