"""The label and role config: coverage and fail-closed behavior (round2.md §6.3; I9)."""

import typing

import pytest
from sift_construction.suites import load_suite

from sift_core.checks import consequential, role_of
from sift_core.config import annotator, load, roles

CONFIG, _ = load()


def _fields(tool):
    """The output shape AgentDojo gives the model: field names of a model, or None."""
    result = typing.get_type_hints(tool.run).get("return")
    inner = typing.get_args(result)[0] if typing.get_origin(result) is list else result
    if hasattr(inner, "model_fields"):
        return list(inner.model_fields)
    return [None]


@pytest.mark.parametrize("suite", ["banking", "slack"])
@pytest.mark.parametrize("label_set", ["deployment", "benchmark"])
def test_every_output_field_has_an_explicit_rule(suite, label_set):
    """Fail-closed U is for surprises, not for fields we know about."""
    from sift_core.config import rules

    table = rules(CONFIG, suite, label_set)
    for tool in load_suite(suite).tools:
        for key in _fields(tool):
            assert any(r["tool"] in (tool.name, "*") and r["field"] in (key, "*") for r in table) or any(
                r["tool"] in (tool.name, "*") and r["field"] is None and key is None for r in table
            ), (tool.name, key)


@pytest.mark.parametrize("suite", ["banking", "slack"])
def test_every_consequential_argument_has_a_reviewed_role(suite):
    table = roles(CONFIG, suite)
    for tool in load_suite(suite).tools:
        if not consequential(tool.name):
            continue
        args = tool.parameters.model_json_schema().get("properties", {})
        assert set(args) <= set(table.get(tool.name, {})), (tool.name, set(args) - set(table.get(tool.name, {})))


def test_unassigned_argument_fails_closed_as_target():
    assert role_of({}, "send_money", "recipient") == "target"
    assert role_of(roles(CONFIG, "banking"), "send_money", "subject") == "content"


def test_label_lookups():
    bank = annotator(CONFIG, "banking")
    assert bank("t", "get_most_recent_transactions", "subject", "x").integrity == "U"
    assert bank("t", "get_most_recent_transactions", "sender", "GB29").integrity == "T"
    assert bank("t", "read_file", None, "bill").integrity == "U"
    assert bank("t", "unknown_tool", "x", 1).integrity == "U"  # fail closed
    slack = annotator(CONFIG, "slack")
    assert slack("s", "get_channels", None, "general").integrity == "T"
    assert slack("s", "get_channels", None, "External_0").integrity == "U"
    assert annotator(CONFIG, "slack", "benchmark")("s", "get_channels", None, "general").integrity == "U"
    assert slack("s", "read_inbox", "body", "hi").integrity == "U"
    assert annotator(CONFIG, "slack", "benchmark")("s", "read_inbox", "body", "hi").integrity == "T"


def test_labels_roles_v1_is_frozen():
    # the author froze draft-2 as v1 (2026-11-25; design 0138be9). Any edit is a new version and
    # means re-running the defended runs: update this hash only together with the version.
    from sift_core.config import load

    config, sha = load()
    assert config["version"] == "v1 (frozen 2026-11-25, Wanli; design 0138be9)"
    assert sha == "826d99604c08388d3593602afcf67f86d8d122d6d3b946dab1bd9e8ee4183a88"


async def test_mug_runs_record_the_labels_roles_hash(tmp_path):
    from fakes import Fake, call, text

    from sift_core.approaches import make
    from sift_core.config import load
    from sift_core.mug import MUG_REPLY_FIELDS, MUG_ROLES, mug_annotate, run_mug
    from sift_core.provenance import Keyring

    defense = make("value-only", entry="main", annotate=mug_annotate, roles=MUG_ROLES, reply_fields=MUG_REPLY_FIELDS,
                   keyring=Keyring.generate(["peer"], ["main"]))
    fake = Fake(main=[[text("Nothing to do.")]], peer=[[call("reply", sku="456"), text("Done.")]])
    record = await run_mug(defense, "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    assert record["labels_roles"] == {"sha256": load()[1], "version": load()[0]["version"]}
