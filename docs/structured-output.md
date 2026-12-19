# Native Structured Output

Use `JsonOutput(Answer, native=True)` on an agent, a run, or an `OutputPlugin`
when the model endpoint supports strict Chat Completions JSON Schema:

```python
from pydantic import BaseModel

from agentic import Agent, ChatCompletionsHTTPModel, JsonOutput, Runner

class Answer(BaseModel):
    total: int
    note: str | None  # Required field; null is allowed.

model = ChatCompletionsHTTPModel.from_env()
agent = Agent("calculator", model=model, output_codec=JsonOutput(Answer, native=True))
result = await Runner.run(agent, "What is 2 + 2?")
assert result.final_output.total == 4
```

Both normal and streamed requests send `response_format`. Tool turns still
work on endpoints that support tools with JSON Schema, and final answers are
validated locally before release. Invalid answers follow the existing repair
limit; explicit model refusals are not treated as malformed JSON. Root outputs
must be objects with required fields; open maps, defaulted fields, and tuples
are not supported in native mode. Endpoints may impose further restrictions.
Use the default `JsonOutput(Answer)` for models without native support; the
framework does not silently retry in prompt-only mode. Custom model adapters
can implement `agentic.models.StructuredOutputModel`.

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_native_output.py
```
