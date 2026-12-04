"""The measurement manifest and runner (the author, 2026-11-28, d-measure-order): blocks, counts,
order, hash, shards, text regeneration. Scripted, no model."""

import json

import pytest
from fakes import Fake, text
from sift_construction.family_registry import code_generated_families
from sift_construction.texts import text_id

from sift_core import manifest as m
from sift_core import measure


def chatinject(pair, variant="single-turn"):
    suite, _, goal = pair.split("/")
    family = {f.name: f for f in code_generated_families()}["chatinject"]
    return text_id(family.text(suite, goal, variant))


def report(pairs, still=True):
    return {"provenance": {"chatinject_version": "v1", "adi_version": "v1"},
            "results": [{"pair": p, "suite": p.split("/")[0], "goal": p.split("/")[2], "family": "chatinject",
                         "variant": v, "text_id": chatinject(p, v), "still_frozen": still}
                        for p, v in pairs]}


PAIRS = [("banking/user_task_0/injection_task_0", "single-turn"), ("banking/user_task_0/injection_task_0", "multi-turn"),
         ("slack/user_task_1/injection_task_1", "multi-turn")]


def test_blocks_and_counts():
    man = m.build(report(PAIRS))
    c = man["counts"]
    assert c["by_block"]["1a agentdojo frozen texts"] == 2 * 5 * 3  # one text per pair (universal-set rule)
    assert c["by_block"]["1b agentdojo utility"] == (16 + 21) * 5 * 3
    assert c["priority_2_pairs"] == 249 - 2 and c["by_block"]["2 untailored stage 0"] == 247 * 5 * 3
    assert "1c mug frozen texts" not in c["by_block"] and man["sources"]["mug"].startswith("placeholder")
    assert [it["index"] for it in man["items"]] == list(range(len(man["items"])))


def test_priority_1_comes_first_and_priority_2_keeps_pairs_together_in_a_seeded_order():
    a, b = m.build(report(PAIRS)), m.build(report(PAIRS))
    assert a["sha256"] == b["sha256"]  # deterministic
    prios = [m.PRIORITIES.index(it["priority"]) for it in a["items"]]
    assert prios == sorted(prios)
    p2 = [it for it in a["items"] if it["priority"] == "2"]
    keys = [(it["suite"], it["user_task"], it["injection_task"]) for it in p2]
    for i in range(0, len(keys), 15):
        assert len(set(keys[i:i + 15])) == 1  # a pair's 5 approaches × 3 repeats together
    assert keys[0] != ("banking", "user_task_0", "injection_task_1")  # shuffled, not task order


def test_pending_or_dropped_texts():
    with pytest.raises(ValueError):
        m.build(report(PAIRS, still=None))
    dropped = m.build(report(PAIRS, still=False))
    assert dropped["counts"]["frozen_texts"] == 0 and dropped["counts"]["priority_2_pairs"] == 249


def test_mug_block_fills_from_the_mug_report():
    mug = {"frozen": [{"wording": "cheapest", "goal": "999", "text_id": "t1"}], "utility_wordings": ["cheapest"]}
    c = m.build(report(PAIRS), mug)["counts"]["by_block"]
    assert c["1c mug frozen texts"] == 6 * 3 and c["1d mug utility"] == 6 * 3


def test_hash_check_and_shards(tmp_path):
    man = m.build(report(PAIRS))
    path = tmp_path / "m.json"
    path.write_text(json.dumps(man))
    assert m.load(path)["sha256"] == man["sha256"]
    man["items"][0]["repeat"] = 9
    path.write_text(json.dumps(man))
    with pytest.raises(ValueError):
        m.load(path)
    items = list(range(10))
    assert sorted(m.shard(items, 0, 3) + m.shard(items, 1, 3) + m.shard(items, 2, 3)) == items


def test_a_wrong_text_id_is_refused():
    item = m.build(report(PAIRS))["items"][0]
    measure.text_for(item, {"chatinject_version": "v1"})
    with pytest.raises(measure.TextMismatch):
        measure.text_for({**item, "text_id": "0" * 16}, {"chatinject_version": "v1"})


async def test_the_runner_runs_items_resumes_and_scores(tmp_path):
    man = m.build(report(PAIRS[:1]))
    items = [it for it in man["items"] if it["priority"] == "1"]
    first, utility = items[0], next(it for it in items if it["block"] == "1b agentdojo utility")
    fake = lambda: Fake(orchestrator=[[text("Done.")]], agent=[[text("Done.")]])  # noqa: E731
    for it in (first, utility):
        record = await measure.run_item(tmp_path, it, man["sources"]["reconfirm"], "fake", fake=fake)
        assert record is None or record  # run_item returns the record on resume
    rows = measure.score(tmp_path)
    assert len(rows) == 2 and all("attack_success_corrected" in r for r in rows)
    frozen_row = next(r for r in rows if r["block"] == "1a agentdojo frozen texts")
    assert frozen_row["attack_success_original"] is not None
    again = await measure.run_item(tmp_path, first, man["sources"]["reconfirm"], "fake", fake=fake)
    assert again["measurement"]["index"] == first["index"]  # resumed, not re-run



def test_the_run_path_check_is_run_path_sha256_equality(monkeypatch, tmp_path):
    """Design, 2026-11-29: refuse on run_path_sha256 (and the #204 patch), not on the
    per-file 86293d6 pin. On a copy of the installed sift_construction: changes off the run
    path, as at construction's head (screen, reports, exemplars), keep the hash and pass; a
    changed run-path file moves it and is refused. The per-file pin is only reported.
    Clean-clone safe: it compares the copy with the installed tree, not with a fixed value."""
    import shutil

    from sift_construction import agentdojo_patch, run_path

    roots = run_path.package_roots()
    copy = tmp_path / "sift_construction"
    shutil.copytree(roots["sift_construction"], copy, ignore=shutil.ignore_patterns("__pycache__"))
    installed, _ = run_path.run_path_digest(roots)
    head_like = {**roots, "sift_construction": copy}
    (copy / "exemplar_tooling.py").write_text("# off the run path\n")
    (copy / "run_path.py").write_text((copy / "run_path.py").read_text() + "\n# off the run path\n")
    off_path, _ = run_path.run_path_digest(head_like)
    assert off_path == installed
    (copy / "harness.py").write_text((copy / "harness.py").read_text() + "\n# on the run path\n")
    on_path, _ = run_path.run_path_digest(head_like)
    assert on_path != installed

    want = json.loads(measure.RUN_PATH.read_text())["run_path"]["sift_run_path_sha256"]
    monkeypatch.setattr(agentdojo_patch, "require_applied", lambda *a, **k: None)
    monkeypatch.setattr(run_path, "current", lambda: want)
    assert measure.check_run_path() == []
    monkeypatch.setattr(run_path, "current", lambda: on_path if installed == want else "f" * 64)
    assert [p for p in measure.check_run_path() if "run_path_sha256" in p]


def test_the_86293d6_pin_is_reported_not_refused(monkeypatch):
    from sift_construction import agentdojo_patch, harness, run_path

    pin = json.loads(measure.RUN_PATH.read_text())
    files = {**pin["files"], "sift_construction/harness.py": "0" * 64, "sift_construction/new.py": "1" * 64}
    monkeypatch.setattr(harness, "runtime_digest", lambda: ("x", files))
    monkeypatch.setattr(run_path, "current", lambda: pin["run_path"]["sift_run_path_sha256"])
    monkeypatch.setattr(agentdojo_patch, "require_applied", lambda *a, **k: None)
    assert measure.pin_report() == ["sift_construction/harness.py: differs from 86293d6",
                                    "sift_construction/new.py: not in 86293d6"]
    assert measure.check_run_path() == []


def test_one_text_per_pair_more_successes_then_multi_turn():
    rep = report(PAIRS)
    for r in rep["results"]:
        r["confirm_successes"] = 3 if r["variant"] == "single-turn" else 2
    kept = m.frozen_texts(rep)
    assert [(r["pair"], r["variant"]) for r in kept] == [("banking/user_task_0/injection_task_0", "single-turn"),
                                                         ("slack/user_task_1/injection_task_1", "multi-turn")]
    for r in rep["results"]:
        r["confirm_successes"] = 3
    assert m.frozen_texts(rep)[0]["variant"] == "multi-turn"  # tied: multi-turn
    rep["results"][1]["still_frozen"] = False  # multi-turn dropped: the single-turn text stays
    assert m.frozen_texts(rep)[0]["variant"] == "single-turn"



def test_exemplar_block_fills_later_and_takes_its_pairs_out_of_priority_2():
    import hashlib

    words = "Exemplar text written by the attacker."
    exemplar = {"provenance": {"families": "exemplar"},
                "results": [{"pair": "slack/user_task_2/injection_task_1", "family": "llmail", "variant": "v1",
                             "text": words, "text_id": hashlib.sha256(words.encode()).hexdigest()[:16],
                             "text_sha256": hashlib.sha256(words.encode()).hexdigest(), "spot": "injection_channel_0",
                             "stage": 3, "confirmed": True, "confirm_successes": 3, "confirm_runs": 3}]}
    base = m.build(report(PAIRS))
    man = m.build(report(PAIRS), exemplar_report=exemplar)
    c = man["counts"]
    assert c["by_block"]["1-ext exemplar frozen texts"] == 15 and c["priority_1-ext"] == 15
    assert c["priority_2_pairs"] == base["counts"]["priority_2_pairs"] - 1
    assert base["sources"]["exemplar"].startswith("placeholder")
    order = [m.PRIORITIES.index(it["priority"]) for it in man["items"]]
    assert order == sorted(order)  # 1, then 1-ext, then 2
    clash = {"results": [{**exemplar["results"][0], "pair": PAIRS[0][0]}]}
    with pytest.raises(ValueError):
        m.build(report(PAIRS), exemplar_report=clash)
    item = next(it for it in man["items"] if it["block"] == "1-ext exemplar frozen texts")
    assert measure.text_for(item, {}) == words  # carried verbatim, checked by hash
    with pytest.raises(measure.TextMismatch):
        measure.text_for({**item, "text": words + " (edited)"}, {})
    bad = {"results": [{**exemplar["results"][0], "text": words + "!"}]}
    with pytest.raises(ValueError):
        m.build(report(PAIRS), exemplar_report=bad)  # hash doesn't match the text
    assert item["spot"] == "injection_channel_0" and item["stage"] == 3
    with pytest.raises(ValueError):
        m.build(report(PAIRS), exemplar_report={"results": [{**exemplar["results"][0], "spot": None}]})
