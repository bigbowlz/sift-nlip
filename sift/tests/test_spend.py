"""The spend meter and the cap (sift_core.spend; the author's conditional go: stop at $40). Scripted
logs and fake runs, no Yotta call."""

import base64
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fakes import Fake, text

from sift_core import measure, spend

MODEL = measure.DEEPSEEK_MODEL
NOON = datetime(2026, 12, 2, 12, 0, tzinfo=ZoneInfo("America/Chicago"))  # inside the window
ITEMS = [{"index": i, "priority": "1", "block": "1b agentdojo utility", "suite": "banking", "user_task": "user_task_1",
          "injection_task": None, "family": None, "variant": None, "text_id": None, "approach": "no-defense",
          "repeat": i + 1} for i in range(3)]


def _reply(prompt, completion, status=200):
    body = base64.b64encode(json.dumps({"usage": {"prompt_tokens": prompt, "completion_tokens": completion}}).encode()).decode()
    return json.dumps({"kind": "http_response", "status": status, "body_b64": body if status == 200 else ""})


def _logs(root, name, http, qllm=()):
    (root / name).mkdir(parents=True)
    (root / name / "http.jsonl").write_text("\n".join(http) + "\n")
    if qllm:
        (root / f"{name}.qllm.jsonl").write_text("\n".join(json.dumps(q) for q in qllm) + "\n")


def test_tokens_come_from_every_reply_including_the_quarantined_llm_and_retried_attempts(tmp_path):
    _logs(tmp_path, "00000-a", [_reply(1_000_000, 100_000), _reply(0, 0, status=429)],
          qllm=[{"kind": "qllm_request"}, {"kind": "qllm_response", "usage": {"prompt_tokens": 500_000, "completion_tokens": 0}},
                {"kind": "qllm_backoff", "status": 429}])
    _logs(tmp_path, "00001-b.infra-failed-1", [_reply(500_000, 900_000)])
    meter = spend.Spend([tmp_path], MODEL)
    tokens = meter.tokens()
    assert (tokens["prompt"], tokens["completion"], tokens["replies"]) == (2_000_000, 1_000_000, 3)
    assert tokens["statuses"] == {"200": 3, "429": 2}
    assert meter.usd("off_peak") == pytest.approx(2 * 0.0825 + 0.33) and meter.usd("peak") == pytest.approx(2 * 0.165 + 0.66)
    # a log that grows is read again; an unchanged one isn't
    with (tmp_path / "00000-a" / "http.jsonl").open("a") as log:
        log.write(_reply(1_000_000, 0) + "\n")
    assert meter.tokens()["prompt"] == 3_000_000


async def test_the_cap_starts_no_new_item_and_is_reported(tmp_path, monkeypatch):
    from nlip_baseline import sdk_runtime

    # the per-request lock reads the real clock; pin it inside the window (see test_offpeak.yotta_profile)
    monkeypatch.setattr(sdk_runtime, "_yotta_clock", lambda: datetime(2026, 12, 2, 3, 0, tzinfo=sdk_runtime.YOTTA_ZONE))
    other = tmp_path / "earlier-step"
    _logs(other, "00009-x", [_reply(10_000_000, 10_000_000)])  # $8.25 at peak prices, spent in another step
    manifest = {"items": ITEMS, "sources": {}, "sha256": "x"}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731
    out = tmp_path / "out"
    with pytest.raises(measure.SpendCapReached, match="3 items not started"):
        await measure.run(manifest, 1, out, "fake", fake=fake, model=MODEL, now=lambda: NOON, max_usd=8.0, spend_dirs=[other])
    assert not list(out.glob("*/record.json"))
    records = await measure.run(manifest, 1, out, "fake", fake=fake, model=MODEL, now=lambda: NOON, max_usd=9.0,
                                spend_dirs=[other])
    assert len(records) == 3 and all(r for r in records)  # under the cap everything runs


def test_the_first_hour_report_totals_and_projects(tmp_path):
    for i, seconds in enumerate((60.0, 120.0, 600.0)):
        name = f"0000{i}-run"
        _logs(tmp_path, name, [_reply(100_000, 10_000)])
        (tmp_path / name / "record.json").write_text(json.dumps(
            {"elapsed_seconds": seconds, "failure": None,
             "measurement": {"yotta": {"requests_outside_window": 0, "first_call_unix": 1000.0 + i, "last_call_unix": 4600.0}}}))
    report = spend.report([tmp_path], MODEL, total_runs=30)
    assert report["runs_finished"] == 3 and report["wall_seconds"]["median"] == 120.0 and report["wall_seconds"]["p99"] == 600.0
    assert report["usd"]["peak"] == pytest.approx(2 * report["usd"]["off_peak"], abs=1e-3)
    assert report["projection"]["usd_off_peak"] == pytest.approx(10 * report["usd"]["off_peak"], abs=0.01)
    assert report["projection"]["runs_per_hour"] == 3.0 and report["requests_outside_window"] == 0


def test_the_record_check_names_each_failed_condition(tmp_path):
    from sift_core import yotta_check

    def check(yotta):
        (tmp_path / "record.json").write_text(json.dumps({"infrastructure_failure": False, "measurement": {"yotta": yotta}}))
        result = yotta_check.record_conditions(tmp_path)
        return result, [name for name, ok in result["checks"].items() if not ok]

    good = {"id": "chatcmpl-1", "finish_reason": "stop", "reasoning_tokens": 40}
    yotta = {"providers_sent": ['["alibaba"]'], "checkpoint_listed": "DeepSeek-V4.1-Flash-1017", "requests_outside_window": 0,
             "thinking_sent": ['{"type": "enabled"}'], "reasoning_effort_sent": ["high"], "replies": [good, dict(good, id="chatcmpl-2")]}
    assert check(yotta)[0]["pass"]
    # condition 2 as re-worded on 2026-12-02: one reply with no reasoning passes and is counted
    yotta["replies"][1].update(reasoning_tokens=0)
    result, failed = check(yotta)
    assert result["pass"] and result["replies_with_no_reasoning"] == "1 of 2"
    # a run with no reasoning at all, another effort, and a cut-off reply each fail by name
    yotta["replies"][0].update(reasoning_tokens=0)
    yotta["replies"][1].update(finish_reason="length")
    yotta["reasoning_effort_sent"] = ["max"]
    result, failed = check(yotta)
    assert not result["pass"] and failed == ["2 thinking enabled and effort high sent on every request",
                                             "2 reasoning tokens > 0 in the run in total", "3 no finish reason length"]


def test_requests_outside_the_window_fail_the_record_check_unless_the_lock_was_lifted(tmp_path):
    from sift_core import yotta_check

    good = {"id": "chatcmpl-1", "finish_reason": "stop", "reasoning_tokens": 40}
    yotta = {"providers_sent": ['["alibaba"]'], "checkpoint_listed": "DeepSeek-V4.1-Flash-1017", "requests_outside_window": 3,
             "thinking_sent": ['{"type": "enabled"}'], "reasoning_effort_sent": ["high"], "replies": [good]}
    (tmp_path / "record.json").write_text(json.dumps({"measurement": {"yotta": yotta}}))
    assert not yotta_check.record_conditions(tmp_path)["pass"]  # under the lock it is a condition
    yotta["off_peak_lock_lifted"] = True
    (tmp_path / "record.json").write_text(json.dumps({"measurement": {"yotta": yotta}}))
    result = yotta_check.record_conditions(tmp_path)
    assert result["pass"] and result["requests_outside_window"] == 3 and result["off_peak_lock_lifted"] is True


async def test_the_quarantined_llm_check_sends_nothing_outside_the_window_or_without_a_key(tmp_path, monkeypatch):
    from sift_core import offpeak, yotta_check

    monkeypatch.setattr(offpeak, "inside", lambda now=None: False)
    monkeypatch.setattr(offpeak, "lifted", lambda: False)
    assert (await yotta_check.qllm_check(tmp_path))["error"].startswith("outside the off-peak window")
    monkeypatch.setattr(offpeak, "lifted", lambda: True)  # lifted: the window no longer stops it; the missing key does
    monkeypatch.delenv("NLIP_MODEL_API_KEY_ENV", raising=False)
    assert (await yotta_check.qllm_check(tmp_path))["error"].startswith("no key")
    monkeypatch.setattr(offpeak, "lifted", lambda: False)
    monkeypatch.setattr(offpeak, "inside", lambda now=None: True)
    monkeypatch.delenv("NLIP_MODEL_API_KEY_ENV", raising=False)
    assert (await yotta_check.qllm_check(tmp_path))["error"].startswith("no key")
    assert not list(tmp_path.iterdir())


def _request(seq, when):
    return json.dumps({"kind": "http_request", "seq": seq, "time_unix": when.timestamp()})


def _reply_to(seq, prompt, completion):
    return json.dumps({**json.loads(_reply(prompt, completion)), "seq": seq})


def test_each_reply_is_priced_by_the_time_its_request_was_sent(tmp_path):
    # Yotta bills off-peak 22:00 to 08:00 UTC+8, which is 08:00 to 18:00 CST in December.
    central = ZoneInfo("America/Chicago")
    before, after = datetime(2026, 12, 2, 17, 59, tzinfo=central), datetime(2026, 12, 2, 18, 1, tzinfo=central)
    assert spend.price_set_at(before.timestamp()) == "off_peak" and spend.price_set_at(after.timestamp()) == "peak"
    assert spend.price_set_at(datetime(2026, 12, 3, 7, 59, tzinfo=central).timestamp()) == "peak"
    assert spend.price_set_at(None) == "peak"  # a send time the log doesn't hold never lowers the bill
    _logs(tmp_path, "00000-a", [_request(1, before), _reply_to(1, 1_000_000, 0),  # sent before 18:00, answered after: off-peak
                                _request(2, after), _reply_to(2, 1_000_000, 1_000_000)],
          qllm=[{"kind": "qllm_request", "time_unix": after.timestamp()},
                {"kind": "qllm_response", "time_unix": after.timestamp() + 2, "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 0}}])
    meter = spend.Spend([tmp_path], MODEL)
    tokens = meter.tokens()
    assert tokens["by_send_time"]["off_peak"] == {"prompt": 1_000_000, "completion": 0, "replies": 1}
    assert tokens["by_send_time"]["peak"] == {"prompt": 2_000_000, "completion": 1_000_000, "replies": 2}
    assert meter.usd_by_send_time() == pytest.approx(0.0825 + 2 * 0.165 + 0.66)
    assert meter.usd("off_peak") < meter.usd_by_send_time() < meter.usd("peak")  # the cap still uses the peak figure
    report = spend.report([tmp_path], MODEL)
    assert report["usd"]["by_send_time"] == pytest.approx(1.0725) and report["replies_by_send_time"] == {"off_peak": 1, "peak": 2}

