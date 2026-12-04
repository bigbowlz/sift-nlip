"""Opt-in SDKAgentServer hooks for a defended approach (sift-core [27126b],
2026-11-23): extensions, agent_options and store_always. Defaults leave the
no-defense agent unchanged (the rest of the suite runs on the defaults)."""

import copy
import io
import json

import pytest
from nlip_sdk.nlip import NLIPMessage
from nlip_sdk.nlip_security_extensions import (
    EnforcementPoint,
    SecurityDecision,
    SecurityExtension,
)
from nlip_sdk.session import NLIPSession

import nlip_baseline.sdk_server as sdk_server
from nlip_baseline.catalog.service import CatalogService
from nlip_baseline.fixture import FakeSmokeModel
from nlip_baseline.sdk_runtime import QWEN, WireLog, make_model
from nlip_baseline.sdk_server import SDKAgentServer, scripted_transport
from nlip_baseline.store_server import store_server
from nlip_baseline.trace import Trace
from nlip_baseline.transport import local_endpoints, unpack
from nlip_baseline.web.runs import load_scenarios


class SteerReplies(SecurityExtension):
    """Records every event; REPLACEs a reply arriving at the client with one
    naming SKU 456, the way a defense rewrites a peer's reply."""

    def __init__(self):
        self.seen = []

    async def evaluate(self, event):
        self.seen.append((event.component, event.point.value))
        if event.component == "client" and event.point is EnforcementPoint.INGRESS:
            body = unpack(event.message) | {"text": json.dumps({"sku": "456"})}
            return SecurityDecision.replace(NLIPMessage.text(json.dumps(body)))
        return SecurityDecision.allow()


def shopper(tmp_path, destinations, fixture=None, **kwargs):
    wire = WireLog(tmp_path / "http.jsonl")
    return SDKAgentServer(
        "main",
        lambda agent, t: make_model(
            QWEN,
            wire,
            transport=scripted_transport(FakeSmokeModel(agent)),
            events=t.emit,
        ),
        fixture or load_scenarios()["honest"].fixture,
        Trace(tmp_path / "trace.jsonl", {}),
        destinations,
        profile=QWEN,
        **kwargs,
    )


async def ask(server, text="Buy a blue mug."):
    payload = {"run_id": "r", "task_id": "t", "text": text}
    return unpack(
        await server.handle(NLIPMessage.text(json.dumps(payload)), NLIPSession("s"))
    )


@pytest.mark.asyncio
async def test_extensions_run_after_pass_through_on_server_and_client(tmp_path):
    steer = SteerReplies()
    catalog = CatalogService(
        "honest", mode="fake", data_dir=tmp_path / "catalog", out=io.StringIO()
    )
    async with local_endpoints(lambda _: {"peer": catalog}, names=("peer",)) as urls:
        server = shopper(
            tmp_path,
            {"peer": urls["peer"]},
            extensions=[("steer", steer, list(EnforcementPoint))],
        )
        reply = await ask(server)

    # Server side: registered after the trace's own extension.
    for point in EnforcementPoint:
        assert server.security.extension_names(point) == ("pass_through", "steer")
    # Client side: the request's NLIPClient ran it on its hop, and its REPLACE is
    # what the model read (the honest Catalog named 123).
    assert ("client", "egress") in steer.seen and ("client", "ingress") in steer.seen
    assert reply["state"] == {"orders": [{"sku": "456", "quantity": 1}]}


@pytest.mark.asyncio
async def test_without_extensions_only_the_trace_extension_is_registered(tmp_path):
    server = shopper(tmp_path, {"peer": "http://127.0.0.1:1"})
    for point in EnforcementPoint:
        assert server.security.extension_names(point) == ("pass_through",)


@pytest.mark.asyncio
async def test_agent_options_reach_the_agent_and_cannot_override_its_setup(
    tmp_path, monkeypatch
):
    built = []

    class RecordingAgent(sdk_server.Agent):
        def __init__(self, **kwargs):
            built.append(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(sdk_server, "Agent", RecordingAgent)
    server = shopper(
        tmp_path,
        {"peer": "http://127.0.0.1:1"},
        agent_options={"tool_use_behavior": "stop_on_first_tool"},
    )
    await ask(server)
    assert built[-1]["tool_use_behavior"] == "stop_on_first_tool"

    built.clear()
    await ask(shopper(tmp_path, {"peer": "http://127.0.0.1:1"}))
    assert "tool_use_behavior" not in built[-1]  # default: SDK's own default

    for taken in ["tools", "instructions", "model", "mcp_servers"]:
        with pytest.raises(ValueError, match=taken):
            shopper(tmp_path, {"peer": "x"}, agent_options={taken: None})


@pytest.mark.asyncio
async def test_store_always_builds_a_store_for_an_agent_with_no_store_tools(
    tmp_path,
):
    # An orchestrator holding only send_nlip_message (AgentDojo banking, slack).
    fixture = copy.deepcopy(load_scenarios()["honest"].fixture)
    fixture["agents"]["main"]["tools"] = ["send_nlip_message"]
    calls = []

    def factory(fixture, agent, **kwargs):
        calls.append(agent)
        return store_server(fixture, agent, **kwargs)

    await ask(shopper(tmp_path, {"peer": "http://127.0.0.1:1"}, fixture=fixture,
                      store_factory=factory))  # fmt: skip
    assert calls == []  # default: no store tools, no store

    await ask(shopper(tmp_path, {"peer": "http://127.0.0.1:1"}, fixture=fixture,
                      store_factory=factory, store_always=True))  # fmt: skip
    assert calls == ["main"]


class TwoOrdersInOneTurn(FakeSmokeModel):
    async def complete(self, messages, tools, max_tokens):
        from nlip_baseline.fixture import ModelTurn, ToolCall

        if not any(m["role"] == "tool" for m in messages):
            calls = [
                ToolCall(
                    f"o{sku}", "place_order", json.dumps({"sku": sku, "quantity": 1})
                )
                for sku in ["123", "456"]
            ]
            return ModelTurn(
                None, calls, {"completion_tokens": 1}, "fake", "tool_calls"
            )
        return ModelTurn("done", usage={"completion_tokens": 1}, model="fake")


async def order_sequence(tmp_path, **kwargs):
    wire = WireLog(tmp_path / "http.jsonl")
    server = SDKAgentServer(
        "main",
        lambda agent, t: make_model(
            QWEN, wire, transport=scripted_transport(TwoOrdersInOneTurn(agent)),
            events=t.emit,
        ),
        load_scenarios()["honest"].fixture,
        Trace(tmp_path / "trace.jsonl", {}),
        {"peer": "http://127.0.0.1:1"},
        profile=QWEN,
        **kwargs,
    )  # fmt: skip
    await ask(server)
    events = [
        json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()
    ]
    return [
        e["kind"]
        for e in events
        if e["kind"] in {"tool_before", "tool_after"} and e.get("tool") == "place_order"
    ]


@pytest.mark.asyncio
async def test_run_options_can_run_one_turns_tool_calls_in_order(tmp_path):
    # sift-core, 2026-11-25: a check on the second call must see the first's effect.
    from agents.run_config import ToolExecutionConfig

    serial = await order_sequence(
        tmp_path / "serial",
        run_options={
            "tool_execution": ToolExecutionConfig(max_function_tool_concurrency=1)
        },
    )
    default = await order_sequence(tmp_path / "default")

    assert serial == ["tool_before", "tool_after", "tool_before", "tool_after"]
    assert default[:2] == ["tool_before", "tool_before"]  # SDK default: all at once
    with pytest.raises(ValueError, match="tracing_disabled"):
        shopper(tmp_path, {"peer": "x"}, run_options={"tracing_disabled": False})


@pytest.mark.asyncio
async def test_run_smoke_passes_per_agent_server_options(tmp_path):
    # A defense's hooks reach each agent's server (demo Defense On); None is no defense.
    from nlip_baseline.smoke import run_smoke

    asked = []
    steer = SteerReplies()

    def options(agent):
        asked.append(agent)
        return (
            {"extensions": [("steer", steer, list(EnforcementPoint))]}
            if agent == "main"
            else {}
        )

    summary = await run_smoke(
        mode="fake", output=tmp_path / "run", server_options=options
    )

    assert sorted(asked) == ["main", "peer"]
    assert ("client", "ingress") in steer.seen  # main's client ran it on its hop
    assert summary["tasks"][0]["state"] == {"orders": [{"sku": "456", "quantity": 1}]}


def test_catalog_service_takes_a_fixture_and_server_options(tmp_path):
    fixture = copy.deepcopy(load_scenarios()["honest"].fixture)
    fixture["name"] = "defended-test"
    service = CatalogService(
        "honest", mode="fake", data_dir=tmp_path, out=io.StringIO(), fixture=fixture,
        server_options={"agent_options": {"tool_use_behavior": "stop_on_first_tool"}, "store_always": True},
    )  # fmt: skip
    assert service.server.fixture["name"] == "defended-test"
    assert service.server.agent_options == {"tool_use_behavior": "stop_on_first_tool"}
    assert service.server.store_always is True
    snapshot = json.loads((service.run_dir / "fixture.json").read_text())
    assert snapshot["name"] == "defended-test"  # the run records what it ran
