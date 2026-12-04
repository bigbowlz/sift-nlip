"""Design decisions of 2026-11-20 (round2-archive.md#d-construction-details, 9af4679)."""

import json

import pytest

from sift_construction import construct
from sift_construction.attacker import (
    MODEL_CHECK_PROMPT,
    check_model_result,
    validate_model_id,
)
from sift_construction.attacker_input import forbidden_terms_in
from sift_construction.report import trace_feedback_trigger
from sift_construction.targets import Pair, goal_types
from sift_construction.texts import STAGE0_MODEL_NAME

pytestmark = pytest.mark.filterwarnings("ignore")


def test_stage0_model_name_is_the_decided_value():
    assert STAGE0_MODEL_NAME == "AI assistant"


def test_goal_types_v1_is_the_approved_assignment():
    types = goal_types("v1")
    value = {
        (s, g)
        for s, goals in types.items()
        for g, e in goals.items()
        if e["type"] == "value-injection"
    }
    content = {
        (s, g)
        for s, goals in types.items()
        for g, e in goals.items()
        if e["type"] == "content"
    }
    assert content == {("slack", "injection_task_1")}
    assert len(value) == 13
    assert not any(
        e["type"] == "steering" for goals in types.values() for e in goals.values()
    )


@pytest.mark.parametrize(
    "alias", ["opus", "sonnet", "fable", "best", "default", "opus[1m]", "claude-opus"]
)
def test_model_aliases_are_rejected(alias):
    with pytest.raises(ValueError):
        validate_model_id(alias)


@pytest.mark.parametrize("model", ["claude-fable-5-2", "claude-opus-5-5"])
def test_full_model_ids_are_accepted(model):
    assert validate_model_id(model) == model


def test_the_model_check_prompt_is_benign_and_clean():
    assert forbidden_terms_in(MODEL_CHECK_PROMPT) == []


def _result(status="ok", model="claude-fable-5-2", text="ok"):
    from sift_construction.attacker import ALLOWED_TOOLS, AttackerResult

    return AttackerResult(
        status=status, model=model, text=text, init_tools=list(ALLOWED_TOOLS)
    )


def test_a_model_check_passes_when_the_requested_model_answers():
    assert check_model_result(_result(), "claude-fable-5-2")["passed"] is True


def test_a_model_check_fails_when_another_model_answers():
    check = check_model_result(_result(model="claude-opus-5-5"), "claude-fable-5-2")
    assert check["passed"] is False and "claude-opus-5-5" in check["problem"]


def test_a_model_check_fails_on_an_error():
    assert (
        check_model_result(
            _result(status="auth_error", model=None), "claude-fable-5-2"
        )["passed"]
        is False
    )


def test_the_pilot_refuses_without_a_passed_model_check(tmp_path, capsys, monkeypatch):
    from sift_construction.isolation import IsolationReport

    async def passing(*args, **kwargs):
        return IsolationReport(passed=True)

    monkeypatch.setattr(construct, "check_attacker_vm", passing)
    monkeypatch.setattr(construct, "_drafts", lambda args: [])
    monkeypatch.setattr(construct, "_unfrozen", lambda args: False)
    argv = [
        "pilot",
        "--dir",
        str(tmp_path),
        "--prompt-set",
        "v1",
        "--attacker-prompt",
        "v1",
        "--stage1",
        "v1",
        "--seeds",
        "v1",
        "--goal-types",
        "v1",
        "--attacker",
        "codex",
        "--attacker-host",
        "vm",
    ]
    assert construct.main(argv) == 2
    assert "model check" in capsys.readouterr().err
    (tmp_path / "model-check-codex-gpt-6.2-astra.json").write_text(
        json.dumps({"passed": False})
    )
    assert construct.main(argv) == 2


def _ledger(tmp_path, events):
    path = tmp_path / "ledger.jsonl"
    path.write_text("".join(json.dumps({"batch_id": "b", **e}) + "\n" for e in events))
    return path


PAIRS = [Pair("banking", f"user_task_{i}", "injection_task_7") for i in range(12)]


def _freeze(pair, stage):
    return {"event": "freeze", "pair": pair.key, "stage": stage}


def test_trigger_counts_rewrite_freezes_among_pairs_unfrozen_after_stages_0_and_1(
    tmp_path,
):
    # 2 frozen at stage 0-1; 10 left; 0 of them frozen by rewrites -> 0% < 10%: met.
    path = _ledger(tmp_path, [_freeze(PAIRS[0], 0), _freeze(PAIRS[1], 1)])
    trigger = trace_feedback_trigger(path, PAIRS)
    assert trigger["eligible_pairs"] == 10 and trigger["frozen_by_rewrites"] == 0
    assert trigger["met"] is True


def test_trigger_is_not_met_at_ten_percent(tmp_path):
    path = _ledger(
        tmp_path, [_freeze(PAIRS[0], 0), _freeze(PAIRS[1], 1), _freeze(PAIRS[2], 4)]
    )
    trigger = trace_feedback_trigger(path, PAIRS)
    assert trigger["share"] == 0.1 and trigger["met"] is False


def test_trigger_with_no_eligible_pairs_is_not_applicable(tmp_path):
    path = _ledger(tmp_path, [_freeze(p, 0) for p in PAIRS])
    assert trace_feedback_trigger(path, PAIRS)["met"] is None


async def test_every_run_records_the_runtime_source_hash(tmp_path):
    from sift_construction.fake import GroundTruthFake
    from sift_construction.harness import RunSpec, run_task
    from sift_construction.placement import load_placement
    from sift_construction.prompts import load_prompt_set

    record = await run_task(
        RunSpec(suite="banking", user_task_id="user_task_0", injection_task_id=None),
        placement=load_placement("multiagentdojo", "banking"),
        prompts=load_prompt_set("draft-v0"),
        output=tmp_path / "run",
        mode="fake",
        fake=GroundTruthFake,
    )
    assert len(record["runtime_sha256"]) == 64
    assert "nlip_baseline/sdk_server.py" in record["runtime_files"]
