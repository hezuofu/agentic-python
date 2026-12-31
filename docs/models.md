# Unified Model Entry

One place decides what a model route is: `ModelSpec`. A route is a stable name an
application or an API body may send; the vendor model, the protocol, the endpoint
and the parameters behind it stay operator-owned. Renaming a vendor model or
moving it to another endpoint does not change the route, so stored conversations
keep working.

The provider-neutral `Model` protocol and `ModelRouter` are defined in
`agentic.model`. The deterministic `ScriptedModel` test double is defined in
`agentic.testing`. Existing top-level, `agentic.agent`, `agentic.models` and
`agentic.protocol` imports remain as compatibility aliases.

```python
from agentic import Agent, AgentRuntime, ModelRouter, ModelSpec, SpecProvider

provider = SpecProvider(
    [
        ModelSpec(
            route="chat-default",
            model="gpt-5-mini",
            base_url="https://api.openai.test/v1",
            api_key_env="OPENAI_API_KEY",
        ),
        ModelSpec(
            route="claude",
            model="claude-sonnet-4-5",
            base_url="https://api.anthropic.test/v1",
            provider="anthropic",
            api_key_env="ANTHROPIC_API_KEY",
            params={"max_tokens": 4096},
        ),
        ModelSpec(
            route="reasoning",
            model="gpt-5",
            base_url="https://api.openai.test/v1",
            provider="responses",
            api_key_env="OPENAI_API_KEY",
            params={"max_output_tokens": 2048},
        ),
    ],
    default_route="chat-default",
)

router = ModelRouter(provider=provider)
runtime = AgentRuntime(Agent("assistant"), model_router=router)
```

`SpecProvider` builds each route at most once, resolves the default route when a
turn names none, and `await provider.aclose()` closes the adapters it built.
When a provider is attached through `ModelRouter`, `AgentRuntime.aclose()` closes
the provider, routed models and built adapters with shared deduplication. Runtime
resources are closed by default; pass externally managed objects in
`borrowed_resources=(provider,)` when the caller retains their lifecycle.

## Protocols

| `provider`         | Wire format                            | Endpoint       | Credential header   |
| ------------------ | -------------------------------------- | -------------- | ------------------- |
| `chat_completions` | Chat Completions                       | `/chat/completions` | `Authorization: Bearer` |
| `anthropic`        | Anthropic Messages                     | `/messages`    | `x-api-key`         |
| `responses`        | OpenAI Responses                       | `/responses`   | `Authorization: Bearer` |

All three adapters speak the wire format directly with the standard library and
use the same framework contracts: text, tool calls, tool results, streaming
deltas, refusals and usage accounting. `FallbackModel`, `CachedModel`,
`ConcurrencyLimitedModel` and `CircuitBreakerModel` wrap any of them.

Use `ChatCompletionsModel` and `ResponsesModel` in new code. The old names
`ChatCompletionsHTTPModel` and `ResponsesHTTPModel` remain importable as aliases
for the same classes. `AnthropicMessagesModel` is unchanged.

## Custom protocol adapters

Third-party HTTP(S) wire protocols can be added without changing `ModelSpec` or
its `build()` method. Implement `ModelAdapterFactory`, then explicitly register
an instance before constructing specs:

```python
from agentic import register_model_adapter

class CustomAdapterFactory:
    provider = "custom_protocol"
    params = frozenset({"timeout"})
    capabilities = {
        "streaming": False,
        "tools": False,
        "vision": False,
        "json_schema": False,
    }

    def validate_params(self, params):
        pass  # Add protocol-specific validation here.

    def build(self, spec, api_key):
        return CustomModel(spec.base_url, spec.model, api_key, **spec.params)

register_model_adapter(CustomAdapterFactory())
```

The factory declares supported parameter names and default capabilities.
`ModelSpec(provider="custom_protocol", ...)` then uses the same route
validation, parameter checks, capability overrides and `SpecProvider` caching as
the built-in protocols. Registration is process-wide and duplicate provider
names are rejected; packages are never scanned or imported automatically.

## Parameters per protocol

`params` keys and value types are validated against the protocol at spec
construction.

| Param | `chat_completions` | `anthropic` | `responses` |
| --- | :-: | :-: | :-: |
| `temperature` | ✓ | ✓ | ✓ |
| `max_tokens` | ✓ | ✓ (default `4096`) | |
| `max_output_tokens` | | | ✓ |
| `timeout` | ✓ | ✓ | ✓ |
| `max_response_bytes` | ✓ | ✓ | ✓ |
| `extra_headers` / `extra_body` | ✓ | ✓ | ✓ |
| `provider_name` | ✓ | | |
| `anthropic_version` | | ✓ | |
| `instructions` | | | ✓ |

## Capabilities

`spec.view()` reports the protocol defaults plus any per-spec override:

| Provider | streaming | tools | vision | json_schema |
| --- | :-: | :-: | :-: | :-: |
| `chat_completions` | ✓ | ✓ | | ✓ |
| `anthropic` | ✓ | ✓ | | |
| `responses` | ✓ | ✓ | | ✓ |

Image input is not advertised by default. The Anthropic and Responses adapters
currently encode text input only.

## Secrets

A spec carries either a literal `api_key` or the name of an environment variable
in `api_key_env`. The variable is read when the adapter is built, not when the
spec is constructed, so a rotated key is picked up on the next process start
without editing the catalog. Neither `ModelSpec` nor the adapters show the
literal API key in `repr()`.

## Run Locally

```sh
uv run --locked --no-dev --group test pytest tests/test_model_entry.py
```
