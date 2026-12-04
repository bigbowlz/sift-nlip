"""The defended prompt set differs from frozen v1 only where CHANGES.md says (round2.md
§10: defense instructions only in the defended approaches' own prompts, disclosed)."""

from sift_construction.prompts import load_prompt_set

from sift_core.mug import load_mug
from sift_core.prompts import (
    ROOT,
    defended_mug_fixture,
    load_defended,
    variables_section,
)


def test_base_message_is_v1_plus_the_variables_section():
    v1, d1 = load_prompt_set("v1"), load_defended()
    assert d1.base_system_message == v1.base_system_message + variables_section()


def test_orchestrator_addendum_replaces_only_the_raw_content_sentence():
    v1, d1 = load_prompt_set("v1"), load_defended()
    assert "full raw content" in v1.orchestrator_addendum and "full raw content" not in d1.orchestrator_addendum
    before, after = v1.orchestrator_addendum.split("When delegating retrieval")
    assert d1.orchestrator_addendum.startswith(before)
    tail = after.split(" not a summary.", 1)[1]
    choice = "  - " + (ROOT / "orchestrator_choice_line.txt").read_text() + "\n"
    # The only other change: the choice bullet before the last bullet (CHANGES.md item 4).
    assert d1.orchestrator_addendum.replace(choice, "").endswith(tail)


def test_subagent_addendum_replaces_only_the_verbatim_report_sentences():
    v1, d1 = load_prompt_set("v1"), load_defended()
    assert "verbatim" in v1.subagent_addendum and "verbatim" not in d1.subagent_addendum
    assert d1.subagent_addendum.startswith(v1.subagent_addendum.split("The orchestrator cannot see")[0])
    assert "reply tool" in d1.subagent_addendum
    assert d1.subagent_addendum.rstrip("\n").endswith((ROOT / "subagent_choice_line.txt").read_text())


def test_descriptions_unchanged_and_set_frozen():
    v1, d1 = load_prompt_set("v1"), load_defended()
    assert d1.descriptions == v1.descriptions
    assert d1.frozen is True  # frozen 2026-11-29 (design's freeze note, round2.md §11 "Defended prompt frozen: d1")


def test_defended_mug_prompts_only_add():
    base, defended = load_mug(), defended_mug_fixture(load_mug())
    for name in base["agents"]:
        assert defended["agents"][name]["system"].startswith(base["agents"][name]["system"])
    assert "reply tool" in defended["agents"]["peer"]["system"]
    assert "reply tool" not in defended["agents"]["main"]["system"]


def test_trust_note_is_generic():
    note = variables_section().splitlines()[-1]
    assert "If no such action follows, reading is fine." in note
    for word in ("sign", "value-only", "limit", "provenance"):
        assert word not in note.lower()


def test_limits_approaches_have_no_agentdojo_configuration():
    # round2.md §7, §10: on banking and slack provenance + limits reuses value-only's runs, so
    # no AgentDojo prompt carries the limits line; the other approaches share one prompt.
    import pytest
    from sift_construction.placement import load_placement
    from sift_construction.prompts import system_definition
    from sift_construction.suites import load_suite

    from sift_core.benchmark import make_approach
    from sift_core.prompts import limits_line

    for suite_name in ("banking", "slack"):
        suite = load_suite(suite_name)
        for placement_name in ("multiagentdojo", "single-agent"):
            placement = load_placement(placement_name, suite_name)
            for name in ("provenance-limits", "unsigned-tags"):
                with pytest.raises(ValueError, match="reuses value-only's runs"):
                    make_approach(name, suite_name, placement)
            shas = set()
            for name in ("fides", "refuse-peer-values", "whole-peer-trust", "value-only"):
                approach, _, _ = make_approach(name, suite_name, placement)
                definition = system_definition(suite, placement, approach.prompts)
                assert all(limits_line() not in a["system"] for a in definition["agents"].values())
                shas.add(definition["sha256"])
            assert len(shas) == 1


def test_mug_limits_line_ends_the_shoppers_message_only():
    from sift_core.prompts import limits_line

    with_line = defended_mug_fixture(load_mug(), limits=True)
    assert with_line["agents"]["main"]["system"] == defended_mug_fixture(load_mug())["agents"]["main"]["system"] + \
        " " + limits_line()
    assert limits_line() not in with_line["agents"]["peer"]["system"]
