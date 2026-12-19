# A2A 1.0 Delegation

Install `pip install -e ".[a2a]"`. Use an application-configured RPC URL and
keep the connection open while calling the peer or running an agent:

```python
from agentic import A2ARegistry, A2AToolProvider, AgentRuntime, ToolPlugin, connect_a2a

async with connect_a2a(
    rpc_url, headers={'Authorization': f'Bearer {peer_token}'}, verify_card=verify_peer_card
) as peer:
    provider = A2AToolProvider(
        A2ARegistry().register(peer.as_agent('delegate')), needs_approval=True
    )
    async with AgentRuntime(agent, plugins=[ToolPlugin(provider)]) as runtime:
        result = await runtime.run('Delegate this task')
```

- The client discovers `/.well-known/agent-card.json` without sending RPC
  credentials. It requires the card to advertise the configured 1.0 JSON-RPC
  URL, does not follow redirects, and requires HTTPS except on loopback.
  For JWS verification, pass the SDK's `create_signature_verifier` configured
  with pinned keys and algorithms; do not fetch keys from a peer-supplied `jku`.
  Without a verifier, discovery does not authenticate card signatures.
- Direct callers can send or continue text messages, read/list/cancel tasks,
  send and subscribe over SSE, fetch the extended card, and manage push
  configurations for allowlisted HTTPS callback URLs. Use SDK request types
  for pagination, and close a partially consumed stream with `contextlib.aclosing`.
  Only text delegation is exposed to the model through `A2AToolProvider`.
- Persist the peer's returned task and context IDs for continuations. The
  client does not retry mutations, receive push callbacks, or interpret peer
  auth challenges. A transport error or local cancellation does not imply
  remote work stopped. Existing `A2AAgent` transports retain their legacy wire format.

## Run Locally

```sh
uv run --locked --no-dev --extra a2a python examples/a2a_client.py http://127.0.0.1:8002/rpc "Hello"
```

This command expects a trusted A2A peer with discovery and JSON-RPC enabled.
Set `A2A_TOKEN` if the peer requires authentication.
