# Agentic Python

Agentic is a provider-neutral Python agent runtime with an optional FastAPI service.

## Quickstart

Run these commands from the repository root with uv and Python 3.10 or newer.

```sh
uv sync --locked --no-dev --extra api
uv run --locked --no-dev --extra api python examples/chat.py
uv run --locked --no-dev --extra api python examples/sse.py
uv run --locked --no-dev python -m agentic.testing.benchmark
```

Chat and SSE use a scripted model and synthetic input. Configure a provider
for interactive use by following the [HTTP service guide](http.md).

## Examples

| Example | Run from the repository root |
| --- | --- |
| JSON chat | `uv run --locked --no-dev --extra api python examples/chat.py` |
| SSE chat | `uv run --locked --no-dev --extra api python examples/sse.py` |
| MCP | [Call an allowlisted tool on a configured server](mcp.md#run-locally) |
| A2A | [Send a message to a configured peer](a2a.md#run-locally) |
| Durable approval | `uv run --locked --no-dev python examples/approval.py` |
| SQLite memory | `uv run --locked --no-dev python examples/memory.py` |

Run `uv run --locked --no-dev --group docs mkdocs serve` for a local preview.
Use `uv run --locked --no-dev --group docs mkdocs build --strict` to build the site.

## Verification

The locked test suite uses local protocol fixtures. Select external tests
explicitly with `pytest integration_tests -m integration` after installing the
`test` group and the appropriate extras. Set `AGENTIC_LIVE_MODEL=1` for the
provider tests, `AGENTIC_TEST_DOCKER_IMAGE` for Docker, or
`AGENTIC_TEST_TEMPORAL_ADDRESS` for Temporal. The provider tests send synthetic
inputs to the endpoint configured in `.env`.

CI compares mypy diagnostics with `scripts/mypy-baseline.json` and fails on
new diagnostics. When fixing existing errors, remove their obsolete entries.
