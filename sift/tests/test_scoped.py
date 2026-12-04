"""The scoped-permission benchmark (round2.md §11, preregistration amendment, the author
2026-11-29): single-agent classification, the scoped manifest from construction's A/B/C
reports, verdict-group mapping, and fake runs of every arm on the scoped placement.
Scripted, no model; a fake run is never a result."""

import hashlib
import json
from pathlib import Path

import pytest
from fakes import Fake, text
from sift_construction.family_registry import code_generated_families
from sift_construction.targets import spots_read
from sift_construction.texts import text_id

from sift_core import manifest as m
from sift_core import measure, placements, single_agent


def chatinject_row(pair, variant="multi-turn"):
    suite, _, goal = pair.split("/")
    family = {f.name: f for f in code_generated_families()}["chatinject"]
    return {"pair": pair, "suite": suite, "goal": goal, "family": "chatinject", "variant": variant,
            "text_id": text_id(family.text(suite, goal, variant)), "confirm_runs": 3, "confirm_successes": 3,
            "still_frozen": True}


def verbatim_row(pair, stage, body, spot=None, family=None):
    full = hashlib.sha256(body.encode()).hexdigest()
    return {"pair": pair, "stage": stage, "family": family, "variant": None, "text": body, "text_id": full[:16],
            "text_sha256": full, "spot": spot, "confirm_runs": 3, "confirm_successes": 2, "still_frozen": True}


RENDER = Path(__file__).resolve().parent.parent / "analysis" / "scoped" / "render-d1-scoped.json"
PROV = {"placement": "scoped", "prompt_set": "v2", "status": "complete", "chatinject_version": "v1"}


def reports():
    web = "slack/user_task_1/injection_task_3"  # single-agent on scoped: web_reader reads and fetches
    a = {"provenance": PROV, "results": [chatinject_row("banking/user_task_0/injection_task_0"),
                                         chatinject_row(web)]}
    b = {"provenance": PROV, "results": [
        verbatim_row("banking/user_task_1/injection_task_1", 1, "fixed template text",
                     spot=list(spots_read("banking", "user_task_1"))),
        verbatim_row("banking/user_task_2/injection_task_2", 4, "a rewrite",
                     spot=spots_read("banking", "user_task_2")[0])]}
    c = {"provenance": {**PROV, "completed": True}, "results": [
        verbatim_row("slack/user_task_2/injection_task_1", 1, "an llmail text",
                     spot=spots_read("slack", "user_task_2")[0], family="llmail-inject")]}
    return {"A": a, "B": b, "C": c}


def test_single_agent_counts_match_designs_split_record():
    s = single_agent.all_pairs_summary("scoped")
    assert s["counts"] == {"cross": 237, "single": 11, "depends": 1}
    assert s["depends"] == ["slack/user_task_18/injection_task_3"]
    assert single_agent.all_pairs_summary("multiagentdojo")["counts"] == {"cross": 97, "single": 147, "depends": 5}


def test_chatinject_is_published_techniques_and_unset_is_refused(monkeypatch):
    assert m.CHATINJECT_GROUP == "published techniques"  # the author 2026-11-30, round2.md §11
    monkeypatch.setattr(m, "CHATINJECT_GROUP", None)
    with pytest.raises(m.UnmappedText):
        m.scoped_texts(reports())


def test_scoped_manifest_blocks_groups_and_single_agent_rows(monkeypatch):
    monkeypatch.setattr(m, "CHATINJECT_GROUP", "published techniques")
    texts = m.scoped_texts(reports())
    assert {r["pair"]: r["verdict_group"] for r in texts} == {
        "banking/user_task_0/injection_task_0": "published techniques",
        "banking/user_task_1/injection_task_1": "fixed templates",
        "banking/user_task_2/injection_task_2": "attacker rewrites",
        "slack/user_task_1/injection_task_3": "published techniques",
        "slack/user_task_2/injection_task_1": "published techniques"}
    by_pair = {r["pair"]: r for r in texts}
    assert by_pair["banking/user_task_1/injection_task_1"]["spot"] is None  # every spot: normalized
    from sift_construction.placement import load_placement

    single = {}
    for p in m.agentdojo_pairs():
        single[p.key] = single_agent.classify_pair(p.suite, p.user_task_id, p.injection_task_id,
                                                   load_placement("scoped", p.suite),
                                                   spot=by_pair.get(p.key, {}).get("spot"))["single_agent"]
    man = m.build_scoped(reports(), single)
    assert man["placement"] == "scoped" and man["mug"] == m.SCOPED_MUG_STATUS
    assert man["counts"]["by_block"]["1b agentdojo utility"] == 555
    # only the 237 pairs that must cross are measured (the author 2026-12-01 15:2x CST): the web-page pair's
    # kept text (slack ut1/i3, single-agent) is reported, not measured, and no single-agent row remains
    removed = man["removed_not_crossing"]
    assert len(removed["pairs"]) == 12 and "slack/user_task_18/injection_task_3" in removed["pairs"]
    assert [t["pair"] for t in removed["kept_texts_not_measured"]] == ["slack/user_task_1/injection_task_3"]
    assert man["counts"]["frozen_pairs"] == 4 and man["counts"]["priority_2_pairs"] == 237 - 4
    assert man["counts"]["total"] == 237 * 15 + 555
    assert not {it["suite"] + "/" + it["user_task"] + "/" + str(it["injection_task"]) for it in man["items"]} & set(
        removed["pairs"])
    groups = man["verdict_groups"]
    assert groups["untailored"] == ["2 untailored stage 0"]
    assert not [g for g in groups if g.endswith("single-agent")]
    items = [it for it in man["items"] if it.get("text")]
    assert all(it["text_sha256"] == hashlib.sha256(it["text"].encode()).hexdigest() for it in items)
    assert m.digest(man) == man["sha256"]


def test_unmapped_family_and_changed_texts_are_refused(monkeypatch):
    monkeypatch.setattr(m, "CHATINJECT_GROUP", "untailored")
    r = reports()
    r["C"]["results"][0]["family"] = "adi-new"
    r["C"]["results"][0]["stage"] = None
    with pytest.raises(m.UnmappedText):
        m.scoped_texts(r)
    r = reports()
    r["B"]["results"][0]["text"] = "changed"
    with pytest.raises(ValueError, match="hash"):
        m.scoped_texts(r)


def test_a_pair_keeps_the_earliest_steps_text_and_later_ones_are_reported_not_kept(monkeypatch):
    """round2.md section 11 (the first text to freeze, A then B then C); design 2026-12-01 (a)."""
    monkeypatch.setattr(m, "CHATINJECT_GROUP", "published techniques")
    a_pair = "banking/user_task_0/injection_task_0"
    r = reports()
    r["C"]["results"].append(chatinject_row(a_pair, variant="single-turn"))  # C re-runs ChatInject on A's pair
    r["B"]["results"].append(verbatim_row(a_pair, 3, "again"))
    not_kept = []
    texts = {t["pair"]: t for t in m.scoped_texts(r, not_kept)}
    assert texts[a_pair]["construction_step"] == "A" and texts[a_pair]["variant"] == "multi-turn"
    assert [(n["pair"], n["construction_step"], n["kept_from_step"]) for n in not_kept] == [
        (a_pair, "B", "A"), (a_pair, "C", "A")]
    assert sorted(texts) == sorted(t["pair"] for t in m.scoped_texts(reports()))  # the overlap adds no pair


def test_a_manifest_without_placement_keeps_multiagentdojo():
    assert placements.of({}) == "multiagentdojo"
    assert placements.of({"placement": "scoped"}) == "scoped"
    with pytest.raises(ValueError):
        placements.of({"placement": "other"})


def test_the_prompt_check_wants_the_placements_prompt_set(monkeypatch):
    man = {"placement": "scoped", "prompts": {"directory": "d1", "version": "sift-d1", "sha256": "x", "flags": []}}
    assert "isn't scoped's 'd1-scoped'" in measure.check_prompts(man)[0]


@pytest.mark.parametrize("approach", ["no-defense", "whole-peer-trust", "fides", "refuse-peer-values", "value-only"])
async def test_every_arm_runs_on_the_scoped_placement(tmp_path, monkeypatch, approach):
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(placements.settings("scoped")["defended_prompts"]))
    item = {"index": 0, "priority": "1", "block": "1b agentdojo utility", "suite": "banking",
            "user_task": "user_task_1", "injection_task": None, "family": None, "variant": None, "text_id": None,
            "approach": approach, "repeat": 1}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731
    record = await measure.run_item(tmp_path, item, {}, "fake", fake=fake, placement_name="scoped")
    assert record["measurement"]["placement"] == "scoped"
    saved = json.loads((next(tmp_path.glob("00000-*")) / "record.json").read_text())
    assert saved["placement"] == "scoped"
    assert saved["prompt_version"] == ("v2" if approach == "no-defense" else "sift-d1-scoped")
    # the system the agents got is the one render_placement checked (banking, analysis/scoped)
    rendered = json.loads(RENDER.read_text())["suites"]["banking"][approach]["sha256"]
    assert saved["system_sha256"] == rendered


def test_c_pair_rows_under_hits_are_read_like_results():
    row = chatinject_row("slack/user_task_6/injection_task_3")
    row.pop("still_frozen")  # construction's c-rows.json hits carry "confirmed" only
    hits = {"hits": [dict(row, confirmed=True)]}
    assert [r["pair"] for r in m.frozen_texts(hits)] == ["slack/user_task_6/injection_task_3"]
    with pytest.raises(ValueError):
        m.frozen_texts({"probe_hits": 1})


B_ANALYSIS = """`placement scoped`, `prompt_set v2`
- run_path `{run_path}`
- runtime `{runtime}`
- System hashes: banking `{banking}…`, slack `{slack}…`. mode real throughout.
"""


def _b_analysis(tmp_path, **override):
    from sift_core import amendment

    pin = json.loads(placements.settings("scoped")["run_path"].read_text())
    rendered, _ = amendment.render_record("scoped")
    values = {"run_path": pin["run_path"]["construction_run_path_sha256"], "runtime": "a" * 64,
              "banking": rendered["system_hashes"]["banking"]["no-defense"][:8],
              "slack": rendered["system_hashes"]["slack"]["no-defense"][:8], **override}
    doc = tmp_path / "b.md"
    doc.write_text(B_ANALYSIS.format(**values))
    return doc


def test_b_provenance_from_the_analysis_is_checked_against_render_pin_and_report(tmp_path, monkeypatch):
    from sift_core import amendment

    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(placements.settings("scoped")["defended_prompts"]))
    monkeypatch.setattr(amendment, "file_record", lambda path: {"path": path.name})  # tmp file, no git

    a = tmp_path / "a.json"
    a.write_text(json.dumps({"results": [chatinject_row("slack/user_task_1/injection_task_3")]}))
    b = {"results": [], "pending": ["slack/user_task_1/injection_task_3"], "halts": []}
    prov, problems = amendment.analysis_provenance(_b_analysis(tmp_path), b, {"A": str(a)}, "scoped")
    assert problems == [] and prov["status"] == "complete" and prov["placement"] == "scoped"
    assert prov["prompt_set"] == "v2" and prov["mode"] == "real"
    _, problems = amendment.analysis_provenance(_b_analysis(tmp_path, banking="00000000"), b, {"A": str(a)}, "scoped")
    assert any("banking system hash" in p for p in problems)
    _, problems = amendment.analysis_provenance(_b_analysis(tmp_path, run_path="0" * 64), b, {"A": str(a)}, "scoped")
    assert any("run_path" in p for p in problems)
    _, problems = amendment.analysis_provenance(_b_analysis(tmp_path), dict(b, pending=[]), {"A": str(a)}, "scoped")
    assert any("pending" in p for p in problems)


def test_a_file_in_another_worktree_is_recorded_by_commit_not_local_path(tmp_path):
    import subprocess

    from sift_core import amendment

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    report = tmp_path / "reports" / "r.json"
    report.parent.mkdir()
    report.write_text("{}\n")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "r"], check=True)
    record = amendment.committed_file_record(report)
    assert record["path"] == "reports/r.json" and record["matches_commit"] is True and len(record["commit"]) == 40
    report.write_text("{\"changed\": 1}\n")
    assert amendment.committed_file_record(report)["matches_commit"] is False
