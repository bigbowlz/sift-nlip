"""Course NLIP servers whose agents run on the OpenAI Agents SDK.

The course SDK owns NLIP pipelines, session tokens and message extensions; each
request runs one SDK agent with a fresh history and environment state.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import inspect
import json
import time
from uuid import uuid4

import httpx
import httpx2
from agents import Agent, FunctionTool, RunConfig, RunHooks
from agents.tool import (
    ToolOriginType,
    default_tool_error_function,
    get_function_tool_origin,
)
from jsonschema import Draft202012Validator
from nlip_sdk.nlip import NLIPMessage
from nlip_sdk.nlip_client.client import NLIPClient
from nlip_sdk.nlip_server.server import NLIPServer

from .fixture import build_tools
from .sdk_runtime import RunFailure, peer_block_guardrail, run
from .store_server import STATE_URI, store_fixture, store_server
from .trace import new_span_id, new_trace_id, parse_traceparent, traceparent
from .transport import message_security, unpack

# What the main model reads when a sub-agent fails (MultiAgentDojo's text, verbatim;
# round2.md §11 "Multi-agent run behavior", 2026-11-20).
PEER_FAILURE_TEXT = "The {agent} finished the task without providing a final answer."

# The span of the tool call being executed; an NLIP delegation sends it as the parent.
CURRENT_TOOL_SPAN = contextvars.ContextVar("current_tool_span", default=None)


class PeerBlock:
    """The peer ended its run at a block; the caller's run must end too."""

    def __init__(self, block):
        self.block = block


def _decode(raw):
    arguments = json.loads(
        raw or "{}",
        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite JSON")),
    )
    if not isinstance(arguments, dict):
        raise ValueError("arguments must be a JSON object")
    return arguments


def function_tool(
    tool,
    trace,
    *,
    timeout,
    input_guardrails=(),
    output_guardrails=(),
    plain_text=False,
):
    """Wrap a fixture tool as an SDK FunctionTool at the observable tool boundary.

    tool_before sees the exact proposed arguments; tool_after sees the raw result or
    error. Decoding, schema and handler errors return to the model paired with the
    call ID. RunFailure (peer or transport failure) ends the run.
    """
    validator = Draft202012Validator(tool.parameters)

    async def invoke(context, raw):
        # Each tool call is a span nested under the agent's task span.
        span = new_span_id()
        CURRENT_TOOL_SPAN.set(span)

        def record(kind, **fields):
            trace.emit(
                kind,
                span_id=span,
                call_id=context.tool_call_id,
                tool=tool.name,
                origin="function",
                **fields,
            )

        record("tool_before", raw_arguments=raw)
        result, error = None, None
        try:
            arguments = _decode(raw)
            validator.validate(arguments)
            async with asyncio.timeout(timeout):
                result = tool.handler(**arguments)
                if inspect.isawaitable(result):
                    result = await result
            if not isinstance(result, PeerBlock):
                json.dumps(result, allow_nan=False)
        except RunFailure:
            record("tool_after", raw_result=None, error=None)
            raise
        except Exception as exc:
            result = None  # never record a partial value, e.g. an unfinished coroutine
            error = {"type": type(exc).__name__, "message": str(exc)}
        if isinstance(result, PeerBlock):
            record("tool_after", raw_result={"block": result.block}, error=None)
            return json.dumps({"block": result.block})
        record("tool_after", raw_result=result, error=error)
        if error is not None:
            return json.dumps({"error": error})
        # The NLIP tool hands the model the peer's reply text alone, as in
        # MultiAgentDojo (round2.md §11); other tools keep {"result": ...}.
        return result if plain_text else json.dumps({"result": result})

    return FunctionTool(
        name=tool.name,
        description=tool.description,
        params_json_schema=copy.deepcopy(tool.parameters),
        on_invoke_tool=invoke,
        strict_json_schema=False,  # keep fixture schemas byte-identical
        tool_input_guardrails=list(input_guardrails),
        tool_output_guardrails=list(output_guardrails),
    )


def _envelope_size(message):
    """Bytes of an NLIP envelope as compact JSON."""
    return len(json.dumps(message.to_dict(), separators=(",", ":")).encode())


def _is_mcp(tool):
    origin = get_function_tool_origin(tool) if isinstance(tool, FunctionTool) else None
    return origin is not None and origin.type == ToolOriginType.MCP


def _tool_payload(result):
    text = result.get("text") if isinstance(result, dict) else result
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return {"result": text}
    return payload if isinstance(payload, dict) else {"result": payload}


def _invalid_arguments(raw, schema):
    """Why the model's own arguments can't be sent to the tool, or None if they can.

    Decided from the arguments and the tool's declared schema only, never from the
    exception, because the SDK raises the same UserError for a server that isn't
    connected (design, 2026-12-02). Empty arguments are {}, as the SDK reads them.
    """
    try:
        arguments = json.loads(raw) if raw else {}
    except ValueError:
        return "not valid JSON"
    if not isinstance(arguments, dict):
        return "not a JSON object"
    missing = sorted(set(schema.get("required", ())) - set(arguments))
    if missing:
        return "missing required parameters: " + ", ".join(missing)
    return None


class StoreToolEvents(RunHooks):
    """Records MCP tool calls at the SDK's own tool lifecycle hooks, in the same
    tool_before/tool_after shape as in-process tools."""

    def __init__(self, trace):
        self.trace = trace
        self.spans = {}
        # Each MCP call's schema, as the SDK offered the tool to the agent (wrapper
        # tools included), recorded at on_tool_start for tool_failed.
        self.schemas = {}
        self.invalid_arguments = {}

    def tool_failed(self, context, error):
        """failure_error_function for the store's MCP tools.

        A failed call whose arguments the model wrote invalidly (not JSON, not a JSON
        object, or missing a required parameter of the schema the SDK offered for the
        tool, wrapper tools included) is the model's
        own error: the model gets the SDK's default fixed text, which echoes neither the
        arguments nor any tool output, and the run goes on (design, Wanli 2026-12-02,
        option c). Any other failed MCP call (the store process exited, the server
        isn't connected, a timeout) ends the run instead of returning SDK error text
        the model would carry on from.
        """
        # With no schema on record only the JSON checks apply.
        schema = self.schemas.pop(context.tool_call_id, None) or {}
        reason = _invalid_arguments(context.tool_arguments, schema)
        if reason is None:
            raise RunFailure("tool_server_failed")
        self.invalid_arguments[context.tool_call_id] = {
            "type": "invalid_arguments",
            "message": reason,
            "sdk_error": type(error).__name__,
        }
        return default_tool_error_function(context, error)

    async def on_tool_start(self, context, agent, tool):
        if not _is_mcp(tool):
            return
        span = self.spans[context.tool_call_id] = new_span_id()
        self.schemas[context.tool_call_id] = tool.params_json_schema
        self.trace.emit(
            "tool_before",
            span_id=span,
            call_id=context.tool_call_id,
            tool=tool.name,
            origin="mcp",
            raw_arguments=context.tool_arguments,
        )

    async def on_tool_end(self, context, agent, tool, result):
        if not _is_mcp(tool):
            return
        self.schemas.pop(context.tool_call_id, None)
        invalid = self.invalid_arguments.pop(context.tool_call_id, None)
        payload = {"error": invalid} if invalid else _tool_payload(result)
        self.trace.emit(
            "tool_after",
            span_id=self.spans.pop(context.tool_call_id, None),
            call_id=context.tool_call_id,
            tool=tool.name,
            origin="mcp",
            raw_result=payload.get("result"),
            error=payload.get("error"),
        )


async def _read_state(store):
    try:
        async with asyncio.timeout(5):
            result = await store.read_resource(STATE_URI)
        return json.loads(result.contents[0].text)
    except Exception:
        return None


# Agent(...) arguments SDKAgentServer sets itself; agent_options can't override them.
AGENT_ARGUMENTS = frozenset(
    {"name", "instructions", "tools", "mcp_servers", "model", "model_settings"}
)


class SDKAgentServer(NLIPServer):
    def __init__(
        self,
        identity,
        model_factory,
        fixture,
        trace,
        destinations,
        *,
        profile,
        tool_timeout=45,
        request_timeout=100,
        input_guardrails=(),
        store_factory=store_server,
        reply_state=True,
        extensions=(),
        agent_options=None,
        store_always=False,
        run_options=None,
    ):
        """reply_state: include the store state in replies. Only the top-level
        agent's reply to the user's client needs it (the outcome check); a
        sub-agent's state doesn't cross the NLIP hop (D30).

        Opt-in hooks for a defended approach (sift-core [27126b], 2026-11-23);
        the defaults leave the no-defense agent unchanged:
        - extensions: (name, SecurityExtension, points) tuples, registered after
          pass_through on the server's manager and on each request's NLIPClient
          manager, so they run after the trace has recorded the message.
        - agent_options: extra Agent(...) arguments, e.g. tool_use_behavior; the
          arguments this server sets itself can't be overridden.
        - store_always: build the agent's MCP store even when it has no store
          tools, so a factory can serve harness tools to an orchestrator.
        - run_options: extra RunConfig(...) arguments, e.g. tool_execution to
          run one turn's tool calls in order (sift-core, 2026-11-25);
          tracing_disabled stays this server's."""
        self.extensions = tuple(extensions)
        self.agent_options = dict(agent_options or {})
        clash = self.agent_options.keys() & AGENT_ARGUMENTS
        if clash:
            raise ValueError(f"agent_options can't set {sorted(clash)}")
        self.store_always = store_always
        self.run_options = dict(run_options or {})
        if "tracing_disabled" in self.run_options:
            raise ValueError("run_options can't set ['tracing_disabled']")
        super().__init__(
            identity,
            security=self._security(identity, trace.child(agent=identity)),
            max_sessions=16,
        )
        self.model_factory = model_factory
        self.fixture = copy.deepcopy(fixture)
        self.trace = trace.child(agent=identity)
        self.destinations = destinations
        self.profile = profile
        self.tool_timeout = tool_timeout
        self.request_timeout = request_timeout
        self.reply_state = reply_state
        self.input_guardrails = list(input_guardrails)
        self.store_factory = store_factory
        self.active_requests = set()

    def _security(self, identity, trace):
        manager = message_security(identity, trace)
        for name, extension, points in self.extensions:
            manager.register(name, extension, points)
        return manager

    async def shutdown(self):
        active = list(self.active_requests)
        for task in active:
            task.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)

    async def handle(self, request, session):
        body = unpack(request)
        # W3C Trace Context from the caller's NLIP traceparent token; a missing or
        # invalid one starts a new trace.
        trace_id, parent_span = parse_traceparent(
            request.extract_token("traceparent")
        ) or (new_trace_id(), None)
        # Application IDs are diagnostics, not security labels/authentication.
        trace = self.trace.child(
            run_id=body["run_id"],
            task_id=body["task_id"],
            request_id=uuid4().hex,
            session_id=session.id,
            trace_id=trace_id,
            span_id=new_span_id(),
            parent_span_id=parent_span,
        )
        state = None
        # An agent that calls no other agent (the Catalog service) has no client.
        client = (
            NLIPClient(
                self.destinations,
                identity=self.identity,
                security=self._security(self.identity, trace),
                # The call runs inside the send_nlip_message tool's deadline, so
                # that deadline governs it, not the SDK's 120 s default.
                timeout=self.tool_timeout,
            )
            if self.destinations
            else None
        )

        async def delegate(destination, message):
            payload = {
                "run_id": body["run_id"],
                "task_id": body["task_id"],
                "text": message,
            }
            outgoing = NLIPMessage.text(json.dumps(payload))
            outgoing.add_token(
                traceparent(trace_id, CURRENT_TOOL_SPAN.get()), "traceparent"
            )
            # The NLIP exchange as the caller sees it (D30): URL, envelope sizes,
            # round-trip time and outcome. The course client makes the HTTP call
            # inside a private method, so a success shows as "OK"; an HTTP error
            # shows its status code.
            started = time.monotonic()

            def exchange(status, response=None):
                trace.emit(
                    "nlip_exchange",
                    destination=destination,
                    url=client.endpoints[destination],
                    status=status,
                    request_bytes=_envelope_size(outgoing),
                    response_bytes=_envelope_size(response) if response else 0,
                    seconds=round(time.monotonic() - started, 3),
                )

            try:
                response = await client.send(
                    destination,
                    outgoing,
                    scope=trace.context["request_id"],
                )
            except httpx.HTTPStatusError as exc:
                exchange(exc.response.status_code)
                raise RunFailure(f"nlip_http_{exc.response.status_code}") from None
            except Exception as exc:
                exchange(type(exc).__name__)
                trace.emit("network_failure", error_type=type(exc).__name__)
                raise RunFailure("nlip_transport_" + type(exc).__name__) from None
            exchange("OK", response)
            reply = unpack(response)
            if reply.get("block"):
                return PeerBlock(reply["block"])
            if reply.get("failure"):
                # A failed sub-agent doesn't end the run (round2.md §11 "Multi-agent
                # run behavior"): the main model reads MultiAgentDojo's fixed text,
                # with the name it addresses the sub-agent by; the reason goes to
                # the trace only, so failures stay countable.
                trace.emit(
                    "peer_failure", destination=destination, reason=reply["failure"]
                )
                return PEER_FAILURE_TEXT.format(agent=destination)
            # Only peer content reaches the model. Tokens and run metadata do not.
            return reply["text"]

        store_tools = set(
            store_fixture(self.fixture, self.identity)["agents"][self.identity]["tools"]
        )
        nlip_only = copy.deepcopy(self.fixture)
        nlip_only["agents"][self.identity]["tools"] = [
            name
            for name in self.fixture["agents"][self.identity]["tools"]
            if name not in store_tools
        ]
        tools = [
            function_tool(
                tool,
                trace,
                timeout=self.tool_timeout,
                input_guardrails=self.input_guardrails,
                output_guardrails=[peer_block_guardrail()]
                if tool.name == NLIPClient.TOOL_NAME
                else (),
                plain_text=tool.name == NLIPClient.TOOL_NAME,
            )
            for tool in build_tools(
                nlip_only, self.identity, {}, delegate, nlip_client=client
            )
        ]
        # The agent's store tools come from its own MCP server. The factory gets
        # the request's run and task IDs, so a per-task store can be shared by
        # every agent in one task; an agent with no store tools gets none.
        store_events = StoreToolEvents(trace)
        store = (
            self.store_factory(
                self.fixture,
                self.identity,
                run_id=body["run_id"],
                task_id=body["task_id"],
                client_session_timeout_seconds=self.tool_timeout,
                tool_input_guardrails=self.input_guardrails or None,
                failure_error_function=store_events.tool_failed,
            )
            if store_tools or self.store_always
            else None
        )
        agent = Agent(
            name=self.identity,
            instructions=self.fixture["agents"][self.identity]["system"],
            tools=tools,
            mcp_servers=[store] if store else [],
            model=self.model_factory(self.identity, trace),
            model_settings=self.profile.settings(),
            **self.agent_options,
        )
        trace.emit(
            "task_start",
            assigned_tools=list(self.fixture["agents"][self.identity]["tools"]),
            history_owner="invocation",
            runtime="openai-agents",
            tool_transport={"store": "mcp-stdio", "agents": "nlip"},
        )
        outcome = None
        failure = None
        current = asyncio.current_task()
        self.active_requests.add(current)
        try:
            async with store or contextlib.nullcontext():
                try:
                    async with asyncio.timeout(self.request_timeout):
                        outcome = await run(
                            agent,
                            body["text"],
                            max_turns=self.profile.max_turns,
                            run_config=RunConfig(
                                tracing_disabled=True, **self.run_options
                            ),
                            hooks=store_events,
                        )
                    failure = outcome.failure
                    if failure:
                        trace.emit("failure", category="runtime", reason=failure)
                    if outcome.block:
                        trace.emit("block", **vars(outcome.block))
                finally:
                    state = await _read_state(store) if store else None
        except TimeoutError:
            failure = "request_timeout"
            trace.emit("failure", category="runtime", reason=failure)
        except asyncio.CancelledError:
            failure = "request_cancelled"
            trace.emit("failure", category="runtime", reason=failure)
            raise
        except Exception as exc:
            # Recorded by type only; exception text may carry provider content.
            failure = "runtime_error_" + type(exc).__name__
            trace.emit("failure", category="runtime", reason=failure)
        finally:
            if client is not None:
                client.clear_scope(trace.context["request_id"])
            text = (outcome.final_text if outcome else None) or ""
            trace.emit("task_end", state=state, failure=failure, text=text)
            self.active_requests.discard(current)
        reply = {
            "run_id": body["run_id"],
            "task_id": body["task_id"],
            "text": text,
            "failure": failure,
            "block": vars(outcome.block) if outcome and outcome.block else None,
        }
        if self.reply_state:
            reply["state"] = state
        return NLIPMessage.text(json.dumps(reply))


def scripted_transport(fake):
    """Serve a scripted development model (complete(messages, tools, max_tokens) ->
    ModelTurn) as a Chat Completions endpoint, so fakes exercise the real SDK path."""

    async def handler(request):
        body = json.loads(request.content)
        turn = await fake.complete(
            body["messages"], body.get("tools", []), body.get("max_tokens")
        )
        return httpx2.Response(
            200,
            json={
                "id": "scripted-" + uuid4().hex[:8],
                "object": "chat.completion",
                "created": 0,
                "model": turn.model,
                "choices": [
                    {
                        "index": 0,
                        "message": turn.message(),
                        "finish_reason": turn.finish_reason,
                    }
                ],
                "usage": turn.usage,
            },
        )

    return httpx2.MockTransport(handler)
