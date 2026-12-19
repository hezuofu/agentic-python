# Local Regression Benchmark

```sh
python -m agentic.testing.benchmark
python -m agentic.testing.benchmark --provider --env-file .env
```

The first command uses scripted model responses and needs no credentials. The
second uses the Chat Completions endpoint configured by `AGENT_MODEL_*`, sends
only synthetic fixture data, and needs `.[api]` for `--env-file`. Credentials
already present in the process environment take precedence. Do not use the
scripted run to compare model quality.

The versioned suite checks one-document retrieval, ordered multi-document
retrieval, and an approval-gated write to a temporary file. Each task needs
the right answer, observable tool evidence, and the expected tool trajectory.
Writing the wrong bytes fails even when the trajectory score passes. The suite
exposes no shell or network tools and can only access its disposable artifact
directory.
This is a project-specific regression suite, not a public benchmark score.

The command prints a JSON report with per-case scores and token usage reported
by the model. It exits nonzero for any execution error or when the pass rate
falls below `--min-pass-rate` (default `1.0`). Prompts, answers, provider errors,
and credentials are omitted. The offline run is also covered by pytest.

## Run Locally

```sh
uv run --locked --no-dev python -m agentic.testing.benchmark
```
