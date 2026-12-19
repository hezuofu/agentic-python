# Model Failover

Pass `FallbackModel(primary, backup)` as an agent model or register it in a
`ModelRegistry`. Candidates run in order, with the same messages, tool schemas,
and system instructions. Configure candidates that are approved to receive the
same data and support the agent's capabilities.

The default policy switches on timeouts, connection failures classified as
transient, and HTTP 408, 429, 500, 502, 503, or 504. Other failures propagate.
Use `retry_on` to classify your adapter's exceptions. Cancellation and model
refusals always propagate, including with a custom policy. If the chain is
exhausted, the final error propagates.

Streaming may switch before the first event. Once a candidate emits any event,
its failure ends the turn so the caller cannot receive a mixture of responses.
A candidate without a streaming interface contributes a complete response.
Native structured output requires schema support on every candidate.

The chain runs once per model call. Runner-level retries can invoke the entire
chain again. Run usage reflects the returned response. Providers may bill failed
attempts separately.

## Endpoint Circuit Breaking

Wrap each endpoint that needs independent health tracking with
`CircuitBreakerModel`. Reuse the wrapper across requests on one event loop.

```python
from agentic import CircuitBreakerModel, FallbackModel

model = FallbackModel(CircuitBreakerModel(primary, failure_threshold=3, cooldown=30), backup)
```

Eligible failures use the same classification as the default fallback policy.
Use `trip_on` for adapter-specific exceptions. Success and provider refusals
reset the failure count. Cancellation does not count as a failure. At the
threshold, the wrapper raises `ModelCircuitOpen` on new calls and the default
fallback policy advances to the next candidate.

After the cooldown, one request probes the endpoint. A successful probe
restores normal traffic. A failed probe generally restarts the cooldown.
An abandoned probe or a probe that encounters another open circuit releases
the probe slot for the next request. Native schema bindings share the endpoint's
circuit state. A stream failure can open the circuit for future requests even
when its current turn has already emitted output and cannot switch providers.

## Endpoint Concurrency

Share a `ConcurrencyLimitedModel` across agents and requests on the same event
loop to limit active calls. Bindings for native structured output share slots
with the original wrapper. A native stream holds its slot until it finishes or
the iterator closes. When all slots are busy, `ModelCapacityExceeded` triggers
the default fallback policy without affecting circuit health.

```python
from agentic import CircuitBreakerModel, ConcurrencyLimitedModel, FallbackModel

limited_primary = ConcurrencyLimitedModel(CircuitBreakerModel(primary), max_concurrency=4)
model = FallbackModel(limited_primary, backup)
```

Capacity is local to one wrapper and covers the lifetime of its awaited calls.
An adapter may continue work after cancellation, such as a blocking network
read running in a thread. Provider-side quotas must account for that work and
for calls from other processes or replicas.

```console
uv run --locked python examples/model_failover.py
```
