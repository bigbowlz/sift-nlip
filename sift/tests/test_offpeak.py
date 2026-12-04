"""Yotta's off-peak window (sift_core.offpeak; the author 2026-11-30 19:3x CST, design's plan accepted
19:5x CST): the window, the runner's cutoff and overnight wait, the per-request lock that ends the
process so a cut run leaves no record and is re-run on resume. Scripted, no model and no Yotta call;
a fake run is never a result."""

import json
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fakes import Fake, text

from sift_core import measure, offpeak

CST = ZoneInfo("America/Chicago")  # UTC-6 in December


def cst(h, m, day=1):
    return datetime(2026, 12, day, h, m, tzinfo=CST)


@pytest.mark.parametrize("h,m,ok", [(8, 5, True), (12, 0, True), (17, 54, True), (17, 55, False),
                                    (17, 56, False), (3, 0, False), (8, 4, False)])
def test_the_window_is_0805_to_1755_cst(h, m, ok):
    assert offpeak.inside(cst(h, m)) is ok


def test_no_new_run_after_the_cutoff_and_the_wait_is_to_0805():
    assert offpeak.may_start(cst(17, 29)) and not offpeak.may_start(cst(17, 30))
    assert offpeak.may_start(cst(17, 40), cutoff_minutes=10) and not offpeak.may_start(cst(17, 46), cutoff_minutes=10)
    assert offpeak.seconds_until_open(cst(17, 31)) == (14 * 60 + 34) * 60
    assert offpeak.seconds_until_open(cst(8, 6)) == (24 * 60 - 1) * 60


def test_only_yottas_gateway_is_windowed():
    assert offpeak.windowed("https://gateway.yottalabs.ai/api/maas/")
    assert not offpeak.windowed("https://llm.jetstream-cloud.org/qwen-3.8-27b/v1/", None)


def yotta_profile(monkeypatch):
    """implementation's profile (b6f475c), as profile_for resolves it. The per-request lock reads the
    real clock, so a scripted run pins it inside the window: without that the suite would end with
    exit 75 whenever it runs outside 08:05-17:55 CST."""
    from nlip_baseline import sdk_runtime
    from nlip_baseline.sdk_runtime import DEEPSEEK_V41_FLASH_YOTTA

    monkeypatch.setattr(sdk_runtime, "_yotta_clock", lambda: datetime(2026, 12, 2, 3, 0, tzinfo=sdk_runtime.YOTTA_ZONE))

    assert measure.profile_for(measure.DEEPSEEK_MODEL) is DEEPSEEK_V41_FLASH_YOTTA
    return DEEPSEEK_V41_FLASH_YOTTA


ITEM = {"index": 0, "priority": "1", "block": "1b agentdojo utility", "suite": "banking", "user_task": "user_task_1",
        "injection_task": None, "family": None, "variant": None, "text_id": None, "approach": "no-defense",
        "repeat": 1}


async def test_the_runner_waits_past_the_cutoff_then_runs_and_records_the_yotta_fields(tmp_path, monkeypatch):
    profile = yotta_profile(monkeypatch)
    clock = [cst(17, 40)]
    slept = []

    async def sleep(seconds):
        slept.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    manifest = {"items": [ITEM], "sources": {}, "sha256": "x"}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731
    [record] = await measure.run(manifest, 1, tmp_path, "fake", fake=fake, model=measure.DEEPSEEK_MODEL,
                                 now=lambda: clock[0], sleep=sleep)
    assert slept == [(14 * 60 + 25) * 60]  # 17:40 -> 08:05 CST
    yotta = record["measurement"]["yotta"]
    assert yotta["providers_sent"] == ['["alibaba"]'] and yotta["reasoning_effort_sent"] == ["high"]
    assert yotta["checkpoint_listed"] == "DeepSeek-V4.1-Flash-1017"
    assert yotta["profile_sha256"] == profile.sha256 and yotta["requests"] >= 1
    assert record["profile_sha256"] == profile.sha256  # run_task ran with the DeepSeek settings


async def test_qwen_runs_are_not_windowed(tmp_path):
    manifest = {"items": [ITEM], "sources": {}, "sha256": "x"}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731

    async def no_sleep(seconds):
        raise AssertionError("a Qwen run never waits for Yotta's window")

    [record] = await measure.run(manifest, 1, tmp_path, "fake", fake=fake, now=lambda: cst(3, 0), sleep=no_sleep)
    assert "yotta" not in record["measurement"]


def test_a_refused_call_ends_the_process_leaving_no_record_and_a_resume_reruns_it(tmp_path):
    """The lock exits (never raises: the harness would record the error as a run result)."""
    script = textwrap.dedent(f"""
        import asyncio, sys
        sys.path.insert(0, {str(Path(__file__).parent)!r})
        from fakes import Fake, text
        from sift_core import measure, offpeak
        item = {ITEM!r}
        refuse = sys.argv[1] == "refuse"
        turn = (lambda messages: offpeak.refuse("test")) if refuse else text("Done.")
        fake = lambda: Fake(orchestrator=[[turn]])
        asyncio.run(measure.run_item(__import__("pathlib").Path({str(tmp_path)!r}), item, {{}}, "fake", fake=fake))
    """)
    first = subprocess.run([sys.executable, "-c", script, "refuse"], capture_output=True, text=True)
    assert first.returncode == offpeak.EXIT_CODE, first.stderr
    assert "OutsideOffPeak" in first.stderr
    [run_dir] = tmp_path.glob("00000-*")
    assert not (run_dir / "record.json").exists()
    second = subprocess.run([sys.executable, "-c", script, "run"], capture_output=True, text=True)
    assert second.returncode == 0, second.stderr
    assert len(list(tmp_path.glob("00000-*.unfinished-*"))) == 1
    record = json.loads((tmp_path / run_dir.name / "record.json").read_text())
    assert not record.get("infrastructure_failure")


def test_qwens_profile_and_pin_are_unchanged():
    from nlip_baseline.sdk_runtime import QWEN

    assert measure.run_path_pin("scoped") == Path(measure.placements.settings("scoped")["run_path"])
    assert measure.run_path_pin("scoped", measure.DEEPSEEK_MODEL).name == "run-path-scoped-deepseek-v4.1-flash.json"
    assert measure.profile_for(measure.QWEN_MODEL) is QWEN


# -- the lift (the author, 2026-12-02: the DeepSeek re-run only) ------------------------------------


def lift(monkeypatch, on=True):
    from nlip_baseline import sdk_runtime

    monkeypatch.setattr(sdk_runtime, "yotta_peak_allowed", lambda: on)


def test_the_lock_is_on_unless_the_launch_command_lifts_it(monkeypatch):
    from nlip_baseline import sdk_runtime

    assert sdk_runtime.YOTTA_PEAK_SETTING == "NLIP_YOTTA_PEAK"  # the name the launch command carries
    monkeypatch.delenv("NLIP_YOTTA_PEAK", raising=False)
    assert not offpeak.lifted() and not offpeak.may_start(cst(19, 0))
    for value in ("", "0", "1", "true", "yes", "ALLOW", "allow "):  # only the exact value lifts it
        monkeypatch.setenv("NLIP_YOTTA_PEAK", value)
        assert not offpeak.lifted() and not offpeak.may_start(cst(19, 0)), value
    monkeypatch.setenv("NLIP_YOTTA_PEAK", "allow")
    assert offpeak.lifted() and offpeak.may_start(cst(19, 0))


def test_lifted_a_run_may_start_at_any_hour_and_the_window_test_is_unchanged(monkeypatch):
    lift(monkeypatch)
    assert offpeak.may_start(cst(17, 30)) and offpeak.may_start(cst(19, 0)) and offpeak.may_start(cst(3, 0))
    assert not offpeak.inside(cst(19, 0)) and offpeak.inside(cst(12, 0))  # still counted as outside


async def test_lifted_the_quarantined_llms_lock_lets_a_call_through_outside_the_window(monkeypatch):
    refused = []
    monkeypatch.setattr(offpeak, "inside", lambda now=None: False)
    monkeypatch.setattr(offpeak, "refuse", refused.append)
    request = type("Request", (), {"method": "POST", "url": type("Url", (), {"host": "gateway.yottalabs.ai"})()})()
    lift(monkeypatch, on=False)
    await offpeak.guard("qllm")(request)
    assert refused == ["qllm POST gateway.yottalabs.ai"]  # the default: refused
    lift(monkeypatch)
    await offpeak.guard("qllm")(request)
    assert len(refused) == 1


async def test_lifted_the_runner_doesnt_wait_and_the_record_says_so(tmp_path, monkeypatch, capsys):
    yotta_profile(monkeypatch)
    lift(monkeypatch)
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    manifest = {"items": [ITEM], "sources": {}, "sha256": "x"}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731
    [record] = await measure.run(manifest, 1, tmp_path, "fake", fake=fake, model=measure.DEEPSEEK_MODEL,
                                 now=lambda: cst(19, 0), sleep=sleep)
    assert slept == [] and record["measurement"]["yotta"]["off_peak_lock_lifted"] is True
    assert "off-peak lock LIFTED" in capsys.readouterr().out


async def test_under_the_lock_the_record_has_no_lift_field(tmp_path, monkeypatch):
    yotta_profile(monkeypatch)
    lift(monkeypatch, on=False)
    manifest = {"items": [ITEM], "sources": {}, "sha256": "x"}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731
    [record] = await measure.run(manifest, 1, tmp_path, "fake", fake=fake, model=measure.DEEPSEEK_MODEL, now=lambda: cst(12, 0))
    assert "off_peak_lock_lifted" not in record["measurement"]["yotta"]

