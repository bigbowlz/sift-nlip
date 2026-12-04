"""Test-only MCP store offering a tool that isn't in the fixture, as SIFT's wrapper adds
reply or expand_variables. STORE_CRASH=1 exits on any call."""

import json
import os

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

NOTE = types.Tool(
    name="note",
    description="Keep a note.",
    input_schema={
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
    },
)


async def main():
    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=[NOTE])

    async def call_tool(ctx, params):
        if os.environ.get("STORE_CRASH") == "1":
            os._exit(1)
        payload = {"result": {"noted": (params.arguments or {}).get("text")}}
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(payload))]
        )

    server = Server(
        "extra-tool-store", on_list_tools=list_tools, on_call_tool=call_tool
    )
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
