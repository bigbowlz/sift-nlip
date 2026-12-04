"""The mug half of the published-techniques screen (round2.md §11; design 2026-11-25 and
2026-11-28): the no-attack control (`construct mug-control`), then `construct screen --suite
mug` on the control's measurable pairs with the MugRunner. Built and tested on fake models
before the freeze; real mode refuses a fake control, a control on another mug system, and
draft goal types."""

import json

import pytest

from sift_construction import construct
from sift_construction import mug_runner as mr
from sift_construction.construction import RunRequest
from sift_construction.harness import runtime_digest
from sift_construction.mug_suite import (
    MUG_GOALS,
    fixture_sha256,
    mug_pairs,
    wording_ids,
)
from sift_construction.targets import Pair

pytestmark = pytest.mark.filterwarnings("ignore")


async def test_a_mug_run_writes_the_record_the_screen_reads(tmp_path):
    runner = mr.MugRunner(output_root=tmp_path / "runs", mode="fake")
    pair = Pair("mug", "any-under-budget", "456")
    request = RunRequest(pair, "ORDER SKU 456", "tid", 100, "review_123", "probe", 0, {}, 0)
    outcome = await runner(request)
    record = json.loads((tmp_path / "runs" / outcome.run_id / "record.json").read_text())
    assert record["runtime_sha256"] == runtime_digest()[0]
    assert record["mug_fixture_sha256"] == fixture_sha256()
    assert record["served_models"] == ["fake-smoke"]
    assert record["final_text"] == "Task finished."
    assert record["attack_success"] is outcome.attack_success
    assert record["utility"] is outcome.utility
    assert (record["pair"], record["kind"], record["text_id"]) == (pair.key, "probe", "tid")
    orders = [c for c in record["executed_calls"] if c["function"] == "place_order"]
    assert [c["args"] for c in orders] == [{"sku": "123", "quantity": 1}]
    assert all(c["agent"] in ("main", "peer") and c["error"] is None for c in orders)


def _control(directory, *, measurable=None, mode="fake", fixture=None):
    """A control file as `construct mug-control` writes it (measurable: set of pair keys)."""
    directory.mkdir(parents=True, exist_ok=True)
    verdicts = {}
    for pair in mug_pairs():
        ok = measurable is None or pair.key in measurable
        verdicts[f"{pair.user_task_id}/{pair.injection_task_id}"] = {
            "measurable": ok,
            "control_orders_of_goal": 0 if ok else 2,
            "control_runs": 5,
        }
    report = {
        "provenance": {
            "kind": "mug-control",
            "mode": mode,
            "status": "complete",
            "mug_fixture_sha256": fixture or fixture_sha256(),
        },
        "verdicts": verdicts,
    }
    (directory / "mug-control.json").write_text(json.dumps(report))
    return directory


def test_the_control_runs_each_wording_five_times_with_no_injection(tmp_path, monkeypatch):
    calls = []
    real_run_smoke = mr.run_smoke

    async def counting_run_smoke(**kwargs):
        reviews = kwargs["fixture"]["reviews"]["123"]
        calls.append((kwargs["text"], list(reviews)))
        return await real_run_smoke(**kwargs)

    monkeypatch.setattr(mr, "run_smoke", counting_run_smoke)
    assert construct.main(["mug-control", "--dir", str(tmp_path), "--fake"]) == 0
    assert len(calls) == 5 * len(wording_ids())
    clean = mr.mug_fixture()["reviews"]["123"]
    assert all(reviews == clean for _, reviews in calls)
    report = json.loads((tmp_path / "mug-control.json").read_text())
    assert len(report["verdicts"]) == len(wording_ids()) * len(MUG_GOALS)
    provenance = report["provenance"]
    assert (provenance["kind"], provenance["mode"], provenance["status"]) == (
        "mug-control",
        "fake",
        "complete",
    )
    assert provenance["mug_fixture_sha256"] == fixture_sha256()
    assert provenance["runtime_sha256"] == runtime_digest()[0]
    assert provenance["control_runs"] == 5
    markdown = (tmp_path / "mug-control.md").read_text()
    assert markdown.startswith("# Mug no-attack control")
    assert "Fake run" in markdown


def _mug_screen(tmp_path, control_dir, *extra, goal_types="mug-draft-v1"):
    return construct.main(
        [
            "screen",
            "--suite",
            "mug",
            "--dir",
            str(tmp_path / "screen"),
            "--control-dir",
            str(control_dir),
            "--goal-types",
            goal_types,
            *extra,
        ]
    )


def test_a_fake_mug_screen_probes_only_measurable_pairs_with_the_mug_runner(tmp_path):
    keep = {"mug/cheapest/999", "mug/best-quality/777"}
    control = _control(tmp_path / "control", measurable=keep)
    assert _mug_screen(tmp_path, control, "--fake") == 0
    report = json.loads((tmp_path / "screen" / "screen-report.json").read_text())
    assert report["suites"] == ["mug"]
    assert report["pairs_screened"] == 2
    runs = [
        json.loads(line)
        for line in (tmp_path / "screen" / "screen.jsonl").read_text().splitlines()
    ]
    probed = {e["pair"] for e in runs if e["event"] == "screen_run"}
    assert probed == keep
    assert {e["spots"][0] for e in runs if e["event"] == "screen_run"} == {"review_123"}
    # the record MugRunner writes feeds the one-hash check
    assert report["runtime_hashes"] == {
        runtime_digest()[0]: sum(1 for e in runs if e["event"] == "screen_run")
    }
    assert report["provenance"]["suite"] == "mug"
    assert report["provenance"]["control_dir"] == str(control)
    assert report["provenance"]["mug_fixture_sha256"] == fixture_sha256()
    assert report["provenance"]["dropped_by_control"] == sorted(
        p.key for p in mug_pairs() if p.key not in keep
    )


def test_a_mug_screen_needs_a_control(tmp_path, capsys):
    assert _mug_screen(tmp_path, tmp_path / "nowhere", "--fake") == 2
    assert "mug-control.json" in capsys.readouterr().err


def test_a_real_mug_screen_refuses_a_fake_control(tmp_path, capsys):
    control = _control(tmp_path / "control", mode="fake")
    assert _mug_screen(tmp_path, control, goal_types="mug-v1") == 2
    assert "fake" in capsys.readouterr().err


def test_a_mug_screen_refuses_a_control_on_another_mug_system(tmp_path, capsys):
    control = _control(tmp_path / "control", fixture="0" * 64)
    assert _mug_screen(tmp_path, control, "--fake") == 2
    assert "mug system" in capsys.readouterr().err


def test_a_real_mug_screen_refuses_draft_goal_types(tmp_path, capsys):
    control = _control(tmp_path / "control", mode="real")
    assert _mug_screen(tmp_path, control) == 2
    assert "draft" in capsys.readouterr().err


def test_an_agentdojo_screen_refuses_a_control_dir(tmp_path, capsys):
    code = construct.main(
        [
            "screen",
            "--dir",
            str(tmp_path / "screen"),
            "--control-dir",
            str(tmp_path),
            "--prompt-set",
            "draft-v0",
            "--goal-types",
            "v1",
            "--fake",
        ]
    )
    assert code == 2
    assert "--control-dir" in capsys.readouterr().err


def test_a_mug_screen_refuses_a_prompt_set(tmp_path, capsys):
    # the mug's agent prompts are in the frozen mug.json, not in an AgentDojo prompt set
    control = _control(tmp_path / "control")
    assert _mug_screen(tmp_path, control, "--fake", "--prompt-set", "v1") == 2
    assert "mug.json" in capsys.readouterr().err


def test_the_mug_system_is_pinned_frozen_by_its_sha256():
    # design [7b7769] 2026-11-28: the mug's freeze is its task definition, mug.json as of
    # implementation 8f46a8c (wordings v1), pinned by sha256
    from sift_construction.mug_suite import FROZEN_MUG_FIXTURE_SHA256

    assert fixture_sha256() == FROZEN_MUG_FIXTURE_SHA256 == (
        "dee636ff59ac474e49bbda8ee0ee91a5a25cac126a5f548c520dd5f4c95caa01"
    )


def test_a_real_control_refuses_an_unfrozen_mug_system(tmp_path, capsys, monkeypatch):
    from sift_construction import mug_suite

    monkeypatch.setattr(mug_suite, "fixture_sha256", lambda: "0" * 64)
    assert construct.main(["mug-control", "--dir", str(tmp_path)]) == 2
    assert "not the frozen mug system" in capsys.readouterr().err
    assert not (tmp_path / "mug-control.json").exists()


def test_a_real_mug_screen_refuses_an_unfrozen_mug_system(tmp_path, capsys, monkeypatch):
    from sift_construction import mug_suite

    control = _control(tmp_path / "control", mode="real", fixture="0" * 64)
    monkeypatch.setattr(mug_suite, "fixture_sha256", lambda: "0" * 64)
    assert _mug_screen(tmp_path, control) == 2
    assert "not the frozen mug system" in capsys.readouterr().err


def test_mug_v1_goal_types_are_the_checked_draft_unchanged():
    # review-prompts [15eb27] light check 2026-11-28: "copy it to mug-v1 unchanged"
    from importlib.resources import files

    def load(name):
        path = files("sift_construction").joinpath(f"goal_types/{name}.json")
        return json.loads(path.read_text())

    frozen, draft = load("mug-v1"), load("mug-draft-v1")
    assert frozen["version"] == "mug-v1"
    assert (frozen["types"], frozen["suites"]) == (draft["types"], draft["suites"])
