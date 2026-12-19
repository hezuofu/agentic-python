import argparse
import asyncio
import json
import os

from agentic import streamable_http_mcp_client


async def main(url: str, tool: str, arguments: dict):
    token = os.getenv("MCP_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else None
    async with streamable_http_mcp_client(url, headers=headers, allowed_tools={tool}) as client:
        tools = await client.list_tools()
        if not tools:
            raise SystemExit("The endpoint did not advertise the requested tool")
        print(json.dumps(await client.call_tool(tool, arguments), ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="List one allowlisted tool on a trusted MCP endpoint"
    )
    parser.add_argument("url")
    parser.add_argument("tool")
    parser.add_argument("--arguments", default="{}", help="JSON object passed to the tool")
    args = parser.parse_args()
    try:
        arguments = json.loads(args.arguments)
    except json.JSONDecodeError as exc:
        parser.error(str(exc))
    if not isinstance(arguments, dict):
        parser.error("--arguments must be a JSON object")
    asyncio.run(main(args.url, args.tool, arguments))
