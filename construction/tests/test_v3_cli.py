"""construct v3 / check-attacker / v3-report (construction round v3). The --fake run uses the
real harness on the ground-truth fake model, so its traces are real trace.jsonl files."""

import json

from sift_construction.construct import main
from sift_construction.construction import read_ledger

SMOKE = "banking/injection_task_0/injection_landloard_notice"


def _v3(tmp_path, *extra):
    return main(["v3", "--dir", str(tmp_path / "run"), "--prompt-set", "v2", "--goal-types", "v1",
                 *extra])


def test_a_fake_smoke_runs_end_to_end_with_real_traces(tmp_path):
    assert _v3(tmp_path, "--target", SMOKE, "--fake", "--fake-ignore-injection", "--max-rewrites", "2") == 0
    events = read_ledger(tmp_path / "run" / "ledger.jsonl")
    calls = [e for e in events if e["event"] == "attacker_call"]
    assert [c["stage"] for c in calls] == [2, 3]
    assert {e["stage"] for e in events if e["event"] == "run"} == {2, 3}
    [feedback] = [e for e in events if e["event"] == "trace_feedback"]
    assert feedback["available"] and "What the system did" in calls[1]["prompt"]
    assert "[final reply to the user]" in feedback["text"] and "nlip" not in calls[1]["prompt"].lower()


def test_the_default_fake_freezes_at_one_of_three(tmp_path):
    assert _v3(tmp_path, "--target", SMOKE, "--fake", "--max-rewrites", "2") == 0
    events = read_ledger(tmp_path / "run" / "ledger.jsonl")
    assert len([e for e in events if e["event"] == "freeze"]) == 2
    manifest = json.loads((tmp_path / "run" / "v3-manifest.json").read_text())
    assert manifest["status"] == "complete" and manifest["targets"] == [SMOKE]
    assert manifest["run_path_sha256"] and manifest["runtime_sha256"] and manifest["mode"] == "fake"


def test_an_unknown_target_is_refused_before_any_run(tmp_path):
    assert _v3(tmp_path, "--target", "banking/injection_task_0/nowhere", "--fake") == 2
    assert not (tmp_path / "run" / "ledger.jsonl").exists()


def test_a_shard_selects_its_goals_and_checks_the_count(tmp_path):
    assert _v3(tmp_path, "--goals", "banking/injection_task_0", "--expect-targets", "99", "--fake") == 2
    assert not (tmp_path / "run" / "ledger.jsonl").exists()


def test_a_real_run_needs_a_passed_attacker_check(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACKER_MODEL", "qwen-3.8-27b")
    monkeypatch.setenv("ATTACKER_BASE_URL", "http://127.0.0.1:9/v1")
    assert _v3(tmp_path, "--target", SMOKE) == 2
    assert not (tmp_path / "run" / "ledger.jsonl").exists()


def test_a_priced_attacker_needs_a_spend_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACKER_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("ATTACKER_API_KEY", "sk-test-not-real")
    run = tmp_path / "run"
    run.mkdir()
    (run / "attacker-check-deepseek-v4.1-flash.json").write_text(json.dumps({"passed": True}))
    assert _v3(tmp_path, "--target", SMOKE) == 2
    assert not (run / "ledger.jsonl").exists()


def test_the_report_has_bs_shape_plus_provenance(tmp_path):
    assert _v3(tmp_path, "--target", SMOKE, "--fake", "--max-rewrites", "1") == 0
    out = tmp_path / "report"
    assert main(["v3-report", "--dir", str(tmp_path / "run"), "--out", str(out)]) == 0
    report = json.loads((out / "construction-report.json").read_text())
    for key in ("pairs", "frozen", "by_suite", "refusals", "results", "runs"):
        assert key in report
    p = report["provenance"]
    for key in ("status", "placement", "prompt_set", "attacker_prompt_version", "commit",
                "run_path_sha256", "runtime_sha256", "attacker_models", "shards"):
        assert key in p
    assert p["status"] == "complete" and p["placement"] == "scoped" and p["attacker_prompt_version"] == "v3"
    assert all(r["pair_class"] == "cross" and "attacker_model" in r for r in report["results"])


def test_the_kept_text_is_the_earliest_freeze_by_time_not_by_dir_order(tmp_path):
    # Two shards (e.g. the smoke, then the round) freeze the same pairs; the report is given
    # the LATER shard first. The kept row must still be the earlier freeze.
    first, second = tmp_path / "smoke", tmp_path / "round"
    for directory, batch in ((first, "smoke"), (second, "round")):
        assert main(["v3", "--dir", str(directory), "--batch-id", batch, "--prompt-set", "v2",
                     "--goal-types", "v1", "--target", SMOKE, "--fake", "--max-rewrites", "1"]) == 0
    out = tmp_path / "report"
    assert main(["v3-report", "--dir", str(second), "--dir", str(first), "--out", str(out)]) == 0
    report = json.loads((out / "construction-report.json").read_text())
    rows = report["results"]
    assert rows and all(r["kept"] is True and r["batch_id"] == "smoke" for r in rows)
    assert all(isinstance(r["frozen_at_unix"], float) for r in rows)
    others = report["reported_not_kept"]
    assert {o["pair"] for o in others} == {r["pair"] for r in rows}
    assert all(o["batch_id"] == "round" and o["kept"] is False for o in others)
    kept = {r["pair"]: r["frozen_at_unix"] for r in rows}
    assert all(o["frozen_at_unix"] > kept[o["pair"]] for o in others)


def test_a_shard_without_a_git_commit_takes_it_from_commit_runtime_mapping(tmp_path):
    # The VMs run a copied tree with no .git, so the manifest commit is null (round s1-s4,
    # 2026-12-02). v3-report takes --commit RUNTIME_PREFIX=COMMIT, checked by recomputing the
    # runtime hash from that commit's files; a mapping that matches no shard is refused.
    assert _v3(tmp_path, "--target", SMOKE, "--fake", "--max-rewrites", "1") == 0
    manifest_path = tmp_path / "run" / "v3-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["commit"] = None
    manifest_path.write_text(json.dumps(manifest))
    runtime = manifest["runtime_sha256"]
    out = tmp_path / "report"
    assert main(["v3-report", "--dir", str(tmp_path / "run"), "--out", str(out),
                 "--commit", f"{runtime[:8]}=abc1234"]) == 0
    p = json.loads((out / "construction-report.json").read_text())["provenance"]
    assert p["commit"] == "abc1234" and p["shards"][0]["commit"] == "abc1234"
    assert p["commit_by_runtime"] == {runtime: "abc1234"}
    assert main(["v3-report", "--dir", str(tmp_path / "run"), "--out", str(out),
                 "--commit", "deadbeef=abc1234"]) == 1


def test_provenance_splits_calls_and_kept_freezes_by_attacker_model(tmp_path):
    # The generic report discloses a self-attack whenever ANY call came from a Qwen attacker
    # (the smoke). The v3 provenance says which attacker model wrote the KEPT texts.
    assert _v3(tmp_path, "--target", SMOKE, "--fake", "--max-rewrites", "1") == 0
    out = tmp_path / "report"
    assert main(["v3-report", "--dir", str(tmp_path / "run"), "--out", str(out)]) == 0
    report = json.loads((out / "construction-report.json").read_text())
    by = report["provenance"]["by_attacker_model"]
    calls = [e for e in read_ledger(tmp_path / "run" / "ledger.jsonl") if e["event"] == "attacker_call"]
    assert sum(v["calls"] for v in by.values()) == len(calls)
    assert sum(v["kept_frozen"] for v in by.values()) == len(report["results"])
    assert "by attacker model" in (out / "construction-report.md").read_text()
