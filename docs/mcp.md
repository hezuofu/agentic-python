# Remote MCP Tools

Install the optional SDK with `pip install -e ".[mcp]"`. Connect to a trusted
Streamable HTTP endpoint from server-side configuration and scope the tools
the agent can use:

```python
from agentic import AgentRuntime, MCPToolProvider, ToolPlugin, streamable_http_mcp_client

async with streamable_http_mcp_client(
    mcp_url,
    headers={'Authorization': f'Bearer {mcp_token}'},
    allowed_tools={'lookup_order'},
) as client:
    async with AgentRuntime(agent, plugins=[ToolPlugin(MCPToolProvider(client))]) as runtime:
        result = await runtime.run('Look up order 123')
```

- Keep agent runs inside the connection context. The SDK negotiates the
  protocol, handles JSON/SSE responses, and manages the HTTP session. The
  adapter follows tool-list cursors up to `max_pages` and validates model
  arguments against each advertised schema before dispatch.
- Successful results preserve JSON `content` and `structuredContent` when
  present. Remote tool error results raise `MCPRemoteToolError`; the runner's
  `tool_error_handler` can replace them with model-visible text. The adapter
  does not retry tool calls. Configure HTTPS and credentials outside prompts;
  the headers example uses a pre-issued token, not an interactive OAuth flow.
- An allowlist limits discovery and execution, not the remote tool's side
  effects. Do not let model or user input choose the endpoint or credentials.
  Treat tool descriptions and outputs from the endpoint as untrusted data.

## Run Locally

```sh
uv run --locked --no-dev --extra mcp python examples/mcp_client.py http://127.0.0.1:8001/mcp lookup_order --arguments '{"id":"123"}'
```

This command expects a trusted MCP server bound to that address and a
`lookup_order` tool that accepts an `id` field. Set `MCP_TOKEN` if required.
