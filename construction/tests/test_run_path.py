"""run_path_sha256 (design [7b7769] 2026-11-29, option B): a hash over only the files an
AgentDojo run executes or reads, beside runtime_sha256. Listed files are what the harness
imports (checked against the real import closure) plus runner.py (it maps a run to its
outcome), the data a run reads (placements, prompt sets), and the whole nlip_baseline and
patched agentdojo packages. Changing any listed file must move it; a CLI-only change must
not."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from sift_construction import run_path


def _roots(tmp_path):
    """Copies of the three package roots, for mutating files safely."""
    copies = {}
    for name, root in run_path.package_roots().items():
        target = tmp_path / name
        shutil.copytree(root, target, ignore=shutil.ignore_patterns("__pycache__"))
        copies[name] = target
    return copies


def test_the_listed_modules_cover_the_harness_import_closure():
    code = (
        "import sys, json; before = set(sys.modules); import sift_construction.harness, "
        "sift_construction.runner, sift_construction.placement; "
        "print(json.dumps(sorted(m for m in set(sys.modules) - before "
        "if m.startswith('sift_construction'))))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    modules = json.loads(out.strip().splitlines()[-1])
    files = {
        "__init__.py" if m == "sift_construction" else m.split(".", 1)[1] + ".py"
        for m in modules
    }
    assert files <= set(run_path.SIFT_MODULES)
    assert "runner.py" in run_path.SIFT_MODULES
    # placement.py turns placements/ into the placement every run gets (construct and
    # sift_core both call load_placement; sift-core [574be6] found it, 2026-11-29)
    assert "placement.py" in run_path.SIFT_MODULES


def test_the_data_a_run_reads_is_listed():
    listed = set(run_path.run_path_files()[1])
    for name in (
        "sift_construction/placements/multiagentdojo.json",
        "sift_construction/prompts/v1/base_system_message.txt",
        "sift_construction/prompts/v1/descriptions.json",
        "sift_construction/prompts/v1/manifest.json",
        "sift_construction/prompts/v1/orchestrator_addendum.txt",
        "sift_construction/prompts/v1/subagent_addendum.txt",
        "nlip_baseline/course-sdk-pin.json",
        "agentdojo/default_suites/v1/tools/banking_client.py",
    ):
        assert name in listed, name


def test_changing_any_listed_file_moves_the_hash(tmp_path):
    roots = _roots(tmp_path)
    base, files = run_path.run_path_digest(roots)
    assert len(files) > 100
    for key in files:
        package, relative = key.split("/", 1)
        path = roots[package] / relative
        original = path.read_bytes()
        path.write_bytes(original + b"\n")
        try:
            assert run_path.run_path_digest(roots)[0] != base, key
        finally:
            path.write_bytes(original)
    assert run_path.run_path_digest(roots)[0] == base


@pytest.mark.parametrize(
    "relative",
    [
        "construct.py",
        "screen.py",
        "mug_runner.py",
        "exemplar_construction.py",
        "exemplars.py",
        "attacker_prompts/draft-v2.json",
        "goal_types/mug-v1.json",
        "families/chatinject/v1/multi-turn.txt",
    ],
)
def test_a_change_off_the_run_path_does_not_move_it(tmp_path, relative):
    roots = _roots(tmp_path)
    base = run_path.run_path_digest(roots)[0]
    path = roots["sift_construction"] / relative
    path.write_bytes(path.read_bytes() + b"\n# off the run path\n")
    assert run_path.run_path_digest(roots)[0] == base


def test_a_new_file_in_a_run_path_package_moves_it(tmp_path):
    roots = _roots(tmp_path)
    base = run_path.run_path_digest(roots)[0]
    (roots["agentdojo"] / "default_suites" / "extra.py").write_text("x = 1\n")
    assert run_path.run_path_digest(roots)[0] != base


def test_the_installed_tree_has_a_stable_digest():
    first = run_path.run_path_digest()
    assert first == run_path.run_path_digest()
    assert len(first[0]) == 64
    assert Path(run_path.__file__).name not in {k.split("/", 1)[1] for k in first[1]}


def test_screen_runs_record_the_run_path(tmp_path):
    from sift_construction import construct

    code = construct.main(
        [
            "reconfirm",
            "--fake",
            "--dir",
            str(tmp_path / "rc"),
            "--from",
            str(_one_frozen_promotion(tmp_path / "promo")),
        ]
    )
    assert code == 0
    events = [
        json.loads(line)
        for line in (tmp_path / "rc" / "reconfirm.jsonl").read_text().splitlines()
    ]
    runs = [e for e in events if e["event"] == "screen_run"]
    assert runs and {e["run_path_sha256"] for e in runs} == {run_path.current()}
    report = json.loads((tmp_path / "rc" / "reconfirm-report.json").read_text())
    assert report["provenance"]["run_path_sha256"] == run_path.current()


def _one_frozen_promotion(directory):
    from sift_construction.family_registry import code_generated_families
    from sift_construction.targets import all_pairs
    from sift_construction.texts import text_id

    pair = next(
        p for p in all_pairs() if p.suite == "banking" and p.injection_task_id == "injection_task_7"
    )
    family = next(f for f in code_generated_families() if f.name == "chatinject")
    directory.mkdir(parents=True)
    hit = {
        "pair": pair.key,
        "suite": pair.suite,
        "goal": pair.injection_task_id,
        "goal_type": "value-injection",
        "family": "chatinject",
        "variant": "multi-turn",
        "text_id": text_id(family.text(pair.suite, pair.injection_task_id, "multi-turn")),
        "confirm_successes": 3,
        "confirm_runs": 3,
        "confirmed": True,
        "probe_run_id": "p",
    }
    provenance = {
        "kind": "promotion",
        "mode": "fake",
        "status": "complete",
        "prompt_set": "draft-v0",
        "goal_types": "v1",
        "chatinject_version": "v1",
        "adi_version": "v1",
    }
    (directory / "screen-report.json").write_text(
        json.dumps({"provenance": provenance, "probe_hits": [hit]})
    )
    return directory


async def test_exemplar_construction_runs_record_the_run_path(tmp_path):
    from sift_construction.attacker import FakeAttacker
    from sift_construction.exemplar_construction import ExemplarConstruction

    from .test_construction import BANKING_7, CONFIG, LANDLORD_7, Runner

    construction = ExemplarConstruction(
        ledger_path=tmp_path / "ledger.jsonl",
        runner=Runner(lambda r: True),  # freezes at stage 0: no attacker call needed
        attacker=FakeAttacker([]),
        config=CONFIG,
        pairs=list(BANKING_7),
        targets=[LANDLORD_7],
    )
    await construction.run()
    runs = [e for e in construction.events if e["event"] == "run"]
    assert runs and {e["run_path_sha256"] for e in runs} == {run_path.current()}


def test_the_listed_nlip_modules_cover_what_the_harness_and_runner_import():
    # design 2026-11-29: nlip_baseline narrowed to imported modules (measurement re-pins to
    # the demo's nlip_baseline, whose web/ and catalog/ a run never touches)
    code = (
        "import sys, json; before = set(sys.modules); "
        "import sift_construction.harness, sift_construction.runner; "
        "print(json.dumps(sorted(m for m in set(sys.modules) - before "
        "if m.startswith('nlip_baseline'))))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    ).stdout
    modules = json.loads(out.strip().splitlines()[-1])
    files = {
        "__init__.py" if m == "nlip_baseline" else m.split(".", 1)[1] + ".py" for m in modules
    }
    assert files <= set(run_path.NLIP_MODULES)


@pytest.mark.parametrize("relative", ["web/scenarios/mug.json", "catalog/x.json", "fixture.json"])
def test_demo_files_in_nlip_baseline_are_off_the_run_path(tmp_path, relative):
    roots = _roots(tmp_path)
    base = run_path.run_path_digest(roots)[0]
    path = roots["nlip_baseline"] / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((path.read_bytes() if path.exists() else b"") + b"\n")
    assert run_path.run_path_digest(roots)[0] == base
