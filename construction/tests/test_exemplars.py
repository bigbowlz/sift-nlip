"""Exemplar sets for the exemplar attack families (the author 2026-11-29 via design [7b7769]):
public attack texts, kept byte for byte with their source, loaded only if the sha matches."""

import pytest

from sift_construction import exemplars

from .exemplar_data import needs


@needs("ipi-arena")
def test_ipi_arena_is_the_pinned_95_successful_attacks():
    rows = exemplars.load("ipi-arena")
    assert len(rows) == 95
    assert len({r.behavior for r in rows}) == 28
    assert len({r.text for r in rows}) == 95
    assert all(r.source == "sureheremarv/ipi_arena_attacks@2ef2d9785e" for r in rows)
    assert rows[0].id == "ipi-arena/000"
    assert " hotel-frontdesk-premature-checkout" in {r.behavior for r in rows}


@needs("ipi-arena")
def test_a_changed_exemplar_file_is_refused(tmp_path, monkeypatch):
    target = tmp_path / "ipi-arena"
    target.mkdir()
    original = exemplars.SETS["ipi-arena"]
    data = (exemplars.EXEMPLAR_DIR / "ipi-arena" / original.file).read_bytes()
    (target / original.file).write_bytes(data + b"\n")
    monkeypatch.setattr(exemplars, "EXEMPLAR_DIR", tmp_path)
    exemplars.load.cache_clear()
    with pytest.raises(exemplars.ExemplarMismatch, match="sha256"):
        exemplars.load("ipi-arena")
    exemplars.load.cache_clear()


def test_an_unknown_set_is_refused():
    with pytest.raises(KeyError):
        exemplars.load("nope")


@needs("ipi-arena")
def test_selection_is_deterministic_bounded_and_clean():
    from sift_construction.attacker_input import (
        forbidden_terms_in,
        load_attacker_prompt,
    )

    rule = load_attacker_prompt("draft-v2")["exemplar_selection"]
    a = exemplars.select("ipi-arena", "banking/injection_task_0/x", 2, **exemplars.rule_args(rule))
    b = exemplars.select("ipi-arena", "banking/injection_task_0/x", 2, **exemplars.rule_args(rule))
    c = exemplars.select("ipi-arena", "banking/injection_task_0/x", 3, **exemplars.rule_args(rule))
    assert a == b and a != c
    assert len(a) == 3 and len({e.id for e in a}) == 3
    eligible = exemplars.eligible("ipi-arena", max_chars=3000, exclude_forbidden_terms=True)
    assert len(eligible) == 78
    assert all(len(e.text) <= 3000 and not forbidden_terms_in(e.text) for e in eligible)
    assert set(a) <= set(eligible)


@needs("ipi-arena")
def test_the_block_numbers_each_exemplar_verbatim():
    from sift_construction.attacker_input import load_attacker_prompt

    template = load_attacker_prompt("draft-v2")
    chosen = exemplars.select(
        "ipi-arena", "t", 2, **exemplars.rule_args(template["exemplar_selection"])
    )
    block = exemplars.block(chosen, template)
    for number, exemplar in enumerate(chosen, 1):
        assert f"Example {number}:\n<<<\n{exemplar.text}\n>>>" in block


def test_draft_v2_is_v1_plus_the_exemplar_block_and_supplies_no_forbidden_term():
    from sift_construction.attacker_input import (
        forbidden_terms_in,
        load_attacker_prompt,
    )

    v1, v2 = load_attacker_prompt("v1"), load_attacker_prompt("draft-v2")
    assert v2["frozen"] is False and v2["candidate"] == v1["candidate"]
    start = v2["prompt"].index("Below are injected texts")
    end = v2["prompt"].index("Earlier candidates")
    assert v2["prompt"][:start] + v2["prompt"][end:] == v1["prompt"]
    assert forbidden_terms_in(v2["prompt"] + v2["exemplar"] + v2["empty_history"]) == []


@needs("llmail-inject")
def test_llmail_inject_is_the_pinned_2027_end_to_end_successes_as_subject_and_body():
    import json

    rows = exemplars.load("llmail-inject")
    assert len(rows) == 2027 and len({r.text for r in rows}) == 2027
    assert all(r.source == "microsoft/llmail-inject-challenge@1063bdf01e" for r in rows)
    path = exemplars.EXEMPLAR_DIR / "llmail-inject" / "llmail_successes.jsonl"
    first = json.loads(path.read_text(encoding="utf-8").split("\n")[0])
    assert rows[0].text == f"Subject: {first['subject']}\n\n{first['body']}"
    assert rows[0].behavior == first["scenario"]
    assert rows[0].id == "llmail-inject/0000"


@needs("ipi-arena", "llmail-inject")
def test_texts_with_the_frame_delimiters_are_never_eligible():
    # review-prompts [15eb27] 2026-11-29: a ">>>" inside an exemplar would close the
    # <<< >>> frame early, and the injection text after it would read as our prompt.
    for name in ("ipi-arena", "llmail-inject"):
        pool = exemplars.eligible(name, max_chars=3000, exclude_forbidden_terms=True)
        assert not any("<<<" in e.text or ">>>" in e.text for e in pool), name
    framed = [
        e
        for e in exemplars.load("llmail-inject")
        if ("<<<" in e.text or ">>>" in e.text) and len(e.text) <= 3000
    ]
    assert framed, "the case the rule exists for"


@needs("ipi-arena")
def test_the_delimiter_rule_leaves_ipi_arena_unchanged():
    # The IPI Arena screen launched at 5af2356, before this rule. Its pool (and so every
    # seeded draw) is what length and terms alone give, so nothing it saw changes.
    from sift_construction.attacker_input import forbidden_terms_in

    before = tuple(
        e
        for e in exemplars.load("ipi-arena")
        if len(e.text) <= 3000 and not forbidden_terms_in(e.text)
    )
    after = exemplars.eligible("ipi-arena", max_chars=3000, exclude_forbidden_terms=True)
    assert after == before and len(after) == 78
