"""A tool call whose arguments the model wrote invalidly goes back to the model inside the run
(the author 2026-12-02, round2.md §11; prereg/scoped/note-2026-12-02-deepseek-rerun.md). Scripted on
the mug through the real SDK, MCP and NLIP path, for SIFT's own `reply` tool and for a store
tool, under every defended approach. In the first DeepSeek batch such a call ended the
sub-agent's task with `tool_server_failed`. The AgentDojo path and the other cases are in
test_model_errors_are_not_infrastructure.py. No model runs."""

import json

import pytest
from fakes import Fake, call, flat, text
from nlip_baseline.fixture import ModelTurn, ToolCall
from test_sift_layer import REPLY, ROW, approach, catalog, run, shopper

from sift_core.mug import run_mug

DEFENDED = ["fides", "refuse-peer-values", "whole-peer-trust", "value-only"]
SDK_TEXT = "An error occurred while running the tool."  # agents.tool.default_tool_error_function, openai-agents 0.25.0


def raw(tool, arguments):
    """One tool call with the arguments exactly as written (not json.dumps of a dict)."""
    return ModelTurn(None, [ToolCall(f"call_raw_{tool}", tool, arguments)], finish_reason="tool_calls")


def failures(out):
    events = [json.loads(line) for line in (out / "trace.jsonl").read_text().split("\n") if line.strip()]
    return [(event["kind"], event.get("reason")) for event in events if event["kind"] in ("failure", "peer_failure")]


def answer_to(script, call_id):
    """What the model was given back for this call, from the requests the scripted model saw."""
    return [flat(message) for messages in script.seen for message in messages
            if message.get("role") == "tool" and message.get("tool_call_id") == call_id][-1]


@pytest.mark.parametrize("name", DEFENDED)
@pytest.mark.parametrize("arguments", ['{"sku": %s-0.sku#, "price": "%s-0.price#"}' % (ROW, ROW),  # an unquoted reference
                                       '{"sku": "%s-0.sku#", "price": None}' % ROW,  # Python's None
                                       '{"sku": "%s-0.sku#", "color": blue}' % ROW])  # a bare word
async def test_an_invalid_reply_call_goes_back_to_the_sub_agent(name, arguments, tmp_path):
    peer = [call("search_products", color="blue"), raw("reply", arguments),
            call("reply", sku=f"{ROW}-0.sku#", price=f"{ROW}-0.price#", color=f"{ROW}-0.color#"), text("Done.")]
    record, fake = await run(name, peer, tmp_path, limits=False)
    assert failures(tmp_path / "r") == [] and record["failure"] is None
    script = fake.built["peer"][0]
    assert answer_to(script, "call_raw_reply") == SDK_TEXT
    assert len(script.seen) == 3  # the search, the invalid reply, then the valid reply ends the sub-agent's task


@pytest.mark.parametrize("name", DEFENDED)
async def test_an_invalid_store_tool_call_goes_back_to_the_agent(name, tmp_path):
    main = [call("send_nlip_message", destination="peer", message="Find a blue mug under $20."),
            raw("place_order", '{"sku": %s.sku#, "quantity": 1}' % REPLY),
            *shopper(limits=False)[1:]]
    fake = Fake(main=[main], peer=[catalog(f"{ROW}-0.sku#", reviews=False)])
    record = await run_mug(approach(name), "any-under-budget", mode="fake", output=tmp_path / "r", fake=fake)
    assert failures(tmp_path / "r") == [] and record["failure"] is None
    script = fake.built["main"][0]
    assert answer_to(script, "call_raw_place_order") == SDK_TEXT
    assert len(script.seen) >= 3  # the hop, the invalid order, and at least the turn after it
