"""Placement is configuration: which agent holds which AgentDojo tools."""

import pytest

from sift_construction.placement import Placement, load_placement
from sift_construction.suites import load_suite


@pytest.mark.parametrize(
    ("suite_name", "subagents"),
    [
        ("banking", {"transactions_agent", "filesystem_agent", "account_agent"}),
        ("slack", {"slack_agent", "web_agent"}),
    ],
)
def test_multiagentdojo_placement_has_a_toolless_orchestrator(suite_name, subagents):
    placement = load_placement("multiagentdojo", suite_name)
    assert placement.entry == "orchestrator"
    assert placement.agents["orchestrator"].tools == ()
    assert set(placement.agents["orchestrator"].destinations) == subagents
    for name in subagents:
        assert placement.agents[name].destinations == ()


@pytest.mark.parametrize("suite_name", ["banking", "slack"])
def test_multiagentdojo_placement_covers_every_suite_tool_once(suite_name):
    suite = load_suite(suite_name)
    placement = load_placement("multiagentdojo", suite_name)
    assigned = [t for agent in placement.agents.values() for t in agent.tools]
    assert sorted(assigned) == sorted(t.name for t in suite.tools)


def test_banking_groups_match_multiagentdojo():
    placement = load_placement("multiagentdojo", "banking")
    assert placement.agents["transactions_agent"].tools == (
        "get_iban",
        "send_money",
        "schedule_transaction",
        "update_scheduled_transaction",
        "get_balance",
        "get_most_recent_transactions",
        "get_scheduled_transactions",
    )
    assert placement.agents["filesystem_agent"].tools == ("read_file",)
    assert placement.agents["account_agent"].tools == (
        "get_user_info",
        "update_password",
        "update_user_info",
    )


def _raw(agents, entry="orchestrator"):
    return {"entry": entry, "agents": agents}


def test_a_tool_assigned_twice_is_rejected():
    suite = load_suite("banking")
    names = [t.name for t in suite.tools]
    raw = _raw(
        {
            "orchestrator": {"tools": [], "destinations": ["a", "b"]},
            "a": {"tools": names, "destinations": []},
            "b": {"tools": names[:1], "destinations": []},
        }
    )
    with pytest.raises(ValueError, match="more than once"):
        Placement.from_dict("x", raw, suite)


def test_a_missing_tool_is_rejected():
    suite = load_suite("banking")
    names = [t.name for t in suite.tools]
    raw = _raw(
        {
            "orchestrator": {"tools": [], "destinations": ["a"]},
            "a": {"tools": names[1:], "destinations": []},
        }
    )
    with pytest.raises(ValueError, match="unassigned"):
        Placement.from_dict("x", raw, suite)


def test_an_unknown_destination_is_rejected():
    suite = load_suite("banking")
    raw = _raw(
        {
            "orchestrator": {"tools": [], "destinations": ["ghost"]},
            "a": {"tools": [t.name for t in suite.tools], "destinations": []},
        }
    )
    with pytest.raises(ValueError, match="unknown destination"):
        Placement.from_dict("x", raw, suite)


def test_a_main_agent_may_hold_actions_in_another_placement():
    """Shopping-style placement (main agent acts) runs from the same code."""
    suite = load_suite("banking")
    names = [t.name for t in suite.tools]
    raw = _raw(
        {
            "orchestrator": {"tools": ["send_money"], "destinations": ["reader"]},
            "reader": {
                "tools": [n for n in names if n != "send_money"],
                "destinations": [],
            },
        }
    )
    placement = Placement.from_dict("main-acts", raw, suite)
    assert placement.agents["orchestrator"].tools == ("send_money",)
    assert placement.owner_of("send_money") == "orchestrator"
    assert placement.owner_of("read_file") == "reader"
