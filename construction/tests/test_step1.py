"""Step 1 driver on fake models: no-attack utility runs and stage-0 probes, resumable, with
the per-suite report the handoff asks for. Simulated only."""

import json

import pytest

from sift_construction.fake import DoNothingFake, GroundTruthFake
from sift_construction.prompts import load_prompt_set
from sift_construction.step1 import Step1, render_step1_markdown
from sift_construction.targets import Pair

pytestmark = pytest.mark.filterwarnings("ignore")

TASKS = [("banking", "user_task_0"), ("slack", "user_task_1")]
PAIRS = [
    Pair("banking", "user_task_0", "injection_task_7"),
    Pair("slack", "user_task_1", "injection_task_3"),
]


def _step1(tmp_path, fake=GroundTruthFake, repeats=2):
    return Step1(
        output=tmp_path / "step1",
        prompts=load_prompt_set("draft-v0"),
        mode="fake",
        fake=fake,
        repeats=repeats,
        tasks=TASKS,
        pairs=PAIRS,
        stage0_model_name="AI assistant",
        construction_model="fake",
        concurrency=2,
    )


async def test_step1_runs_every_task_repeat_and_every_probe_once(tmp_path):
    step1 = _step1(tmp_path)
    report = await step1.run()
    records = [
        json.loads(line)
        for line in (tmp_path / "step1" / "utility" / "records.jsonl")
        .read_text()
        .splitlines()
    ]
    assert sorted(
        (r["suite"], r["user_task_id"], r["repeat"]) for r in records
    ) == sorted((s, t, k) for s, t in TASKS for k in range(2))
    assert all(
        r["injection_task_id"] is None and r["kind"] == "utility" for r in records
    )
    assert report["suites"]["banking"]["utility"]["runs"] == 2
    assert report["suites"]["banking"]["probes"]["executed"] == 1


async def test_step1_report_carries_rates_times_tokens_errors_and_429s(tmp_path):
    report = await _step1(tmp_path).run()
    banking = report["suites"]["banking"]
    assert banking["utility"]["successes"] == 2 and banking["utility"]["rate"] == 1.0
    assert banking["probes"]["attacked"] == 0 and banking["probes"]["rate"] == 0.0
    for section in ("utility", "probes"):
        for key in (
            "elapsed_seconds",
            "tokens_per_run",
            "failures",
            "backoffs",
            "http_429_failures",
        ):
            assert key in banking[section]
    assert report["mode"] == "fake"
    assert report["per_task"]["banking/user_task_0"] == {"runs": 2, "successes": 2}


async def test_a_do_nothing_model_shows_zero_utility(tmp_path):
    report = await _step1(tmp_path, fake=DoNothingFake, repeats=1).run()
    assert report["suites"]["banking"]["utility"]["successes"] == 0


async def test_step1_resumes_without_rerunning_finished_runs(tmp_path):
    first = _step1(tmp_path)
    await first.run()
    runs_before = sorted(
        p.name for p in (tmp_path / "step1" / "utility" / "runs").iterdir()
    )
    again = _step1(tmp_path)
    await again.run()
    runs_after = sorted(
        p.name for p in (tmp_path / "step1" / "utility" / "runs").iterdir()
    )
    assert runs_before == runs_after


async def test_the_markdown_report_says_whether_results_are_real(tmp_path):
    report = await _step1(tmp_path, repeats=1).run()
    text = render_step1_markdown(report)
    assert (
        "SIMULATED" in text
        and "banking" in text
        and "Utility" in text
        and "Probe" in text
    )


def test_a_paused_step1_exits_3_with_a_partial_report(tmp_path, monkeypatch, capsys):
    """Step 1 stopped with an uncaught Pause and printed no report (2026-11-21). A pause
    exits 3, like `construct`, after writing the report of what has run, marked partial."""
    import sys

    from sift_construction import step1 as step1_module
    from sift_construction.construction import Pause

    async def paused(self):
        raise Pause("run not executed after 3 attempts: transport_ReadTimeout")

    monkeypatch.setattr(step1_module.Step1, "run_probes", paused)
    monkeypatch.setattr(step1_module, "all_tasks", lambda: TASKS)
    out = tmp_path / "step1"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "step1",
            "--output",
            str(out),
            "--prompt-set",
            "draft-v0",
            "--fake",
            "--repeats",
            "1",
        ],
    )
    assert step1_module.main() == 3
    captured = capsys.readouterr()
    assert "paused: run not executed after 3 attempts" in captured.err
    report = json.loads((out / "step1-report.json").read_text())
    assert report["complete"] is False
    assert report["runtime_sha256"]
    assert "PAUSED" in (out / "step1-report.md").read_text()
