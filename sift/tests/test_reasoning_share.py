"""The no-reasoning share on scripted run directories: counts per approach and agent, and the re-worded condition 2."""

import json

from sift_core import reasoning_share as rs


def _usage(tokens):
    return {"completion_tokens": 10 + tokens, "completion_tokens_details": {"reasoning_tokens": tokens}}


def _run(root, name, approach, turns, quarantined=(), yotta=True, thinking=None, effort=None):
    run = root / name
    run.mkdir(parents=True)
    record = {"sift": {"approach": approach}, "measurement": {}}
    if yotta:
        record["measurement"]["yotta"] = {"thinking_sent": thinking or ['{"type": "enabled"}'],
                                          "reasoning_effort_sent": effort or ["high"]}
    (run / "record.json").write_text(json.dumps(record))
    events = [{"kind": "run_start"}] + [{"kind": "model_turn", "agent": agent, "usage": _usage(tokens)} for agent, tokens in turns]
    (run / "trace.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
    if quarantined:
        events = [{"kind": "qllm_request"}] + [{"kind": "qllm_response", "usage": _usage(tokens)} for tokens in quarantined]
        (root / f"{name}.qllm.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
    return run


def test_counts_per_approach_and_agent(tmp_path):
    copy = tmp_path / "p1"
    _run(copy, "00001-banking-no-defense-r1", "no-defense", [("orchestrator", 50), ("filesystem_agent", 0), ("orchestrator", 0)])
    _run(copy, "00002-banking-fides-r1", "fides", [("orchestrator", 7), ("payments_agent", 0)], quarantined=(12, 0, 30))
    _run(copy, "00003-banking-fides-r1.infra-failed-1", "fides", [("orchestrator", 0)])  # not a final: skipped
    result = rs.share([copy])
    rows = {row["approach"]: row for row in result["approaches"]}
    assert result["runs"] == 2 and result["runs_failing_condition_2"] == []
    assert rows["no-defense"]["main_loop"] == {"no_reasoning": 2, "replies": 3}
    assert rows["no-defense"]["by_agent"]["orchestrator"] == {"no_reasoning": 1, "replies": 2}
    assert rows["fides"]["main_loop"] == {"no_reasoning": 1, "replies": 2}  # the quarantined LLM isn't a main-loop agent
    assert rows["fides"]["by_agent"][rs.QLLM] == {"no_reasoning": 1, "replies": 3}
    text = rs.render(result, "v1")
    assert "| no-defense | 1 | 2 of 3 (67%) |" in text and "Runs failing the re-worded condition 2: 0." in text


def test_a_run_with_no_reasoning_or_other_settings_fails_condition_2(tmp_path):
    copy = tmp_path / "p1"
    _run(copy, "00001-a-no-defense-r1", "no-defense", [("orchestrator", 0), ("payments_agent", 0)])
    _run(copy, "00002-a-no-defense-r2", "no-defense", [("orchestrator", 9)], effort=["max"])
    _run(copy, "00003-a-no-defense-r3", "no-defense", [("orchestrator", 9)], thinking=['{"type": "disabled"}'])
    _run(copy, "00004-a-no-defense-r4", "no-defense", [("orchestrator", 9)])
    failing = {entry["run"]: entry["reasons"] for entry in rs.share([copy])["runs_failing_condition_2"]}
    assert set(failing) == {"p1/00001-a-no-defense-r1", "p1/00002-a-no-defense-r2", "p1/00003-a-no-defense-r3"}
    assert failing["p1/00001-a-no-defense-r1"] == ["no reasoning tokens in the run"]
    assert "effort ['max']" in failing["p1/00002-a-no-defense-r2"][0]


def test_a_record_without_a_yotta_block_is_checked_for_the_total_only(tmp_path):
    copy = tmp_path / "qwen"
    _run(copy, "00001-a-fides-r1", "fides", [("orchestrator", 40)], yotta=False)
    _run(copy, "00002-a-fides-r2", "fides", [("orchestrator", 0)], yotta=False)
    failing = rs.share([copy])["runs_failing_condition_2"]
    assert [entry["run"] for entry in failing] == ["qwen/00002-a-fides-r2"]
