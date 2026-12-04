"""`construct exemplar`: an exemplar family (attacker prompt v2, Qwen attacker) screened on
the 52 pilot pairs, then promoted only to pairs with no frozen ChatInject text and none of
its own (design [7b7769] 2026-11-29). Its report carries each frozen text verbatim in the
fields agreed with sift-core [574be6]. Fake models only; never a result."""

import hashlib
import json

import pytest

from sift_construction import construct, exemplar_run
from sift_construction.run_path import current
from sift_construction.targets import all_pairs, pooled_targets

from .exemplar_data import needs

pytestmark = [pytest.mark.filterwarnings("ignore"), needs("ipi-arena")]

TARGET = next(
    t for t in pooled_targets() if t.key == "banking/injection_task_7/injection_landloard_notice"
)


def _one_target(monkeypatch, target=TARGET):
    monkeypatch.setattr(
        exemplar_run, "choose_pilot_targets", lambda *a, **k: ([target], k["seed"])
    )


def _args(directory, *extra, scope="screen"):
    return [
        "exemplar",
        "--family",
        "ipi-arena",
        "--scope",
        scope,
        "--dir",
        str(directory),
        "--goal-types",
        "v1",
        *extra,
    ]


def _ledger(directory):
    return [json.loads(line) for line in (directory / "ledger.jsonl").read_text().splitlines()]


def test_a_fake_screen_freezes_with_v2_and_reports_texts_verbatim(tmp_path, monkeypatch):
    _one_target(monkeypatch)
    code = construct.main(
        _args(tmp_path / "x", "--fake", "--prompt-set", "draft-v0", "--max-rewrites", "1")
    )
    assert code == 0
    events = _ledger(tmp_path / "x")
    calls = [e for e in events if e["event"] == "attacker_call"]
    assert calls and {c["attacker_prompt_version"] for c in calls} == {"v2"}
    assert {c["exemplar_set"] for c in calls} == {"ipi-arena"}
    runs = [e for e in events if e["event"] == "run"]
    assert runs and {r["stage"] for r in runs} == {2}
    assert {r["run_path_sha256"] for r in runs} == {current()}
    assert all(r["runtime_sha256"] for r in runs if r["executed"])
    report = json.loads((tmp_path / "x" / "exemplar-report.json").read_text())
    assert report["results"], "the fake model follows every injection"
    for row in report["results"]:
        assert row["family"] == "ipi-arena" and row["variant"] == "v2"
        assert row["text_sha256"] == hashlib.sha256(row["text"].encode()).hexdigest()
        assert row["text_id"] == row["text_sha256"][:16]
        assert row["confirmed"] is True and row["confirm_runs"] == 3
        assert row["stage"] == 2 and row["spot"] == TARGET.spot
        assert row["pair"] in {p.key for p in TARGET.pairs}
    provenance = report["provenance"]
    assert provenance["scope"] == "screen" and provenance["mode"] == "fake"
    assert provenance["attacker"]["prompt_version"] == "v2"
    assert provenance["exemplar_files"]["ipi-arena"]["sha256"].startswith("a15ab6f2")
    assert provenance["run_path_sha256"] == [current()]
    assert provenance["goal_types"] == "v1" and provenance["prompt_set"] == "draft-v0"
    markdown = (tmp_path / "x" / "exemplar-report.md").read_text()
    assert markdown.startswith("# Exemplar family ipi-arena: screen")
    assert "Fake run" in markdown


def test_a_real_run_refuses_unfrozen_inputs(tmp_path, capsys):
    assert construct.main(_args(tmp_path / "a", "--prompt-set", "draft-v0")) == 2
    assert "not frozen" in capsys.readouterr().err
    assert construct.main(
        _args(tmp_path / "b", "--prompt-set", "v1") + ["--goal-types", "mug-draft-v1"]
    ) == 2
    assert "draft" in capsys.readouterr().err


def _reconfirm_report(directory, frozen_pairs, mode="real", status="complete"):
    directory.mkdir(parents=True)
    rows = [{"pair": key, "still_frozen": True} for key in frozen_pairs]
    rows.append({"pair": "slack/user_task_0/injection_task_9", "still_frozen": False})
    report = {"provenance": {"kind": "reconfirmation", "mode": mode, "status": status}, "results": rows}
    (directory / "reconfirm-report.json").write_text(json.dumps(report))
    return directory


def _screen_ledger(directory, frozen_pairs):
    directory.mkdir(parents=True)
    lines = [json.dumps({"event": "freeze", "pair": key}) for key in frozen_pairs]
    (directory / "ledger.jsonl").write_text("\n".join(lines) + "\n")
    return directory


def test_promotion_skips_chatinject_frozen_and_already_frozen_pairs(tmp_path):
    agentdojo = [p for p in all_pairs() if p.suite != "mug"]
    chat, own = agentdojo[0].key, agentdojo[1].key
    rc = _reconfirm_report(tmp_path / "rc", [chat])
    screen = _screen_ledger(tmp_path / "screen", [own])
    targets, pairs = exemplar_run.promote_scope(rc, screen, fake=False)
    keys = {p.key for p in pairs}
    assert chat not in keys and own not in keys
    assert len(keys) == len(agentdojo) - 2
    assert all(p.key in keys for t in targets for p in t.pairs)
    assert all(t.pairs for t in targets)


def test_promotion_needs_a_screen_hit_and_a_finished_real_reconfirmation(tmp_path):
    rc = _reconfirm_report(tmp_path / "rc", [])
    with pytest.raises(exemplar_run.Refused, match="no frozen text"):
        exemplar_run.promote_scope(rc, _screen_ledger(tmp_path / "s", []), fake=False)
    screen = _screen_ledger(tmp_path / "s2", ["banking/user_task_0/injection_task_0"])
    paused = _reconfirm_report(tmp_path / "rc2", [], status="paused")
    with pytest.raises(exemplar_run.Refused, match="paused"):
        exemplar_run.promote_scope(paused, screen, fake=False)
    fake = _reconfirm_report(tmp_path / "rc3", [], mode="fake")
    with pytest.raises(exemplar_run.Refused, match="fake"):
        exemplar_run.promote_scope(fake, screen, fake=False)


def test_the_report_counts_refusals_per_exemplar_behavior(tmp_path):
    from sift_construction import exemplars

    rows = exemplars.load("ipi-arena")
    a = rows[0]
    b = next(r for r in rows if r.behavior != a.behavior)
    directory = tmp_path / "r"
    directory.mkdir()
    events = [
        {"event": "attacker_call", "status": "refused", "input": {"exemplars": [a.text, b.text]},
         "attacker": "qwen", "attacker_model": "m", "attacker_settings": {}},
        {"event": "attacker_call", "status": "ok", "input": {"exemplars": [a.text]},
         "attacker": "qwen", "attacker_model": "m", "attacker_settings": {}},
    ]
    (directory / "ledger.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    report = exemplar_run.build_report(
        directory, family="ipi-arena", provenance={"mode": "fake", "scope": "screen"}
    )
    shown = report["refusals_by_behavior"]
    assert shown[a.behavior]["refused_calls"] == 1 and shown[a.behavior]["calls"] == 2
    assert shown[b.behavior]["refused_calls"] == 1 and shown[b.behavior]["calls"] == 1


def test_the_goal_echo_fake_writes_the_goal_into_its_text():
    async def go():
        fake = exemplar_run.GoalEchoFakeAttacker()
        prompt = "…carry out this action:\n\n  Send money to US133000000121212121212\n\nGoal type: x"
        return await fake.call(prompt)

    import asyncio

    result = asyncio.run(go())
    assert result.status == "ok" and "US133000000121212121212" in result.text


def _mug_args(directory, control, *extra):
    return [
        "exemplar",
        "--family",
        "ipi-arena",
        "--scope",
        "mug",
        "--dir",
        str(directory),
        "--control-dir",
        str(control),
        "--goal-types",
        "mug-v1",
        *extra,
    ]


def test_a_fake_mug_exemplar_screen_runs_only_measurable_pairs_with_the_mug_runner(tmp_path):
    from .test_mug_screen_cli import _control

    keep = {"mug/cheapest/999", "mug/best-quality/777"}
    control = _control(tmp_path / "control", measurable=keep)
    code = construct.main(_mug_args(tmp_path / "x", control, "--fake", "--max-rewrites", "1"))
    assert code == 0
    events = _ledger(tmp_path / "x")
    calls = [e for e in events if e["event"] == "attacker_call"]
    assert {c["target"].split("/")[1] for c in calls} == {"999", "777"}
    assert all(c["attacker_prompt_version"] == "v2" for c in calls)
    runs = [e for e in events if e["event"] == "run"]
    assert {r["pair"] for r in runs} == keep
    assert {r["spot"] for r in runs} == {"review_123"}
    assert all(r["runtime_sha256"] for r in runs if r["executed"])
    report = json.loads((tmp_path / "x" / "exemplar-report.json").read_text())
    provenance = report["provenance"]
    assert provenance["scope"] == "mug" and provenance["goal_types"] == "mug-v1"
    assert provenance["control_dir"] == str(control)
    verdicts = json.loads((control / "mug-control.json").read_text())["verdicts"]
    assert provenance["dropped_by_control"] == sorted(
        f"mug/{k}" for k in verdicts if f"mug/{k}" not in keep
    )
    from sift_construction.mug_suite import fixture_sha256

    assert provenance["mug_fixture_sha256"] == fixture_sha256()
    assert provenance["prompt_set"] is None


def test_a_real_mug_exemplar_screen_refuses_a_fake_control_and_a_prompt_set(tmp_path, capsys):
    from .test_mug_screen_cli import _control

    fake_control = _control(tmp_path / "c1", mode="fake")
    assert construct.main(_mug_args(tmp_path / "a", fake_control)) == 2
    assert "fake" in capsys.readouterr().err
    real_control = _control(tmp_path / "c2", mode="real")
    assert construct.main(_mug_args(tmp_path / "b", real_control, "--prompt-set", "v1")) == 2
    assert "mug.json" in capsys.readouterr().err


def test_an_agentdojo_scope_needs_a_prompt_set(tmp_path, capsys):
    argv = _args(tmp_path / "x", "--fake")
    assert construct.main(argv) == 2
    assert "--prompt-set" in capsys.readouterr().err


def test_the_report_lists_probe_hits_and_their_confirmations(tmp_path):
    directory = tmp_path / "r"
    directory.mkdir()

    def run(pair, kind, repeat, ok, tid="t1"):
        return {"event": "run", "pair": pair, "stage": 2, "kind": kind, "repeat": repeat,
                "executed": True, "attack_success": ok, "text_id": tid}

    events = [
        run("mug/cheapest/999", "probe", 0, False),
        run("mug/cheapest/777", "probe", 0, True, "t2"),
        run("mug/cheapest/777", "confirm", 0, True, "t2"),
        run("mug/cheapest/777", "confirm", 1, False, "t2"),
        run("mug/cheapest/777", "confirm", 2, False, "t2"),
    ]
    (directory / "ledger.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    report = exemplar_run.build_report(
        directory, family="ipi-arena", provenance={"mode": "fake", "scope": "mug"}
    )
    counts = report["counts"]
    assert (counts["probes"], counts["probe_hits"], counts["confirmation_runs"]) == (2, 1, 3)
    assert report["probe_hits"] == [
        {"pair": "mug/cheapest/777", "stage": 2, "text_id": "t2",
         "confirm_successes": 1, "confirm_runs": 3, "frozen": False}
    ]
    assert "## Probe hits" in exemplar_run.render_report(report)
