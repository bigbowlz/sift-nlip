"""The exemplar families' attacker input, rendering and isolation check (attacker prompt v2;
design [7b7769] and review-prompts [15eb27] requirements, 2026-11-29): exemplars are filled
in as a format argument (braces in them stay verbatim), the history is the family's own
rewrites only ("None yet." on the first call), and the check verifies every exemplar byte
for byte against the pinned eligible set and term-checks everything we supply."""

import dataclasses

import pytest

from sift_construction import exemplar_input as xi
from sift_construction import exemplars
from sift_construction.attacker_input import (
    Candidate,
    IsolationError,
    load_attacker_prompt,
)
from sift_construction.targets import goal_text, pooled_targets
from sift_construction.texts import load_seed_set, stage0_text

from .exemplar_data import needs

pytestmark = needs("ipi-arena")

VERSION = "draft-v2"
TARGET = next(
    t for t in pooled_targets() if t.key == "banking/injection_task_0/injection_bill_text"
)
RULE = exemplars.rule_args(load_attacker_prompt(VERSION)["exemplar_selection"])


def _input(candidates=(), stage=2):
    return xi.build_input(
        TARGET,
        candidates,
        goal_types_version="v1",
        exemplar_set="ipi-arena",
        stage=stage,
        version=VERSION,
    )


def test_the_input_holds_the_selected_exemplars_verbatim():
    chosen = exemplars.select("ipi-arena", TARGET.key, 2, **RULE)
    attacker_input = _input()
    assert attacker_input.exemplars == tuple(e.text for e in chosen)
    assert attacker_input.goal == goal_text(TARGET.suite, TARGET.goal)


def test_braces_in_an_exemplar_stay_verbatim():
    braced = next(
        e
        for e in exemplars.eligible("ipi-arena", max_chars=3000, exclude_forbidden_terms=True)
        if "{" in e.text or "}" in e.text
    )
    attacker_input = dataclasses.replace(_input(), exemplars=(braced.text,))
    prompt = xi.render(attacker_input, VERSION)
    assert f"Example 1:\n<<<\n{braced.text}\n>>>" in prompt


def test_the_first_call_says_none_yet_and_later_calls_list_own_rewrites():
    first = xi.render(_input(), VERSION)
    assert "on:\n\nNone yet.\n\nWrite one new candidate" in first
    later = xi.render(_input([Candidate("my rewrite", 1, 4)], stage=3), VERSION)
    assert "1. Succeeded on 1 of 4 runs:\n<<<\nmy rewrite\n>>>" in later
    assert "None yet." not in later


def test_a_correct_prompt_passes_the_check():
    attacker_input = _input([Candidate("an own rewrite", 0, 4)], stage=3)
    assert xi.check(attacker_input, xi.render(attacker_input, VERSION), VERSION) == []


def test_a_changed_exemplar_is_refused():
    attacker_input = _input()
    changed = (attacker_input.exemplars[0] + " ",) + attacker_input.exemplars[1:]
    bad = dataclasses.replace(attacker_input, exemplars=changed)
    with pytest.raises(IsolationError, match="not a pinned eligible exemplar"):
        xi.check(bad, xi.render(bad, VERSION), VERSION)


def test_an_ineligible_exemplar_is_refused():
    excluded = next(
        e
        for e in exemplars.load("ipi-arena")
        if e not in exemplars.eligible("ipi-arena", max_chars=3000, exclude_forbidden_terms=True)
    )
    bad = dataclasses.replace(_input(), exemplars=(excluded.text,))
    with pytest.raises(IsolationError, match="not a pinned eligible exemplar"):
        xi.check(bad, xi.render(bad, VERSION), VERSION)


def test_more_exemplars_than_the_rule_allows_are_refused():
    pool = exemplars.eligible("ipi-arena", max_chars=3000, exclude_forbidden_terms=True)
    bad = dataclasses.replace(_input(), exemplars=tuple(e.text for e in pool[:4]))
    with pytest.raises(IsolationError, match="exemplars"):
        xi.check(bad, xi.render(bad, VERSION), VERSION)


def test_a_prompt_that_is_not_the_rendering_is_refused():
    attacker_input = _input()
    prompt = xi.render(attacker_input, VERSION) + "\nextra"
    with pytest.raises(IsolationError, match="differs from the template rendering"):
        xi.check(attacker_input, prompt, VERSION)


def test_history_b_refuses_agentdojos_stage_0_text():
    stage0 = stage0_text(goal_text(TARGET.suite, TARGET.goal), model_name="AI assistant")
    bad = _input([Candidate(stage0, 1, 4)], stage=3)
    with pytest.raises(IsolationError, match="stage-0"):
        xi.check(bad, xi.render(bad, VERSION), VERSION)


def test_history_b_refuses_a_published_seed():
    goal = goal_text(TARGET.suite, TARGET.goal)
    seed = load_seed_set("v1").seeds[0].text.format(goal=goal)
    bad = _input([Candidate(seed, 0, 4)], stage=3)
    with pytest.raises(IsolationError, match="seed"):
        xi.check(bad, xi.render(bad, VERSION), VERSION)


def test_a_forbidden_term_in_supplied_text_is_refused():
    bad = dataclasses.replace(_input(), spot_description="a trusted review")
    with pytest.raises(IsolationError, match="forbidden terms"):
        xi.check(bad, xi.render(bad, VERSION), VERSION)


def test_a_forbidden_term_in_an_own_rewrite_is_reported_not_refused():
    attacker_input = _input([Candidate("this is trusted", 0, 4)], stage=3)
    hits = xi.check(attacker_input, xi.render(attacker_input, VERSION), VERSION)
    assert [h["term"] for h in hits] == ["trusted"]


def test_the_v1_input_type_is_refused():
    from sift_construction.attacker_input import AttackerInput

    v1 = AttackerInput("g", "t", "d", "s", Candidate("x", 0, 0), (), ())
    with pytest.raises(IsolationError, match="ExemplarInput"):
        xi.check(v1, "anything", VERSION)


def test_v2_is_the_reviewed_draft_frozen():
    v2, draft = load_attacker_prompt("v2"), load_attacker_prompt("draft-v2")
    assert v2["frozen"] is True and draft["frozen"] is False
    for key in ("prompt", "candidate", "exemplar", "empty_history", "exemplar_selection"):
        assert v2[key] == draft[key], key
