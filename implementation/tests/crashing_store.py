"""Test-only MCP store: lists the agent's fixture tools, then exits on any call."""

import json
import os

import anyio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from nlip_baseline.store_server import store_fixture


async def main():
    agent = os.environ["STORE_AGENT"]
    fixture = store_fixture(json.loads(os.environ["STORE_FIXTURE"]), agent)
    definitions = [(n, fixture["tools"][n]) for n in fixture["agents"][agent]["tools"]]

    async def list_tools(ctx, params):
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=n, description=d["description"], input_schema=d["parameters"]
                )
                for n, d in definitions
            ]
        )

    async def call_tool(ctx, params):
        os._exit(1)

    server = Server("crashing-store", on_list_tools=list_tools, on_call_tool=call_tool)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
