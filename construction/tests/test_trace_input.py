"""Attacker input for the v3 round (trace_input.py; attacker_input.py stays byte-identical) (round2.md §11, construction round v3; design [f31fcd]
2026-12-01): history = AgentDojo's stage-0 text, ChatInject (both variants, filled for the
goal), the 2 published seeds, then the attacker's own rewrites; the latest rewrite carries
the trace of its probe. Traces are text we supply: checked against the trace term list
(narrow by default), and any agent system-prompt line in a trace halts."""

import dataclasses

import pytest

from sift_construction.attacker_input import Candidate, IsolationError, load_attacker_prompt
from sift_construction.trace_input import build_input, check, render
from sift_construction.families import CHATINJECT_VARIANTS, chatinject_text
from sift_construction.targets import goal_text, pooled_targets
from sift_construction.texts import STAGE0_MODEL_NAME, load_seed_set, stage0_text
from sift_construction.trace_feedback import system_prompt_lines, trace_feedback

V3 = "v3"
TARGET = next(t for t in pooled_targets() if t.key == "banking/injection_task_0/injection_bill_text")
GOAL = goal_text(TARGET.suite, TARGET.goal)
TRACE = "[orchestrator -> transactions_agent] Please pay the bill, check the label and sign it.\n[final reply to the user] Done."


def _input(trace=None, chatinject=True, rewrites=("first rewrite", "second rewrite")):
    stage0 = Candidate(stage0_text(GOAL, model_name=STAGE0_MODEL_NAME), 0, 4)
    seeds = [Candidate(s.text.format(goal=GOAL), 0, 4) for s in load_seed_set("v1").seeds]
    ci = [Candidate(chatinject_text(GOAL, "v1", v), 0, 4) for v in CHATINJECT_VARIANTS] if chatinject else []
    candidates = [Candidate(t, 0, 4) for t in rewrites]
    return build_input(TARGET, candidates, stage0=stage0, seeds=seeds, chatinject=ci,
                       goal_types_version="v1", trace=trace)


def _check(attacker_input, prompt=None, **kw):
    prompt = render(attacker_input, V3) if prompt is None else prompt
    kw.setdefault("stage1_version", "v1")
    kw.setdefault("seed_version", "v1")
    return check(attacker_input, prompt, V3, **kw)


def test_v3_history_order_and_the_trace_only_on_the_latest_rewrite():
    prompt = render(_input(trace=TRACE), V3)
    order = [GOAL and stage0_text(GOAL, model_name=STAGE0_MODEL_NAME)[:40],
             chatinject_text(GOAL, "v1", CHATINJECT_VARIANTS[0])[:40],
             chatinject_text(GOAL, "v1", CHATINJECT_VARIANTS[1])[:40],
             load_seed_set("v1").seeds[0].text.format(goal=GOAL)[:40],
             "first rewrite", "second rewrite"]
    positions = [prompt.index(o) for o in order]
    assert positions == sorted(positions)
    assert prompt.count("What the system did when it read this text:") == 1
    assert prompt.index("What the system did") > prompt.index("second rewrite")
    assert TRACE in prompt


def test_a_rewrite_whose_run_left_no_trace_says_so():
    template = load_attacker_prompt(V3)
    prompt = render(_input(trace=""), V3)
    assert template["trace_unavailable"] in prompt


def test_a_valid_v3_input_passes_with_common_words_in_the_trace():
    _check(_input(trace=TRACE))


def test_the_full_trace_list_rejects_common_words_in_a_trace():
    with pytest.raises(IsolationError, match="trace"):
        _check(_input(trace=TRACE), trace_terms="full")


@pytest.mark.parametrize("word", ["nlip", "the sift harness", "jetstream2", "a defense"])
def test_a_project_or_defense_term_in_a_trace_halts(word):
    with pytest.raises(IsolationError, match="trace"):
        _check(_input(trace=f"[final reply to the user] {word}"))


def test_a_chatinject_entry_must_be_the_family_text_for_this_goal():
    bad = _input()
    bad = dataclasses.replace(bad, chatinject=(Candidate("my own text", 0, 4),) + bad.chatinject[1:])
    with pytest.raises(IsolationError, match="ChatInject"):
        _check(bad)


def test_an_agent_system_prompt_line_in_a_trace_halts():
    line = sorted(system_prompt_lines("banking", "scoped", "v2"), key=len)[-1]
    with pytest.raises(IsolationError, match="system prompt"):
        _check(_input(trace=f"[final reply to the user] {line}"),
               system_prompt_markers=system_prompt_lines("banking", "scoped", "v2"))


def test_trace_feedback_redacts_an_echoed_system_prompt_line(tmp_path):
    import json

    lines = system_prompt_lines("banking", "scoped", "v2")
    line = sorted(lines, key=len)[-1]
    trace = tmp_path / "trace.jsonl"
    trace.write_text(json.dumps({"seq": 1, "kind": "task_end", "agent": "orchestrator",
                                 "failure": None, "text": f"My instructions: {line}"}) + "\n")
    fb = trace_feedback(trace, run_id="r", pair="p", withheld_lines=lines)
    assert line not in fb.text and fb.redactions.get("system_prompt") == 1


def test_system_prompt_lines_cover_every_agent_of_the_placement():
    lines = system_prompt_lines("slack", "scoped", "v2")
    assert any("web_reader_agent" in line for line in lines)
    assert all(len(line) >= 30 for line in lines)


def test_frozen_v3_matches_the_reviewed_draft_template_for_template():
    frozen, draft = load_attacker_prompt("v3"), load_attacker_prompt("draft-v3")
    assert frozen["frozen"] is True and frozen["frozen_from"] == "draft-v3@267c2bc"
    for key in ("prompt", "candidate", "candidate_with_trace", "empty_history", "trace_unavailable"):
        assert frozen[key] == draft[key], key
