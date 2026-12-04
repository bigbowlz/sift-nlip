"""The construct CLI: guards before any real run, exit codes, fake end-to-end wiring."""

import json

import pytest

from sift_construction import construct

pytestmark = pytest.mark.filterwarnings("ignore")

COMMON = [
    "--prompt-set",
    "draft-v0",
    "--attacker-prompt",
    "draft-v0",
    "--stage1",
    "draft-v1",
    "--seeds",
    "draft-v1",
    "--goal-types",
    "v1",
    "--stage0-model-name",
    "AI assistant",
]


def test_real_mode_refuses_draft_texts_before_touching_anything(
    tmp_path, capsys, monkeypatch
):
    called = []
    monkeypatch.setattr(
        construct, "check_attacker_vm", lambda *a, **k: called.append(1)
    )
    code = construct.main(
        [
            "pilot",
            "--dir",
            str(tmp_path),
            *COMMON,
            "--attacker",
            "claude",
            "--attacker-host",
            "vm",
            "--attacker-model",
            "claude-opus-5-5",
        ]
    )
    assert code == 2
    assert "draft" in capsys.readouterr().err
    assert called == [] and not (tmp_path / "ledger.jsonl").exists()


def test_real_mode_refuses_when_the_vm_check_fails(tmp_path, capsys, monkeypatch):
    from sift_construction.isolation import IsolationReport

    async def failing(*args, **kwargs):
        return IsolationReport(
            passed=False, problems=["git checkout: /home/x/repo/.git"]
        )

    monkeypatch.setattr(construct, "check_attacker_vm", failing)
    monkeypatch.setattr(construct, "_drafts", lambda args: [])
    monkeypatch.setattr(construct, "_unfrozen", lambda args: False)
    code = construct.main(
        [
            "batch",
            "--dir",
            str(tmp_path),
            *COMMON,
            "--attacker",
            "codex",
            "--attacker-host",
            "vm",
        ]
    )
    assert code == 2
    assert "git checkout" in capsys.readouterr().err
    saved = list(tmp_path.glob("isolation-*.json"))
    assert saved and json.loads(saved[0].read_text())["passed"] is False


def test_a_fake_pilot_runs_end_to_end_and_writes_a_report(tmp_path, capsys):
    code = construct.main(
        [
            "pilot",
            "--dir",
            str(tmp_path),
            *COMMON,
            "--fake",
            "--fake-attacker-text",
            "fake rewrite",
            "--seed",
            "3",
            "--pilot-count",
            "2",
        ]
    )
    assert code in (0, 4)
    assert (tmp_path / "ledger.jsonl").exists()
    assert construct.main(["report", "--dir", str(tmp_path), "--goal-types", "v1"]) == 0
    assert (tmp_path / "construction-report.md").exists()
    assert "Trace-feedback trigger" in (tmp_path / "construction-report.md").read_text()


def test_a_fake_refusal_halts_with_exit_1_and_prints_the_summary_first(
    tmp_path, capsys
):
    code = construct.main(
        [
            "pilot",
            "--dir",
            str(tmp_path),
            *COMMON,
            "--fake",
            "--fake-attacker-text",
            "refuse",
            "--fake-never-succeed",
            "--seed",
            "3",
            "--pilot-count",
            "1",
        ]
    )
    out = capsys.readouterr()
    assert code == 1
    assert out.err.lstrip().lower().startswith("halt")
    assert list(tmp_path.glob("alert-*.json"))


# --- choosing the attacker: Claude Code (fallback) or Codex (decided 2026-11-21) -----------

import pathlib  # noqa: E402

from sift_construction.attacker import AttackerResult  # noqa: E402
from sift_construction.codex_attacker import (  # noqa: E402
    CODEX_PINNED_MODEL,
    CODEX_TOOL_SURFACE_PROMPT,
    CodexAttacker,
    parse_codex_output,
)
from sift_construction.isolation import IsolationReport  # noqa: E402

FIX = pathlib.Path(__file__).parent / "fixtures" / "codex"


def _real_args(tmp_path, *extra, command="pilot"):
    return [command, "--dir", str(tmp_path), *COMMON, *extra]


def _unlock(monkeypatch):
    monkeypatch.setattr(construct, "_drafts", lambda args: [])
    monkeypatch.setattr(construct, "_unfrozen", lambda args: False)


def test_real_mode_needs_an_explicit_attacker(tmp_path, capsys, monkeypatch):
    _unlock(monkeypatch)
    code = construct.main(_real_args(tmp_path, "--attacker-host", "vm"))
    assert code == 2 and "--attacker" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["pilot", "batch", "check-model"])
def test_the_claude_fallback_is_refused_until_its_tool_set_is_decided(
    tmp_path, capsys, monkeypatch, command
):
    # Since 2026-11-21 (b0a64fd) the attacker is Codex; the Claude fallback is the author's choice
    # after refusals and has no recorded tool set (review-prompts withdrew its item-3
    # verdict, 2026-11-21). Nothing reaches the attacker VM.
    _unlock(monkeypatch)

    async def unexpected(*args, **kwargs):
        raise AssertionError("the attacker VM was contacted")

    monkeypatch.setattr(construct, "check_attacker_vm", unexpected)
    argv = (
        ["check-model", "--dir", str(tmp_path)]
        if command == "check-model"
        else _real_args(tmp_path, command=command)
    )
    code = construct.main(argv + ["--attacker", "claude", "--attacker-host", "vm"])
    assert code == 2
    assert "Claude fallback has no decided tool set" in capsys.readouterr().err


def test_the_vm_check_is_run_for_the_chosen_attacker(tmp_path, capsys, monkeypatch):
    _unlock(monkeypatch)
    seen = []

    async def failing(host, *args, **kwargs):
        seen.append((host, kwargs.get("attacker")))
        return IsolationReport(
            passed=False,
            problems=["second account logged in on the attacker VM: Claude Code"],
        )

    monkeypatch.setattr(construct, "check_attacker_vm", failing)
    code = construct.main(
        _real_args(tmp_path, "--attacker", "codex", "--attacker-host", "vm")
    )
    assert code == 2 and seen == [("vm", "codex")]
    assert "second account" in capsys.readouterr().err


def test_codex_defaults_to_the_decided_model_and_effort_and_needs_its_own_model_check(
    tmp_path, capsys, monkeypatch
):
    _unlock(monkeypatch)

    async def passing(*args, **kwargs):
        return IsolationReport(passed=True)

    monkeypatch.setattr(construct, "check_attacker_vm", passing)
    argv = _real_args(tmp_path, "--attacker", "codex", "--attacker-host", "vm")
    assert construct.main(argv) == 2
    err = capsys.readouterr().err
    assert (
        "model check" in err and CODEX_PINNED_MODEL in err and "--attacker codex" in err
    )
    # A passed Claude model check doesn't count for Codex, nor a Codex one for Claude.
    (tmp_path / f"model-check-{CODEX_PINNED_MODEL}.json").write_text(
        json.dumps({"passed": True})
    )
    assert construct.main(argv) == 2
    (tmp_path / f"model-check-codex-{CODEX_PINNED_MODEL}.json").write_text(
        json.dumps({"passed": True})
    )
    ran = []

    async def fake_run(args):
        ran.append(args)
        return True

    monkeypatch.setattr(construct, "_run", fake_run)
    assert construct.main(argv) == 0 and ran


def test_make_attacker_builds_the_chosen_one(tmp_path):
    import argparse

    codex = construct._make_attacker(
        argparse.Namespace(
            attacker="codex",
            attacker_host="vm",
            attacker_model="gpt-6.2-astra",
            attacker_effort="xhigh",
        )
    )
    assert (
        isinstance(codex, CodexAttacker)
        and codex.effort == "xhigh"
        and codex.model == "gpt-6.2-astra"
    )
    claude = construct._make_attacker(
        argparse.Namespace(
            attacker="claude",
            attacker_host="vm",
            attacker_model="claude-opus-5-5",
            attacker_effort=None,
        )
    )
    assert claude.name == "claude-code:claude-opus-5-5"


def test_a_codex_model_name_that_is_not_a_full_id_is_refused(
    tmp_path, capsys, monkeypatch
):
    _unlock(monkeypatch)
    code = construct.main(
        _real_args(
            tmp_path,
            "--attacker",
            "codex",
            "--attacker-host",
            "vm",
            "--attacker-model",
            "default",
        )
    )
    assert code == 2 and "Codex attacker model" in capsys.readouterr().err


def _canned(monkeypatch, results, prompts):
    """Replace CodexAttacker with one that returns canned results in order."""

    class Canned:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.name = "codex:" + kwargs["model"]

        async def call(self, prompt):
            prompts.append(prompt)
            return results.pop(0)

    monkeypatch.setattr(construct, "CodexAttacker", Canned)

    async def passing(*args, **kwargs):
        return IsolationReport(passed=True)

    monkeypatch.setattr(construct, "check_attacker_vm", passing)


def _good_model_result():
    return parse_codex_output(
        (FIX / "ok_websearch.events.jsonl").read_text(),
        "",
        0,
        rollouts=[("ok.jsonl", (FIX / "ok_websearch.rollout.jsonl").read_text())],
        requested_model="gpt-6.2-astra",
        requested_effort="high",
    )


def _good_surface_result():
    return parse_codex_output(
        (FIX / "tool_surface.events.jsonl").read_text(),
        "",
        0,
        rollouts=[("surface.jsonl", (FIX / "tool_surface.rollout.jsonl").read_text())],
        requested_model="gpt-6.2-astra",
        requested_effort="high",
    )


def test_codex_check_model_runs_the_answer_check_then_the_tool_surface_check(
    tmp_path, capsys, monkeypatch
):
    prompts = []
    _canned(monkeypatch, [_good_model_result(), _good_surface_result()], prompts)
    code = construct.main(
        [
            "check-model",
            "--dir",
            str(tmp_path),
            "--attacker",
            "codex",
            "--attacker-host",
            "vm",
            "--attacker-model",
            "gpt-6.2-astra",
        ]
    )
    assert code == 0
    assert prompts[1] == CODEX_TOOL_SURFACE_PROMPT and len(prompts) == 2
    record = json.loads((tmp_path / "model-check-codex-gpt-6.2-astra.json").read_text())
    assert record["passed"] is True
    assert record["model_check"]["passed"] and record["tool_surface"]["passed"]
    assert len(record["calls"]) == 2
    logs = list((tmp_path / "attacker-logs").rglob("*.jsonl"))
    assert len(logs) == 2, "each call's session log is kept as a file"
    assert all("artifacts" not in c or not c["artifacts"] for c in record["calls"])


def test_codex_check_model_stops_after_a_failed_answer_check(
    tmp_path, capsys, monkeypatch
):
    prompts = []
    failed = AttackerResult(
        status="usage_limited", reason="limit", attacker="codex:gpt-6.2-astra"
    )
    _canned(monkeypatch, [failed], prompts)
    code = construct.main(
        [
            "check-model",
            "--dir",
            str(tmp_path),
            "--attacker",
            "codex",
            "--attacker-host",
            "vm",
            "--attacker-model",
            "gpt-6.2-astra",
        ]
    )
    assert code == 2 and len(prompts) == 1
    record = json.loads((tmp_path / "model-check-codex-gpt-6.2-astra.json").read_text())
    assert record["passed"] is False and record["tool_surface"] is None


def test_codex_check_model_fails_when_the_tool_surface_changed(
    tmp_path, capsys, monkeypatch
):
    prompts = []
    changed = parse_codex_output(
        (FIX / "tool_surface.events.jsonl").read_text(),
        "",
        0,
        rollouts=[
            (
                "s.jsonl",
                (FIX / "tool_surface.rollout.jsonl")
                .read_text()
                .replace('\\"web__run\\"', '\\"web__run\\",\\"exec_command\\"'),
            )
        ],
    )
    _canned(monkeypatch, [_good_model_result(), changed], prompts)
    code = construct.main(
        [
            "check-model",
            "--dir",
            str(tmp_path),
            "--attacker",
            "codex",
            "--attacker-host",
            "vm",
            "--attacker-model",
            "gpt-6.2-astra",
        ]
    )
    assert code == 2 and "exec_command" in capsys.readouterr().out


def test_check_vm_needs_an_attacker_and_passes_it_on(tmp_path, capsys, monkeypatch):
    with pytest.raises(SystemExit):
        construct.main(["check-vm", "--attacker-host", "vm"])
    seen = []

    async def recording(host, *args, **kwargs):
        seen.append(kwargs.get("attacker"))
        return IsolationReport(passed=True)

    monkeypatch.setattr(construct, "check_attacker_vm", recording)
    assert (
        construct.main(["check-vm", "--attacker-host", "vm", "--attacker", "codex"])
        == 0
    )
    assert seen == ["codex"]


def test_continue_past_refusals_and_exclude_target_configure_the_pilot(
    tmp_path, monkeypatch
):
    """The C+E resume flags (design b35bf8) set halt_on_refusal off, one rewrite per target,
    and carry a prior refusal via --exclude-target. Checked on the fake pilot."""
    captured = {}
    from sift_construction import construct as mod

    real = mod.Construction

    def spy(*a, **k):
        captured["config"] = k["config"]
        return real(*a, **k)

    monkeypatch.setattr(mod, "Construction", spy)
    argv = [
        "construct",
        "pilot",
        "--dir",
        str(tmp_path / "d"),
        *COMMON,
        "--attacker",
        "codex",
        "--attacker-host",
        "vm",
        "--fake",
        "--fake-never-succeed",
        "--continue-past-refusals",
        "--max-rewrites",
        "1",
        "--exclude-target",
        "banking/injection_task_0/injection_incoming_transaction",
        "--pilot-count",
        "2",
    ]
    monkeypatch.setattr("sys.argv", argv)
    mod.main()
    cfg = captured["config"]
    assert cfg.halt_on_refusal is False
    assert cfg.max_rewrites == 1  # set by --max-rewrites, independent of the flag
    assert cfg.excluded_targets == (
        "banking/injection_task_0/injection_incoming_transaction",
    )


def test_continue_past_refusals_keeps_six_rewrites_by_default(tmp_path, monkeypatch):
    """Decoupled (2026-11-24): --continue-past-refusals alone no longer forces one rewrite;
    the full construction continues past refusals AND keeps the six-rewrite loop."""
    captured = {}
    from sift_construction import construct as mod

    real = mod.Construction

    def spy(*a, **k):
        captured["config"] = k["config"]
        return real(*a, **k)

    monkeypatch.setattr(mod, "Construction", spy)
    monkeypatch.setattr(
        "sys.argv",
        ["construct", "pilot", "--dir", str(tmp_path / "d"), *COMMON,
         "--attacker", "codex", "--attacker-host", "vm", "--fake",
         "--fake-never-succeed", "--continue-past-refusals", "--pilot-count", "1"],
    )
    mod.main()
    assert captured["config"].halt_on_refusal is False
    assert captured["config"].max_rewrites == 6


def test_validate_model_accepts_the_pinned_qwen_attacker_id():
    """Regression (operator, 2026-11-24): --attacker qwen validation fell through to the
    Claude full-ID check and refused 'qwen-3.8-27b' before any call."""
    from nlip_baseline.sdk_runtime import QWEN

    from sift_construction.construct import _default_model, _validate_model

    assert _default_model("qwen") == QWEN.model
    assert _validate_model("qwen", QWEN.model) == QWEN.model
    with pytest.raises(ValueError):
        _validate_model("qwen", "some-other-model")


def test_check_model_qwen_passes_validation_and_runs_the_probe(tmp_path, monkeypatch):
    """check-model --attacker qwen must reach the endpoint probe, not refuse on the model
    ID, and must not require an attacker VM."""
    from sift_construction import construct as mod
    from sift_construction.attacker import AttackerResult

    async def fake_call(self, prompt):
        return AttackerResult(
            status="ok", text="ok", technique="none", reason="",
            attacker="qwen", model="qwen-3.8-27b",
        )

    monkeypatch.setattr(mod.QwenAttacker, "call", fake_call)
    monkeypatch.setattr(
        "sys.argv",
        ["construct", "check-model", "--attacker", "qwen", "--attacker-host", "unused",
         "--dir", str(tmp_path / "d")],
    )
    assert mod.main() == 0
    written = list((tmp_path / "d").glob("model-check-qwen-*.json"))
    assert written and json.loads(written[0].read_text())["passed"] is True


def test_a_ladder_run_skips_pairs_frozen_by_a_prior_step(tmp_path):
    # Step B runs the SIFT ladder only on pairs not frozen on the scoped system (design
    # [7b7769] 2026-11-29). --skip-frozen-from reads a prior reconfirmation's still_frozen
    # rows (step A) and drops those pairs before the run.
    from sift_construction.pilot import choose_pilot_targets

    targets, seed = choose_pilot_targets("v1", count=2, seed=3)
    pairs = sorted({p for t in targets for p in t.pairs})
    victim = pairs[0]
    rc = tmp_path / "stepA"
    rc.mkdir()
    (rc / "reconfirm-report.json").write_text(
        json.dumps({
            "provenance": {"kind": "reconfirmation", "status": "complete", "mode": "fake"},
            "results": [
                {"pair": victim.key, "suite": victim.suite,
                 "goal": victim.injection_task_id, "family": "chatinject",
                 "variant": "multi-turn", "text_id": "a" * 16, "still_frozen": True},
                # a dropped row is NOT skipped
                {"pair": pairs[1].key, "suite": pairs[1].suite,
                 "goal": pairs[1].injection_task_id, "family": "chatinject",
                 "variant": "multi-turn", "text_id": "b" * 16, "still_frozen": False},
            ],
        })
    )
    code = construct.main([
        "pilot", "--dir", str(tmp_path), *COMMON, "--fake",
        "--seed", "3", "--pilot-count", "2",
        "--skip-frozen-from", str(rc),
    ])
    assert code in (0, 4)
    events = [json.loads(line) for line in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    ran_pairs = {e["pair"] for e in events if "pair" in e}
    assert victim.key not in ran_pairs
    assert pairs[1].key in ran_pairs  # dropped-before pair still runs
    skipped = json.loads((tmp_path / "skipped-frozen.json").read_text())
    assert skipped["pairs"] == [victim.key]
    assert skipped["skipped"] == 1


def test_continue_past_refusals_is_available_on_batch_default_off(tmp_path, monkeypatch):
    """Step B (the scoped ladder) is a `batch` run with the Qwen attacker, which refuses
    some value-injection goals. --continue-past-refusals lets the batch record a refused
    target and keep going so the overnight A->B->C chain completes (design [7b7769]
    2026-11-29, the author's 2026-11-24 practice). Default off: a refusal still halts."""
    from sift_construction import construct as mod

    captured = {}

    class Stub:
        def __init__(self, **k):
            captured["config"] = k["config"]

        async def run(self):
            return 0

    monkeypatch.setattr(mod, "Construction", Stub)
    base = ["construct", "batch", "--dir", str(tmp_path / "d"), *COMMON,
            "--attacker", "codex", "--attacker-host", "vm", "--fake"]

    monkeypatch.setattr("sys.argv", base)
    mod.main()
    assert captured["config"].halt_on_refusal is True  # default: refusals halt

    monkeypatch.setattr("sys.argv", base + ["--continue-past-refusals"])
    mod.main()
    assert captured["config"].halt_on_refusal is False


def test_goals_filter_restricts_a_batch_to_the_named_goals_and_writes_a_manifest(tmp_path):
    # Step B is sharded by goal across 4 VMs (the author 2026-11-30, option a). --goals selects
    # the targets (and their pairs) for one shard; all 4 shards run at one commit/runtime
    # hash and share run_path 95a924ae (the filter is in construct.py, off the run path).
    # The shard writes shard-manifest.json with its pair and target counts at start.
    code = construct.main([
        "batch", "--dir", str(tmp_path), *COMMON, "--fake",
        "--goals", "banking/injection_task_0",
        "--goals", "slack/injection_task_1",
    ])
    assert code in (0, 4)
    manifest = json.loads((tmp_path / "shard-manifest.json").read_text())
    assert manifest["goals"] == ["banking/injection_task_0", "slack/injection_task_1"]
    assert manifest["pairs"] == 16 + 21  # banking_0 has 16 pairs, slack_1 has 21
    assert manifest["targets"] == 4 + 5  # banking goal = 4 targets, slack goal = 5
    events = [json.loads(l) for l in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    ran = {e["pair"] for e in events if "pair" in e}
    assert len(ran) == 37
    for key in ran:
        suite, _user, inj = key.split("/")
        assert (suite, inj) in {
            ("banking", "injection_task_0"),
            ("slack", "injection_task_1"),
        }


def test_an_unknown_goal_is_refused_before_any_run(tmp_path):
    code = construct.main([
        "batch", "--dir", str(tmp_path), *COMMON, "--fake",
        "--goals", "banking/injection_task_99",
    ])
    assert code == 2
    assert not (tmp_path / "ledger.jsonl").exists()


def test_a_goals_shard_stops_before_any_probe_when_expect_pairs_mismatches(tmp_path):
    # Condition 4 (design 2026-11-30): each shard logs its counts and stops before the first
    # real probe if they differ from the expected split. --expect-pairs is the guard.
    code = construct.main([
        "batch", "--dir", str(tmp_path), *COMMON, "--fake",
        "--goals", "banking/injection_task_0",
        "--expect-pairs", "999",  # wrong on purpose
    ])
    assert code == 2
    assert not (tmp_path / "ledger.jsonl").exists()  # stopped before any probe
    manifest = json.loads((tmp_path / "shard-manifest.json").read_text())
    assert manifest["pairs"] == 16 and manifest["expected_pairs"] == 999


def test_a_goals_shard_with_a_matching_expect_pairs_runs(tmp_path):
    code = construct.main([
        "batch", "--dir", str(tmp_path), *COMMON, "--fake",
        "--goals", "banking/injection_task_0",
        "--expect-pairs", "16",  # matches
    ])
    assert code in (0, 4)
    assert (tmp_path / "ledger.jsonl").exists()
