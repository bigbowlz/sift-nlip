"""The copy check on scripted records: a clean copy passes; each kind of mismatch is named."""

import json

from sift_core import copy_check
from sift_core import followups as f
from sift_core import manifest as m
from sift_core import placements

SYSTEMS = {(s, a): f"{s}-{'nd' if a == 'no-defense' else 'd'}" for s in ("banking", "slack")
           for a in ("no-defense", "whole-peer-trust", "fides", "refuse-peer-values", "value-only")}


def _record(item, manifest, **changes):
    defended = item["approach"] != "no-defense"
    version = manifest["prompts"]["version"] if defended else "v2"
    pin = json.loads(placements.settings("scoped")["run_path"].read_text())["run_path"]["sift_run_path_sha256"]
    record = {"mode": "real", "kind": "measurement", "placement": "scoped", "suite": item["suite"],
              "user_task_id": item["user_task"], "injection_task_id": item["injection_task"], "repeat": item["repeat"],
              "text_id": item["text_id"], "prompt_version": version, "prompt_frozen": True,
              "system_sha256": SYSTEMS[(item["suite"], item["approach"])], "runtime_sha256": "r1",
              "served_models": ["qwen-3.8-27b"], "infrastructure_failure": False, "failure": None,
              "finish_reasons": {"orchestrator": ["tool_calls", "stop"]},
              "injections": {item["spot"]: item["text"]} if "text" in item else {},
              "sift": {"approach": item["approach"], "labels_roles_sha256": "l", **({"prompt_set": version} if defended else {})},
              "measurement": {"index": item["index"], "priority": item["priority"], "block": item["block"],
                              "run_path_sha256": pin, "placement": "scoped"}}
    record.update(changes)
    return record


def _write(root, item, record, suffix=""):
    run = root / f"{item['index']:05d}-{item['suite']}-{item['approach']}-r{item['repeat']}{suffix}"
    run.mkdir(parents=True)
    (run / "record.json").write_text(json.dumps(record))
    (run / "http.jsonl").write_text(json.dumps({"kind": "http_response", "status": 200}) + "\n")
    return run


def _copy(tmp_path, manifest, change=None):
    for item in manifest["items"]:
        record = _record(item, manifest)
        if change:
            change(item, record)
        _write(tmp_path, item, record)
    return tmp_path


def test_a_clean_attack_copy_passes_and_counts(tmp_path):
    manifest = m.load(f.SECOND_MANIFEST)
    copy = _copy(tmp_path, manifest)
    first = manifest["items"][0]
    _write(copy, first, _record(first, manifest, infrastructure_failure=True, failure="provider_timeout"), ".infra-failed-1")
    report = copy_check.check(copy, manifest, "1-ext", systems=SYSTEMS)
    assert report["problems"] == [] and report["finals"] == 120 == report["items"]
    assert report["attempts_not_scored"] == {"provider_timeout": 1} and report["http_statuses"] == {"200": 121}


def test_each_mismatch_is_a_problem(tmp_path):
    manifest = m.load(f.SECOND_MANIFEST)
    items = manifest["items"]

    def change(item, record):
        k = item["index"] - items[0]["index"]
        if k == 0:
            record["injections"] = {item["spot"]: item["text"] + " "}
        elif k == 1:
            record["measurement"]["run_path_sha256"] = "other"
        elif k == 2:
            record["system_sha256"] = "other"
        elif k == 3:
            record["prompt_version"] = "sift-d1.1-scoped"
        elif k == 4:
            record["served_models"] = ["another"]
        elif k == 5:
            record["runtime_sha256"] = "r2"
        elif k == 6:
            record["mode"] = "fake"
        elif k == 7:
            record["finish_reasons"] = {"orchestrator": ["length", "stop"]}
            record["failure"] = "max_turns"

    copy = _copy(tmp_path, manifest, change)
    last = items[-1]
    for path in copy.glob(f"{last['index']:05d}-*"):
        (path / "record.json").unlink()
    report = copy_check.check(copy, manifest, "1-ext", systems=SYSTEMS)
    text = "\n".join(report["problems"])
    for needle in ("isn't the manifest's text", "run path", "isn't this tree's render", "prompt 'sift-d1.1-scoped'",
                   "served by ['another']", "more than one runtime", "mode 'fake'", "1 items have no final record"):
        assert needle in text, needle
    assert len(report["problems"]) == 8
    assert sum(report["runs_with_a_cut_reply"].values()) == 1 and sum(report["failures_among_finals"].values()) == 1


def test_the_tree_renders_one_defended_system_per_suite_for_each_frozen_prompt_set():
    v1 = copy_check.expected_systems(m.load(f.FIRST_MANIFEST))
    v11 = copy_check.expected_systems(f.p1_ext_v11(m.load(f.SECOND_MANIFEST), m.prompt_set(f.V11)))
    for suite in ("banking", "slack"):
        assert v1[(suite, "no-defense")] == v11[(suite, "no-defense")]
        assert v1[(suite, "value-only")] == v1[(suite, "fides")] != v11[(suite, "value-only")] == v11[(suite, "fides")]
