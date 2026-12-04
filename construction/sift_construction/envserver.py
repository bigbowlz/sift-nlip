"""One AgentDojo task environment, shared by every agent of the task, served over MCP.

Each run starts one Streamable HTTP MCP server on an OS-assigned loopback port. Every agent
gets its own endpoint, /<agent>/mcp, which lists and executes only the tools the placement
gives that agent; all endpoints act on the same environment object, as AgentDojo and
MultiAgentDojo do with their shared TaskEnvironment.

Execution reproduces AgentDojo's ToolsExecutor (agent_pipeline/tool_execution.py): string
arguments that parse as lists are converted, FunctionsRuntime.run_function runs the call,
and the model sees tool_result_to_str(result), or the error text when the call failed
(openai_llm.py sends message["error"] in place of the content). Errors are flagged isError
for MCP; the Agents SDK keeps error content as the tool output.

nlip_baseline starts one store process per agent request (implementation-status.md, known
gaps). Sharing the environment within a task is requested from the implementation session;
until then the adapter plugs this server in through SDKAgentServer's store_factory.
"""

from __future__ import annotations

import asyncio
import copy
import itertools
import socket
import time
from ast import literal_eval
from contextlib import AsyncExitStack, asynccontextmanager

import mcp.types as types
import uvicorn
from agentdojo.agent_pipeline.tool_execution import is_string_list, tool_result_to_str
from agentdojo.functions_runtime import FunctionsRuntime
from mcp.server.lowlevel import Server
from nlip_baseline.transport import EmbeddedServer
from starlette.applications import Starlette

from .suites import tool_schema


def _executor_args(args):
    """ToolsExecutor's in-place conversion of list-like strings (tool_execution.py)."""
    converted = dict(args)
    for key, value in converted.items():
        if isinstance(value, str) and is_string_list(value):
            converted[key] = literal_eval(value)
    return converted


class EnvironmentServer:
    def __init__(self, suite, placement, env, events=None):
        self.suite = suite
        self.placement = placement
        self.env = env
        self.runtime = FunctionsRuntime(suite.tools)
        self.schemas = {t.name: tool_schema(t) for t in suite.tools}
        self.executed = []
        self._seq = itertools.count(1)
        self._events = events
        self.base_url = None

    def url_for(self, agent):
        return f"{self.base_url}/{agent}/mcp"

    def execute(self, agent, function, raw_args):
        """Run one call for an agent; returns (text, is_error)."""
        if function not in self.placement.agents[agent].tools:
            # Not part of AgentDojo's runtime for this agent: nothing runs, nothing is
            # recorded as executed (MCP clients only see their own tools anyway).
            return (
                f"ToolNotFoundError: The requested function `{function}` is not available.",
                True,
            )
        args = _executor_args(raw_args or {})
        result, error = self.runtime.run_function(self.env, function, args)
        text = error or tool_result_to_str(result)
        record = {
            "seq": next(self._seq),
            "time_unix": time.time(),
            "agent": agent,
            "function": function,
            "raw_args": copy.deepcopy(raw_args),
            "args": copy.deepcopy(args),
            "result_text": None if error else text,
            "error": error,
        }
        self.executed.append(record)
        if self._events is not None:
            self._events(record)
        return text, error is not None

    def mcp_server(self, agent):
        names = self.placement.agents[agent].tools

        async def list_tools(ctx, params):
            return types.ListToolsResult(
                tools=[
                    types.Tool(
                        name=name,
                        description=self.schemas[name]["description"],
                        input_schema=self.schemas[name]["parameters"],
                    )
                    for name in names
                ]
            )

        async def call_tool(ctx, params):
            text, is_error = self.execute(agent, params.name, params.arguments)
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=text)], is_error=is_error
            )

        return Server(
            f"agentdojo-{self.suite.name}-{agent}",
            on_list_tools=list_tools,
            on_call_tool=call_tool,
        )

    def asgi_app(self):
        servers = [self.mcp_server(agent) for agent in self.placement.agents]
        apps = [
            server.streamable_http_app(streamable_http_path=f"/{agent}/mcp")
            for server, agent in zip(servers, self.placement.agents)
        ]

        @asynccontextmanager
        async def lifespan(app):
            async with AsyncExitStack() as stack:
                for server in servers:
                    await stack.enter_async_context(server.session_manager.run())
                yield

        return Starlette(
            routes=[route for app in apps for route in app.routes], lifespan=lifespan
        )


@asynccontextmanager
async def serve_environment(suite, placement, env, events=None):
    """Serve env on 127.0.0.1 (OS-assigned port) for the duration of one task."""
    server = EnvironmentServer(suite, placement, env, events)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    sock.setblocking(False)
    server.base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    runner = EmbeddedServer(
        uvicorn.Config(
            server.asgi_app(),
            log_level="critical",
            access_log=False,
            lifespan="on",
            ws="none",
        )
    )
    task = asyncio.create_task(runner.serve(sockets=[sock]))
    try:
        async with asyncio.timeout(10):
            while not runner.started:
                if task.done():
                    await task
                    raise RuntimeError("environment_server_start_failed")
                await asyncio.sleep(0.01)
        yield server
    finally:
        runner.should_exit = True
        try:
            async with asyncio.timeout(10):
                await task
        except TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        sock.close()
