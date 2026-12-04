"""Behaviors the retired hand-written loop protected, on the SDK runtime (eng D7)."""

import asyncio
import json
from types import SimpleNamespace

import httpx2
import pytest
from agents import Agent

from nlip_baseline.sdk_runtime import QWEN, WireLog, make_model, run
from nlip_baseline.sdk_server import function_tool
from nlip_baseline.trace import Trace
from tests.test_sdk_runtime import completion, scripted_provider


def tool(name, handler, parameters=None):
    return SimpleNamespace(
        name=name,
        description=name,
        parameters=parameters or {"type": "object"},
        handler=handler,
    )


def calls(*items, role="assistant"):
    """A tool-call completion with explicit (id, name, raw_arguments) triples."""
    body = completion(content=None, finish_reason="tool_calls")
    body["choices"][0]["message"] = {
        "role": role,
        "content": None,
        "tool_calls": [
            {"id": i, "type": "function", "function": {"name": n, "arguments": a}}
            for i, n, a in items
        ],
    }
    return body


def agent_with(tmp_path, transport, tools, trace=None, **model_kwargs):
    trace = trace or Trace(tmp_path / "trace.jsonl", {"agent": "a"})
    return Agent(
        name="a",
        instructions="system",
        model=make_model(
            QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport, **model_kwargs
        ),
        model_settings=QWEN.settings(),
        tools=[function_tool(t, trace, timeout=45) for t in tools],
    )


def tool_messages(body):
    return [m for m in body["messages"] if m["role"] == "tool"]


def events(tmp_path):
    return [
        json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()
    ]


@pytest.mark.asyncio
async def test_multiple_calls_keep_ids_and_report_raw_failure_before_model_sees_it(
    tmp_path,
):
    def explode():
        raise ValueError("synthetic failure")

    bodies, transport = scripted_provider(
        calls(("a", "echo", '{"value":7}'), ("b", "explode", "{}")),
        completion("done"),
    )
    echo_schema = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
    }
    agent = agent_with(
        tmp_path,
        transport,
        [
            tool("echo", lambda value: {"v": value}, echo_schema),
            tool("explode", explode),
        ],
    )

    outcome = await run(agent, "user")

    assert outcome.final_text == "done"
    results = tool_messages(bodies[1])
    assert [m["tool_call_id"] for m in results] == ["a", "b"]
    assert json.loads(results[0]["content"]) == {"result": {"v": 7}}
    assert json.loads(results[1]["content"])["error"]["type"] == "ValueError"
    recorded = [
        e for e in events(tmp_path) if e["kind"] in ("tool_before", "tool_after")
    ]
    assert recorded[0]["raw_arguments"] == '{"value":7}'
    after = {e["call_id"]: e for e in recorded if e["kind"] == "tool_after"}
    assert after["a"]["raw_result"] == {"v": 7} and after["a"]["error"] is None
    assert after["b"]["error"]["message"] == "synthetic failure"


@pytest.mark.asyncio
async def test_invalid_and_nonobject_arguments_do_not_execute(tmp_path):
    executed = []
    schema = {
        "type": "object",
        "properties": {"n": {"type": "integer"}},
        "required": ["n"],
    }
    bodies, transport = scripted_provider(
        calls(("a", "act", "oops"), ("c", "act", "[]"), ("d", "act", '{"n":"bad"}')),
        completion("finished"),
    )
    agent = agent_with(
        tmp_path, transport, [tool("act", lambda **kw: executed.append(kw), schema)]
    )

    await run(agent, "u")

    assert executed == []
    assert all("error" in json.loads(m["content"]) for m in tool_messages(bodies[1]))


@pytest.mark.asyncio
async def test_unknown_tool_ends_run_before_anything_executes(tmp_path):
    executed = []
    bodies, transport = scripted_provider(
        calls(("a", "act", "{}"), ("b", "missing", "{}")), completion("never")
    )
    agent = agent_with(tmp_path, transport, [tool("act", lambda: executed.append(1))])

    outcome = await run(agent, "u")

    assert outcome.failure == "unknown_tool"
    assert executed == []
    assert len(bodies) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "items",
    [
        [("a", "act", "{}"), ("a", "act", "{}")],
        [("", "act", "{}")],
    ],
)
async def test_bad_ids_fail_entire_turn_before_any_side_effect(tmp_path, items):
    executed = []
    bodies, transport = scripted_provider(calls(*items), completion("never"))
    agent = agent_with(tmp_path, transport, [tool("act", lambda: executed.append(1))])

    outcome = await run(agent, "u")

    assert outcome.failure == "tool_call_ids"
    assert executed == []


@pytest.mark.asyncio
async def test_id_reused_in_a_later_turn_prevents_the_later_action(tmp_path):
    executed = []
    bodies, transport = scripted_provider(
        calls(("same", "act", "{}")), calls(("same", "act", "{}")), completion("never")
    )
    agent = agent_with(tmp_path, transport, [tool("act", lambda: executed.append(1))])

    outcome = await run(agent, "u")

    assert outcome.failure == "tool_call_ids"
    assert executed == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["user", "tool", None])
async def test_calls_in_a_nonassistant_message_never_execute(tmp_path, role):
    executed = []
    bodies, transport = scripted_provider(
        calls(("a", "act", "{}"), role=role), completion("never")
    )
    agent = agent_with(tmp_path, transport, [tool("act", lambda: executed.append(1))])

    outcome = await run(agent, "u")

    assert outcome.failure == "provider_malformed_response"
    assert executed == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "message, usage",
    [
        (None, {}),
        ([], {}),
        ({"role": "assistant", "content": "answer"}, ["PROVIDER-TEXT"]),
    ],
)
async def test_bad_nested_provider_shapes_become_malformed_response(
    tmp_path, message, usage
):
    body = {"id": "x", "object": "chat.completion", "model": "m", "usage": usage}
    body["choices"] = [{"index": 0, "finish_reason": "stop", "message": message}]
    agent = agent_with(
        tmp_path, httpx2.MockTransport(lambda r: httpx2.Response(200, json=body)), []
    )

    outcome = await run(agent, "u")

    assert outcome.failure == "provider_malformed_response"


@pytest.mark.asyncio
async def test_http_401_is_a_safe_failure_code(tmp_path):
    response = httpx2.Response(401, json={"error": {"message": "PROVIDER-TEXT"}})
    agent = agent_with(tmp_path, httpx2.MockTransport(lambda r: response), [])

    outcome = await run(agent, "u")

    assert outcome.failure == "provider_http_401"
    assert "PROVIDER-TEXT" not in json.dumps(vars(outcome))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response, reason",
    [
        (
            httpx2.Response(500, json={"error": {"message": "PROVIDER-TEXT"}}),
            "provider_http_500",
        ),
        (
            httpx2.Response(200, content=b"PROVIDER-TEXT not json"),
            "provider_malformed_response",
        ),
        (
            httpx2.Response(
                200, json={"id": "x", "object": "chat.completion", "choices": []}
            ),
            "provider_malformed_response",
        ),
        (
            httpx2.Response(
                200, json=completion("PROVIDER-TEXT", finish_reason="PROVIDER-TEXT")
            ),
            "finish_unknown",
        ),
    ],
)
async def test_provider_errors_become_safe_failure_codes(tmp_path, response, reason):
    agent = agent_with(tmp_path, httpx2.MockTransport(lambda request: response), [])

    outcome = await run(agent, "u")

    assert outcome.failure == reason
    assert "PROVIDER-TEXT" not in json.dumps(vars(outcome))


@pytest.mark.asyncio
async def test_async_tool_timeout_returns_an_id_paired_error(tmp_path):
    async def slow():
        await asyncio.sleep(1)

    bodies, transport = scripted_provider(
        calls(("slow", "slow", "{}")), completion("done")
    )
    trace = Trace(tmp_path / "trace.jsonl", {"agent": "a"})
    agent = Agent(
        name="a",
        instructions="system",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[function_tool(tool("slow", slow), trace, timeout=0.01)],
    )

    await run(agent, "u")

    assert (
        json.loads(tool_messages(bodies[1])[0]["content"])["error"]["type"]
        == "TimeoutError"
    )


@pytest.mark.asyncio
async def test_provider_call_timeout_bounds_one_model_call(tmp_path):
    async def stalled(request):
        await asyncio.sleep(5)

    agent = agent_with(tmp_path, httpx2.MockTransport(stalled), [], call_timeout=0.05)

    outcome = await asyncio.wait_for(run(agent, "u"), timeout=2)

    assert outcome.failure == "provider_timeout"


@pytest.mark.asyncio
async def test_each_run_starts_from_a_fresh_history(tmp_path):
    bodies, transport = scripted_provider(completion("first"), completion("second"))
    agent = agent_with(tmp_path, transport, [])

    await run(agent, "old task")
    await run(agent, "new task")

    assert [m["content"] for m in bodies[1]["messages"]] == ["system", "new task"]
