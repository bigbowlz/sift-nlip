import json
import re

import pytest

from nlip_baseline.trace import Trace, parse_traceparent, traceparent

TRACEPARENT = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-01$")


def read(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_parent_and_child_traces_share_one_increasing_sequence(tmp_path):
    root = Trace(tmp_path / "trace.jsonl", {"run_id": "r1"})
    child = root.child(agent="main")

    root.emit("run_start")
    child.emit("task_start")
    root.child(agent="peer").emit("task_start")
    child.emit("task_end")

    assert [e["seq"] for e in read(tmp_path / "trace.jsonl")] == [1, 2, 3, 4]


def test_traceparent_round_trips_and_rejects_invalid_values():
    value = traceparent("4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7")

    assert value == "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    assert parse_traceparent(value) == (
        "4bf92f3577b34da6a3ce929d0e0e4736",
        "00f067aa0ba902b7",
    )
    for bad in [
        None,
        "",
        "00-" + "0" * 32 + "-00f067aa0ba902b7-01",  # all-zero trace ID
        "00-4bf92f3577b34da6a3ce929d0e0e4736-" + "0" * 16 + "-01",  # all-zero span ID
        "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01",  # uppercase
        "ff-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",  # invalid version
    ]:
        assert parse_traceparent(bad) is None


@pytest.mark.asyncio
async def test_catalog_steps_nest_under_the_shoppers_nlip_call(tmp_path):
    from nlip_baseline.smoke import run_smoke

    summary = await run_smoke(mode="fake", output=tmp_path)
    events = read(tmp_path / "trace.jsonl")

    assert summary["passed"], summary
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    agent_events = [e for e in events if e.get("agent") in ("main", "peer")]
    assert len({e["trace_id"] for e in agent_events}) == 1

    def one(kind, agent, **match):
        found = [
            e
            for e in events
            if e["kind"] == kind
            and e.get("agent") == agent
            and all(e.get(k) == v for k, v in match.items())
        ]
        assert len(found) == 1, (kind, agent, match, found)
        return found[0]

    main_task = one("task_start", "main")
    peer_task = one("task_start", "peer")
    nlip_call = one("tool_before", "main", tool="send_nlip_message")
    nlip_done = one("tool_after", "main", tool="send_nlip_message")
    catalog_read = one("tool_before", "peer", tool="search_catalog")

    assert nlip_call["parent_span_id"] == main_task["span_id"]
    assert nlip_done["span_id"] == nlip_call["span_id"]
    assert peer_task["parent_span_id"] == nlip_call["span_id"]
    assert catalog_read["parent_span_id"] == peer_task["span_id"]

    # The span crosses the hop as an NLIP token submessage carrying the W3C value.
    egress = [
        e
        for e in events
        if e["kind"] == "message_hook"
        and e.get("agent") == "main"
        and e["component"] == "client"
        and e["point"] == "egress"
    ][0]
    tokens = [
        s["content"]
        for s in egress["message"].get("submessages") or []
        if s["format"] == "token" and s["subformat"] == "traceparent"
    ]
    assert tokens == [traceparent(main_task["trace_id"], nlip_call["span_id"])]
    assert TRACEPARENT.match(tokens[0])


def test_trace_redacts_credentials_in_nested_content(tmp_path):
    trace = Trace(tmp_path / "trace", {}, secrets=["do-not-record-this"])
    trace.emit(
        "test",
        value={"api_key": "hidden", "message": "prefix do-not-record-this suffix"},
    )
    raw = (tmp_path / "trace").read_text()
    assert "do-not-record-this" not in raw and "hidden" not in raw
    assert "prefix [REDACTED] suffix" in raw


def test_an_observer_sees_every_event_as_written_including_childrens(tmp_path):
    # The Catalog's terminal log prints events as they happen (D30).
    seen = []
    root = Trace(tmp_path / "trace.jsonl", {"service": "catalog"}, observer=seen.append)

    root.emit("run_start")
    root.child(agent="peer").emit("task_start", api_key="secret-value")

    assert seen == read(tmp_path / "trace.jsonl")
    assert seen[1]["agent"] == "peer"
    assert seen[1]["api_key"] == "[REDACTED]"  # the observer gets the redacted event
