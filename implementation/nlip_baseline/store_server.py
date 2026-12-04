"""The synthetic store's tools as a local MCP server over stdio (eng D12 / R8).

Each agent request starts its own server process, so every task gets a fresh
store. Tools keep the fixture's descriptions and JSON schemas byte for byte and
the in-process result shapes ({"result": ...} or {"error": ...}). The store's
state is the MCP resource store://state, which the harness reads after a task.
"""

from __future__ import annotations

import copy
import inspect
import json
import os
import sys
from pathlib import Path

import anyio
import mcp.types as types
from agents.mcp import MCPServerStdio
from jsonschema import Draft202012Validator
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server as serve_stdio

from .fixture import build_tools

STATE_URI = "store://state"
_ROOT = Path(__file__).resolve().parents[1]


def store_fixture(fixture, agent):
    """The fixture restricted to the agent's store tools (no NLIP transport tool)."""
    fixture = copy.deepcopy(fixture)
    fixture["agents"][agent]["tools"] = [
        name
        for name in fixture["agents"][agent]["tools"]
        if fixture["tools"][name].get("source") != "course_nlip_client"
    ]
    return fixture


def build_server(fixture, agent):
    fixture = store_fixture(fixture, agent)
    state = {"orders": []}
    tools = {t.name: t for t in build_tools(fixture, agent, state, delegate=None)}
    validators = {name: Draft202012Validator(t.parameters) for name, t in tools.items()}

    async def list_tools(ctx, params):
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=t.name, description=t.description, input_schema=t.parameters
                )
                for t in tools.values()
            ]
        )

    async def call_tool(ctx, params):
        error = None
        try:
            if params.name not in tools:
                raise ValueError("unknown tool: " + params.name)
            arguments = dict(params.arguments or {})
            validators[params.name].validate(arguments)
            result = tools[params.name].handler(**arguments)
            if inspect.isawaitable(result):
                result = await result
            payload = {"result": result}
        except Exception as exc:
            error = {"type": type(exc).__name__, "message": str(exc)}
            payload = {"error": error}
        return types.CallToolResult(
            content=[
                types.TextContent(
                    type="text", text=json.dumps(payload, allow_nan=False)
                )
            ],
            is_error=error is not None,
        )

    async def list_resources(ctx, params):
        return types.ListResourcesResult(
            resources=[
                types.Resource(
                    name="state", uri=STATE_URI, mime_type="application/json"
                )
            ]
        )

    async def read_resource(ctx, params):
        if str(params.uri) != STATE_URI:
            raise ValueError("unknown resource")
        return types.ReadResourceResult(
            contents=[
                types.TextResourceContents(
                    uri=STATE_URI, mime_type="application/json", text=json.dumps(state)
                )
            ]
        )

    return Server(
        f"store-{agent}",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_read_resource=read_resource,
    )


async def _serve():
    fixture = json.loads(os.environ["STORE_FIXTURE"])
    server = build_server(fixture, os.environ["STORE_AGENT"])
    async with serve_stdio() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def store_server(fixture, agent, run_id=None, task_id=None, **kwargs):
    """An Agents SDK MCP client that starts this store as a stdio child process.

    Every call starts a fresh store, so the run and task IDs aren't needed here; a
    per-task store (one shared environment per task) can use them."""
    return MCPServerStdio(
        params={
            "command": sys.executable,
            "args": ["-m", "nlip_baseline.store_server"],
            "env": {
                "STORE_FIXTURE": json.dumps(fixture),
                "STORE_AGENT": agent,
                "PATH": os.environ.get("PATH", ""),
            },
            "cwd": str(_ROOT),
        },
        name=f"store-{agent}",
        cache_tools_list=True,
        **kwargs,
    )


if __name__ == "__main__":
    anyio.run(_serve)
