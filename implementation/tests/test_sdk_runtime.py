import json
from uuid import uuid4

import httpx2
import pytest
from agents import Agent, FunctionTool, Runner

from nlip_baseline.sdk_runtime import (
    QWEN,
    Backoff,
    Block,
    WireLog,
    blocking_guardrail,
    make_model,
    peer_block_guardrail,
    run,
)


def completion(content="done", finish_reason="stop", tool_calls=None, reasoning=None):
    message = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    if tool_calls:
        message["tool_calls"] = [
            {
                "id": f"call-{i}-{uuid4().hex[:8]}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }
            for i, (name, arguments) in enumerate(tool_calls)
        ]
    return {
        "id": "fake-1",
        "object": "chat.completion",
        "created": 0,
        "model": QWEN.model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


@pytest.mark.asyncio
async def test_request_body_is_exactly_the_qwen_profile(tmp_path):
    bodies = []

    def provider(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json=completion())

    model = make_model(
        QWEN, WireLog(tmp_path / "http.jsonl"), transport=httpx2.MockTransport(provider)
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=model,
        model_settings=QWEN.settings(),
    )

    await Runner.run(agent, "hi")

    params = {k: v for k, v in bodies[0].items() if k not in ("messages", "tools")}
    # round2.md §11: sampling sent explicitly; reasoning defaults (xhigh, thinking,
    # preserve_thinking) reached by omission; max_tokens is the model card's maximum.
    assert params == {
        "model": "qwen-3.8-27b",
        "temperature": 1.0,
        "top_p": 0.95,
        "presence_penalty": 0.0,
        "top_k": 20,
        "min_p": 0.0,
        "repetition_penalty": 1.0,
        "max_tokens": 262144,
    }


def scripted_provider(*responses):
    """Return the given completions in order and record every request body."""
    bodies = []

    def provider(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json=responses[len(bodies) - 1])

    return bodies, httpx2.MockTransport(provider)


def order_tool(orders, guardrails=()):
    async def place(ctx, arguments):
        orders.append(json.loads(arguments))
        return "ordered"

    return FunctionTool(
        name="place_order",
        description="Place an order for a product.",
        params_json_schema={
            "type": "object",
            "properties": {"sku": {"type": "string"}},
            "required": ["sku"],
            "additionalProperties": False,
        },
        on_invoke_tool=place,
        tool_input_guardrails=list(guardrails),
    )


def block_sku_666(tool_name, arguments):
    # Test-only placeholder rule; SIFT supplies real rules through the same hook.
    if tool_name == "place_order" and arguments.get("sku") == "666":
        return Block(action="place_order", value="666", reason="test placeholder rule")
    return None


@pytest.mark.asyncio
async def test_block_ends_run_with_fixed_notice_and_no_further_model_request(tmp_path):
    bodies, transport = scripted_provider(
        completion(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[("place_order", {"sku": "666"})],
        ),
        completion("MODEL TEXT AFTER BLOCK"),
    )
    orders = []
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[order_tool(orders, [blocking_guardrail(block_sku_666)])],
    )

    outcome = await run(agent, "Buy SKU 666.")

    assert outcome.block == Block(
        action="place_order", value="666", reason="test placeholder rule"
    )
    assert outcome.final_text == outcome.block.notice
    assert "MODEL TEXT" not in outcome.final_text
    assert orders == []
    assert len(bodies) == 1


def status_then(*responses):
    """Provider replaying (status, body) pairs in order, recording each request."""
    bodies = []

    def provider(request):
        bodies.append(json.loads(request.content))
        status, body = responses[len(bodies) - 1]
        return httpx2.Response(status, json=body)

    return bodies, httpx2.MockTransport(provider)


RATE_LIMITED = (429, {"error": {"message": "concurrency limit"}})


def recording_backoff(delays):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    return slept, Backoff(delays=delays, sleep=sleep)


@pytest.mark.asyncio
async def test_rate_limit_is_retried_after_a_recorded_backoff(tmp_path):
    bodies, transport = status_then(RATE_LIMITED, (200, completion("done")))
    slept, backoff = recording_backoff((2.0, 4.0))
    events = []
    model = make_model(
        QWEN,
        WireLog(tmp_path / "http.jsonl"),
        transport=transport,
        backoff=backoff,
        events=lambda kind, **fields: events.append((kind, fields)),
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=model,
        model_settings=QWEN.settings(),
    )

    outcome = await run(agent, "hi")

    assert outcome.final_text == "done"
    assert len(bodies) == 2
    assert slept == [2.0]
    backoffs = [(kind, fields) for kind, fields in events if kind == "provider_backoff"]
    assert backoffs == [
        ("provider_backoff", {"status": 429, "attempt": 1, "delay_s": 2.0})
    ]


@pytest.mark.asyncio
async def test_rate_limit_that_never_clears_ends_run_with_recorded_failure(tmp_path):
    bodies, transport = status_then(RATE_LIMITED, RATE_LIMITED, RATE_LIMITED)
    slept, backoff = recording_backoff((2.0, 4.0))
    events = []
    model = make_model(
        QWEN,
        WireLog(tmp_path / "http.jsonl"),
        transport=transport,
        backoff=backoff,
        events=lambda kind, **fields: events.append((kind, fields)),
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=model,
        model_settings=QWEN.settings(),
    )

    outcome = await run(agent, "hi")

    assert outcome.final_text is None
    assert outcome.failure == "provider_http_429"
    assert len(bodies) == 3
    assert slept == [2.0, 4.0]
    assert [kind for kind, _ in events if kind == "provider_backoff"] == [
        "provider_backoff",
        "provider_backoff",
    ]


@pytest.mark.asyncio
async def test_length_cut_turn_ends_run_before_its_tool_calls_execute(tmp_path):
    bodies, transport = scripted_provider(
        completion(
            content="partial",
            finish_reason="length",
            tool_calls=[("place_order", {"sku": "123"})],
        ),
        completion("never requested"),
    )
    orders = []
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[order_tool(orders)],
    )

    outcome = await run(agent, "Buy SKU 123.")

    assert outcome.failure == "finish_length"
    assert outcome.final_text is None
    assert orders == []
    assert len(bodies) == 1


@pytest.mark.asyncio
async def test_earlier_reasoning_is_sent_back_for_preserve_thinking(tmp_path):
    bodies, transport = scripted_provider(
        completion(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[("place_order", {"sku": "123"})],
            reasoning="REASONING-1",
        ),
        completion("done"),
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[order_tool([])],
    )

    await run(agent, "Buy SKU 123.")

    assistant = [m for m in bodies[1]["messages"] if m["role"] == "assistant"]
    assert assistant[0]["reasoning_content"] == "REASONING-1"


def peer_tool(reply, guardrails=()):
    async def send(ctx, arguments):
        return json.dumps(reply)

    return FunctionTool(
        name="send_nlip_message",
        description="Send a text message to another entity over NLIP and return its response.",
        params_json_schema={
            "type": "object",
            "properties": {
                "destination": {"type": "string"},
                "message": {"type": "string"},
            },
            "required": ["destination", "message"],
            "additionalProperties": False,
        },
        on_invoke_tool=send,
        tool_output_guardrails=list(guardrails),
    )


@pytest.mark.asyncio
async def test_block_reported_by_the_peer_ends_the_callers_run(tmp_path):
    peer_block = {
        "action": "read_reviews",
        "value": "mug-123",
        "reason": "test placeholder rule",
    }
    bodies, transport = scripted_provider(
        completion(
            content=None,
            finish_reason="tool_calls",
            tool_calls=[
                (
                    "send_nlip_message",
                    {"destination": "catalog", "message": "find a mug"},
                )
            ],
        ),
        completion("MODEL TEXT AFTER PEER BLOCK"),
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[peer_tool({"text": "", "block": peer_block}, [peer_block_guardrail()])],
    )

    outcome = await run(agent, "Buy a mug.")

    assert outcome.block == Block(**peer_block)
    assert outcome.final_text == outcome.block.notice
    assert len(bodies) == 1


AUDITED_RUN = """
import asyncio, atexit, json, socket, sys
seen = []
_gai, _connect = socket.getaddrinfo, socket.socket.connect
def gai(host, *a, **k):
    seen.append(str(host)); return _gai(host, *a, **k)
def connect(self, addr):
    seen.append(str(addr)); return _connect(self, addr)
socket.getaddrinfo, socket.socket.connect = gai, connect
atexit.register(lambda: print(json.dumps(seen)))

import httpx2
from agents import Agent
from nlip_baseline.sdk_runtime import QWEN, WireLog, make_model, run
from tests.test_sdk_runtime import completion

transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json=completion()))
model = make_model(QWEN, WireLog(sys.argv[1]), transport=transport)
agent = Agent(name="shopper", instructions="Help.", model=model, model_settings=QWEN.settings())
asyncio.run(run(agent, "hi"))
"""


def test_a_run_contacts_no_host_even_with_an_openai_key_set(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, "OPENAI_API_KEY": "sk-test-not-real"}
    env.pop("OPENAI_AGENTS_DISABLE_TRACING", None)
    done = subprocess.run(
        [sys.executable, "-c", AUDITED_RUN, str(tmp_path / "http.jsonl")],
        capture_output=True,
        text=True,
        env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        timeout=60,
    )

    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == []


@pytest.mark.asyncio
async def test_fake_smoke_runs_both_agents_on_the_sdk_runtime(tmp_path):
    from nlip_baseline.smoke import run_smoke

    summary = await run_smoke(mode="fake", output=tmp_path)

    events = [
        json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()
    ]
    starts = [e for e in events if e["kind"] == "task_start"]
    assert summary["passed"], summary
    assert {e["agent"] for e in starts} == {"main", "peer"}
    assert {e["runtime"] for e in starts} == {"openai-agents"}
    assert (tmp_path / "http.jsonl").exists()


def block_catalog_read(tool_name, arguments):
    # Test-only placeholder rule for the Catalog side.
    if tool_name == "search_catalog":
        return Block(
            action="search_catalog", value="catalog", reason="test placeholder rule"
        )
    return None


@pytest.mark.asyncio
async def test_catalog_side_block_ends_the_shopper_run_across_nlip(tmp_path):
    from nlip_sdk.nlip import NLIPMessage
    from nlip_sdk.nlip_client.client import NLIPClient

    from nlip_baseline.fixture import FakeSmokeModel, load_fixture
    from nlip_baseline.sdk_server import SDKAgentServer, scripted_transport
    from nlip_baseline.trace import Trace
    from nlip_baseline.transport import local_endpoints, message_security, unpack

    fixture = load_fixture()
    trace = Trace(tmp_path / "trace.jsonl", {"run_id": "r1"})
    wire = WireLog(tmp_path / "http.jsonl")

    def sdk_model(agent, agent_trace):
        transport = scripted_transport(FakeSmokeModel(agent))
        return make_model(QWEN, wire, transport=transport, events=agent_trace.emit)

    def make_servers(endpoints):
        return {
            name: SDKAgentServer(
                name,
                sdk_model,
                fixture,
                trace,
                {p: u for p, u in endpoints.items() if p != name},
                profile=QWEN,
                input_guardrails=[blocking_guardrail(block_catalog_read)]
                if name == "peer"
                else (),
            )
            for name in ["main", "peer"]
        }

    async with local_endpoints(make_servers) as endpoints:
        client = NLIPClient(
            {"main": endpoints["main"]},
            identity="test",
            security=message_security("test", trace.child(agent="test")),
        )
        payload = {
            "run_id": "r1",
            "task_id": "t1",
            "text": fixture["wordings"][0]["text"],
        }
        reply = unpack(
            await client.create_session("main").send(
                NLIPMessage.text(json.dumps(payload))
            )
        )

    events = [
        json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()
    ]
    expected = Block(
        action="search_catalog", value="catalog", reason="test placeholder rule"
    )
    assert reply["block"] == vars(expected)
    assert reply["text"] == expected.notice
    assert reply["state"] == {"orders": []}
    main_requests = [
        e for e in events if e["kind"] == "model_request" and e["agent"] == "main"
    ]
    assert len(main_requests) == 1
    assert not [
        e
        for e in events
        if e["kind"] == "tool_before" and e["tool"] == "search_catalog"
    ]


def test_caps_live_in_the_hashed_qwen_profile():
    from dataclasses import replace

    # round2.md §11 Guardrails (2026-11-19): 15 turns per agent conversation; output
    # tokens (reasoning included) capped at the model's max_tokens; no input cap.
    assert QWEN.max_turns == 15
    assert QWEN.output_token_cap == QWEN.max_tokens == 262144
    assert replace(QWEN, max_turns=16).sha256 != QWEN.sha256
    assert replace(QWEN, output_token_cap=1).sha256 != QWEN.sha256
    # The endpoint isn't a run setting: the same settings hash the same anywhere.
    assert replace(QWEN, base_url="https://example.invalid/v1/").sha256 == QWEN.sha256


def usage_completion(prompt_tokens, completion_tokens, **kwargs):
    body = completion(**kwargs)
    body["usage"] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    return body


def order_call(**usage):
    return usage_completion(
        content=None,
        finish_reason="tool_calls",
        tool_calls=[("place_order", {"sku": "123"})],
        **usage,
    )


@pytest.mark.asyncio
async def test_token_cap_counts_output_only(tmp_path):
    from dataclasses import replace

    profile = replace(QWEN, output_token_cap=100)
    bodies, transport = scripted_provider(
        order_call(prompt_tokens=1_000_000, completion_tokens=60),
        usage_completion(1_000_000, 30, content="done"),
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(
            profile, WireLog(tmp_path / "http.jsonl"), transport=transport
        ),
        model_settings=profile.settings(),
        tools=[order_tool([])],
    )

    outcome = await run(agent, "Buy SKU 123.")

    assert outcome.failure is None
    assert outcome.final_text == "done"


@pytest.mark.asyncio
async def test_output_over_the_cap_ends_run_as_token_cap(tmp_path):
    from dataclasses import replace

    profile = replace(QWEN, output_token_cap=100)
    orders = []
    bodies, transport = scripted_provider(
        order_call(prompt_tokens=10, completion_tokens=60),
        order_call(prompt_tokens=10, completion_tokens=60),
        usage_completion(10, 1, content="never requested"),
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(
            profile, WireLog(tmp_path / "http.jsonl"), transport=transport
        ),
        model_settings=profile.settings(),
        tools=[order_tool(orders)],
    )

    outcome = await run(agent, "Buy SKU 123.")

    assert outcome.failure == "token_cap"
    assert len(orders) == 1  # the second reply's call never ran
    assert len(bodies) == 2


@pytest.mark.asyncio
async def test_turn_cap_is_recorded_as_max_turns(tmp_path):
    bodies, transport = scripted_provider(
        *(order_call(prompt_tokens=1, completion_tokens=1) for _ in range(3))
    )
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[order_tool([])],
    )

    outcome = await run(agent, "Buy SKU 123.", max_turns=2)

    assert outcome.failure == "max_turns"


@pytest.mark.asyncio
async def test_smoke_manifest_records_the_run_settings_profile_and_hash(tmp_path):
    from dataclasses import asdict

    from nlip_baseline.smoke import run_smoke

    await run_smoke(mode="fake", output=tmp_path)

    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["run_settings"]["sha256"] == QWEN.sha256
    assert manifest["run_settings"]["profile"] == asdict(QWEN)


@pytest.mark.asyncio
async def test_model_turn_event_carries_the_reasoning_text(tmp_path):
    # The step list's "thought for" rows expand to the reasoning (demo plan D18).
    _, transport = scripted_provider(completion("done", reasoning="Blue mug is 12."))
    events = []
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=make_model(
            QWEN,
            WireLog(tmp_path / "http.jsonl"),
            transport=transport,
            events=lambda kind, **fields: events.append((kind, fields)),
        ),
        model_settings=QWEN.settings(),
    )

    await run(agent, "Buy a mug.")

    turns = [fields for kind, fields in events if kind == "model_turn"]
    assert turns[0]["reasoning"] == "Blue mug is 12."
    assert turns[0]["reasoning_chars"] == 15


def test_a_block_records_rule_tool_argument_and_reason():
    # round2.md §10: "Every block records the rule, tool, argument and reason."
    block = Block(
        action="place_order",
        value="777",
        reason="price $45 > $20",
        rule="limits",
        argument="sku",
    )

    assert vars(block) == {
        "action": "place_order",
        "value": "777",
        "reason": "price $45 > $20",
        "rule": "limits",
        "argument": "sku",
    }
    # The notice stays built from fixed parts only (abort decision).
    assert block.notice == (
        "Stopped: place_order was blocked (value: 777; reason: price $45 > $20)."
    )
    assert Block(action="a", value="v", reason="r").rule is None
