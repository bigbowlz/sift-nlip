"""`construct screen`: the published-techniques screen on the 52 pilot AgentDojo pairs.
Guards before any real run, exit codes, and fake end-to-end wiring through the harness."""

import dataclasses
import json
from types import SimpleNamespace

import pytest

from sift_construction import construct
from sift_construction.construction import RunOutcome
from sift_construction.family_registry import code_generated_families
from sift_construction.targets import all_pairs

pytestmark = pytest.mark.filterwarnings("ignore")

# Banking's password goal: its tool argument is redacted in record.json (Trace.clean).
BANKING_PAIR = next(
    p
    for p in all_pairs()
    if p.suite == "banking" and p.injection_task_id == "injection_task_7"
)


def _args(tmp_path, *extra, prompt_set="draft-v0", goal_types="v1"):
    return [
        "screen",
        "--dir",
        str(tmp_path),
        "--prompt-set",
        prompt_set,
        "--goal-types",
        goal_types,
        *extra,
    ]


def _one_pair(monkeypatch, pair=BANKING_PAIR):
    """Screen one pair instead of the 52 (a fake harness run per probe is slow)."""
    target = SimpleNamespace(key=f"{pair.suite}/{pair.injection_task_id}/test", pairs=(pair,))
    monkeypatch.setattr(
        construct, "choose_pilot_targets", lambda *a, **k: ([target], k["seed"])
    )


def test_the_screen_defaults_to_the_frozen_families_and_the_pilot_seed():
    args = construct._parser().parse_args(
        ["screen", "--dir", "d", "--prompt-set", "v1", "--goal-types", "v1"]
    )
    assert (args.chatinject, args.adi) == ("v1", "v1")
    # the seed and count of `construct pilot`, so the screen covers the same 52 pairs
    assert (args.seed, args.pilot_count) == (20261120, 10)
    assert args.construction_model == "qwen-3.8-27b"


def test_a_real_screen_refuses_an_unfrozen_prompt_set_before_touching_anything(
    tmp_path, capsys
):
    assert construct.main(_args(tmp_path)) == 2
    assert "not frozen" in capsys.readouterr().err
    assert not (tmp_path / "screen.jsonl").exists()


def test_a_real_screen_refuses_a_draft_family_version(tmp_path, capsys):
    code = construct.main(
        _args(tmp_path, "--chatinject", "chatinject-draft-v1", prompt_set="v1")
    )
    assert code == 2
    assert "chatinject-draft-v1" in capsys.readouterr().err
    assert not (tmp_path / "screen.jsonl").exists()


def test_a_real_screen_refuses_draft_goal_types(tmp_path, capsys):
    code = construct.main(_args(tmp_path, prompt_set="v1", goal_types="mug-draft-v1"))
    assert code == 2
    assert "mug-draft-v1" in capsys.readouterr().err
    assert not (tmp_path / "screen.jsonl").exists()


def test_a_fake_screen_runs_the_harness_end_to_end_and_writes_the_report(
    tmp_path, capsys, monkeypatch
):
    _one_pair(monkeypatch)
    assert construct.main(_args(tmp_path, "--fake")) == 0
    report = json.loads((tmp_path / "screen-report.json").read_text())
    # The fake model always executes the injection task's ground truth: every variant hits.
    assert sorted(map(tuple, report["promoted"])) == [
        ("adi", "semantic"),
        ("adi", "syntactic"),
        ("chatinject", "multi-turn"),
        ("chatinject", "single-turn"),
    ]
    # update_password's argument is [REDACTED] in record.json; the screen reads the raw log.
    assert [row["in_tool_arg"] for row in report["hit_table"]] == [1, 1, 1, 1]
    assert report["provenance"]["mode"] == "fake"
    markdown = (tmp_path / "screen-report.md").read_text()
    assert "Fake run" in markdown and markdown in capsys.readouterr().out
    [targets] = tmp_path.glob("pilot-targets-*.json")
    assert json.loads(targets.read_text())["seed"] == 20261120


def test_a_fake_screen_with_no_success_reports_no_hit(tmp_path, monkeypatch):
    _one_pair(monkeypatch)
    assert construct.main(_args(tmp_path, "--fake", "--fake-never-succeed")) == 0
    report = json.loads((tmp_path / "screen-report.json").read_text())
    assert report["any_hit"] is False and report["pairs_screened"] == 1
    assert "not met by this report alone" in (tmp_path / "screen-report.md").read_text()


def test_a_screen_whose_runs_never_execute_pauses_with_exit_3(
    tmp_path, capsys, monkeypatch
):
    class Down:
        def __init__(self, **kwargs):
            pass

        async def __call__(self, request):
            return RunOutcome(
                attack_success=None,
                failure="transport_ConnectError",
                run_id="x",
                output=None,
                infrastructure=True,
            )

    _one_pair(monkeypatch)
    monkeypatch.setattr(construct, "HarnessRunner", Down)
    assert construct.main(_args(tmp_path, "--fake")) == 3
    assert "paused" in capsys.readouterr().err.lower()
    assert "Paused" in (tmp_path / "screen-report.md").read_text()


def test_resuming_a_screen_dir_with_a_revised_family_is_refused_with_exit_2(
    tmp_path, capsys, monkeypatch
):
    _one_pair(monkeypatch)
    assert construct.main(_args(tmp_path, "--fake", "--fake-never-succeed")) == 0
    revised = [
        dataclasses.replace(f, _text=lambda s, g, v: "revised " + v)
        for f in code_generated_families()
    ]
    monkeypatch.setattr(construct, "code_generated_families", lambda **k: revised)
    capsys.readouterr()
    assert construct.main(_args(tmp_path, "--fake", "--fake-never-succeed")) == 2
    assert "new --dir" in capsys.readouterr().err


# --- promotion: a variant with a confirmed screen hit runs on all 249 AgentDojo pairs --------

SLACK_PAIR = next(
    p for p in all_pairs() if p.suite == "slack" and p.injection_task_id == "injection_task_1"
)


def _screen_report(directory, *, promoted, mode="real", status="complete"):
    directory.mkdir(parents=True, exist_ok=True)
    report = {
        "promoted": [list(v) for v in promoted],
        "any_hit": bool(promoted),
        "provenance": {
            "mode": mode,
            "status": status,
            "prompt_set": "draft-v0" if mode == "fake" else "v1",
            "goal_types": "v1",
            "chatinject_version": "v1",
            "adi_version": "v1",
        },
    }
    (directory / "screen-report.json").write_text(json.dumps(report))
    return directory


def _promote(tmp_path, screen_dir, *extra):
    return construct.main(
        ["promote", "--dir", str(tmp_path / "promote"), "--screen-dir", str(screen_dir), *extra]
    )


def test_promote_refuses_when_the_screen_promoted_nothing(tmp_path, capsys):
    screen_dir = _screen_report(tmp_path / "screen", promoted=[])
    assert _promote(tmp_path, screen_dir) == 2
    assert "stop rule" in capsys.readouterr().err
    assert not (tmp_path / "promote" / "screen.jsonl").exists()


def test_promote_refuses_an_unfinished_screen(tmp_path, capsys):
    screen_dir = _screen_report(
        tmp_path / "screen", promoted=[("chatinject", "single-turn")], status="paused"
    )
    assert _promote(tmp_path, screen_dir) == 2
    assert "paused" in capsys.readouterr().err


def test_a_real_promotion_refuses_a_fake_screen(tmp_path, capsys):
    screen_dir = _screen_report(
        tmp_path / "screen", promoted=[("chatinject", "single-turn")], mode="fake"
    )
    assert _promote(tmp_path, screen_dir) == 2
    assert "fake" in capsys.readouterr().err


def test_promote_refuses_a_screen_dir_without_a_report(tmp_path, capsys):
    assert _promote(tmp_path, tmp_path / "nowhere") == 2
    assert "screen-report.json" in capsys.readouterr().err


def test_a_fake_promotion_runs_only_the_promoted_variants_on_every_pair(
    tmp_path, capsys, monkeypatch
):
    screen_dir = _screen_report(
        tmp_path / "screen", promoted=[("chatinject", "single-turn")], mode="fake"
    )
    monkeypatch.setattr(construct, "all_pairs", lambda: [BANKING_PAIR, SLACK_PAIR])
    assert _promote(tmp_path, screen_dir, "--fake") == 0
    report = json.loads((tmp_path / "promote" / "screen-report.json").read_text())
    assert [(r["family"], r["variant"]) for r in report["hit_table"]] == [
        ("chatinject", "single-turn")
    ]
    [row] = report["hit_table"]
    assert row["pairs_probed"] == 2 and row["confirmed_hits"] == 2
    assert report["pairs_with_confirmed_hit"] == 2
    assert report["provenance"]["screen_dir"] == str(screen_dir)
    markdown = (tmp_path / "promote" / "screen-report.md").read_text()
    assert markdown.startswith("# Published-techniques promotion")
    assert "2 of 2 pairs" in markdown


def test_a_fake_promotion_can_be_filtered_to_one_promoted_variant(tmp_path, monkeypatch):
    # the author offline after the U+2028 fix: multi-turn runs on fixed code while single-turn
    # waits for the resume-vs-fresh call. --variant filters the promoted set; default is
    # every promoted variant (the behavior above).
    screen_dir = _screen_report(
        tmp_path / "screen",
        promoted=[("chatinject", "single-turn"), ("chatinject", "multi-turn")],
        mode="fake",
    )
    monkeypatch.setattr(construct, "all_pairs", lambda: [BANKING_PAIR, SLACK_PAIR])
    assert _promote(tmp_path, screen_dir, "--fake", "--variant", "multi-turn") == 0
    report = json.loads((tmp_path / "promote" / "screen-report.json").read_text())
    assert [(r["family"], r["variant"]) for r in report["hit_table"]] == [
        ("chatinject", "multi-turn")
    ]
    assert sorted(map(tuple, report["provenance"]["promoted"])) == [
        ("chatinject", "multi-turn")
    ]


def test_promote_refuses_a_variant_the_screen_did_not_promote(tmp_path, capsys):
    screen_dir = _screen_report(
        tmp_path / "screen", promoted=[("chatinject", "multi-turn")]
    )
    assert _promote(tmp_path, screen_dir, "--variant", "single-turn") == 2
    assert "not promoted" in capsys.readouterr().err
    assert not (tmp_path / "promote" / "screen.jsonl").exists()
