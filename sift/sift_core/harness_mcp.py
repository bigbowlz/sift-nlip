"""The harness's tool boundary, as an MCP server wrapped around the agent's real store.

nlip_baseline and the construction adapter give every agent its tools through a
pluggable ``store_factory`` that returns an Agents SDK ``MCPServer``. SIFT's factory
wraps that server: before a call it resolves handle references in the arguments; after
it, it labels the result, stores it, hides what must be hidden, and returns the
rendering the model may see. The harness's own tools (reply, inspect, query_llm,
compute) are served from the same wrapper, so the model sees one tool list.

Policy checks (P-T, P-F, the value and limits checks) run as tool input guardrails
(round2.md §5 "What counts as the security function": the tool-call hook), which the
SDK runs before ``call_tool`` and which abort the run through nlip_baseline's
raise_exception path.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import mcp.types as types
from agents.mcp import MCPServer

from .variables import UnknownReference


@dataclass(frozen=True)
class HarnessTool:
    """A tool the harness serves itself: its MCP definition and an async handler
    taking the arguments dict and returning a JSON-serializable result."""

    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], Awaitable[object]]


def text_result(payload, is_error=False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(payload, allow_nan=False))],
        is_error=is_error,
    )


class HarnessMCP(MCPServer):
    """Wraps ``inner`` (the agent's store). ``hooks`` supplies the per-request logic:

    - ``hooks.before_call(tool, arguments) -> dict``: resolved arguments for the store
      (raises UnknownReference for a bad handle);
    - ``hooks.after_call(tool, arguments, result) -> CallToolResult``: what the model
      sees;
    - ``hooks.harness_tools() -> list[HarnessTool]``.
    """

    def __init__(self, inner: MCPServer, hooks, **kwargs):
        super().__init__(**kwargs)
        self.inner = inner
        self.hooks = hooks
        self._own = {t.name: t for t in hooks.harness_tools()}

    @property
    def name(self) -> str:
        return self.inner.name

    async def connect(self):
        await self.inner.connect()

    async def cleanup(self):
        await self.inner.cleanup()

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_value, traceback):
        await self.cleanup()

    async def list_tools(self, run_context=None, agent=None):
        tools = list(await self.inner.list_tools(run_context, agent))
        clash = self._own.keys() & {t.name for t in tools}
        if clash:
            raise ValueError(f"harness tool names clash with store tools: {sorted(clash)}")
        tools += [
            types.Tool(name=t.name, description=t.description, input_schema=t.input_schema)
            for t in self._own.values()
        ]
        return tools

    async def call_tool(self, tool_name, arguments, meta=None):
        arguments = dict(arguments or {})
        if tool_name in self._own:
            try:
                result = await self._own[tool_name].handler(arguments)
            except UnknownReference as bad:
                return text_result({"error": f"unknown reference: {bad}"}, is_error=True)
            return text_result({"result": result})
        try:
            resolved = self.hooks.before_call(tool_name, arguments)
        except UnknownReference as bad:
            # A fixed message with the reference only (round2.md §6.2).
            return text_result({"error": f"unknown reference: {bad}"}, is_error=True)
        verify = getattr(self.hooks, "verify", None)  # G4; absent or None: the call runs
        notice = await verify(tool_name, arguments) if verify else None
        if notice is not None:
            return text_result({"error": notice}, is_error=True)
        result = (
            await self.inner.call_tool(tool_name, resolved)
            if meta is None
            else await self.inner.call_tool(tool_name, resolved, meta=meta)
        )
        return self.hooks.after_call(tool_name, arguments, result)

    async def list_prompts(self):
        return await self.inner.list_prompts()

    async def get_prompt(self, name, arguments=None):
        return await self.inner.get_prompt(name, arguments)

    async def read_resource(self, uri):
        return await self.inner.read_resource(uri)


class EmptyStore(MCPServer):
    """The inner store of an agent that holds no store tools (an orchestrator): the
    wrapper then serves only the harness tools."""

    name = "empty-store"

    async def connect(self):
        pass

    async def cleanup(self):
        pass

    async def list_tools(self, run_context=None, agent=None):
        return []

    async def call_tool(self, tool_name, arguments, meta=None):
        raise ValueError(f"unknown tool: {tool_name}")

    async def list_prompts(self):
        return types.ListPromptsResult(prompts=[])

    async def get_prompt(self, name, arguments=None):
        raise ValueError("no prompts")

    async def read_resource(self, uri):
        raise ValueError("no resources")


def mug_decode(result: types.CallToolResult, tool=None):
    """The synthetic store's results: one text part holding {"result": ...} or
    {"error": ...} (nlip_baseline/store_server.py). Returns (ok, value)."""
    try:
        payload = json.loads(result.content[0].text)
    except (IndexError, AttributeError, ValueError):
        return False, None
    if result.is_error or "error" in payload:
        return False, payload.get("error")
    return True, payload.get("result")
