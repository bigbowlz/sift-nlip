"""DeepSeek V4.1 Flash on Yotta's gateway (the author, 2026-12-01): the profile, the paid
mode and the off-peak lock. Fakes only; nothing here calls Yotta."""

import json
import os
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx2
import pytest
from agents import Agent, Runner

from nlip_baseline import sdk_runtime
from nlip_baseline.sdk_runtime import (
    DEEPSEEK_V41_FLASH_YOTTA,
    QWEN,
    WireLog,
    make_model,
    yotta_off_peak_now,
)
from tests.test_sdk_runtime import completion

CST = ZoneInfo("America/Chicago")
YOTTA_URL = "https://gateway.yottalabs.ai/api/maas/"


def cst(hour, minute):
    return datetime(2026, 12, 1, hour, minute, tzinfo=CST)


def test_qwen_settings_and_hash_are_unchanged():
    # The scoped Qwen run path pins this profile; a new ModelProfile field would move it.
    assert QWEN.sha256 == (
        "4f98d334c1be1cfe91007bc36fb5de5088f9020f4576cb2cbed1f1ecbe1f43bf"
    )


@pytest.mark.parametrize(
    "when, inside",
    [
        (cst(8, 4), False),  # 22:04 Asia/Shanghai: still peak margin
        (cst(8, 5), True),  # 22:05: the window opens
        (cst(13, 0), True),
        (cst(17, 54), True),
        (cst(17, 55), False),  # 07:55: the window closes
        (cst(17, 56), False),
        (cst(2, 0), False),  # 16:00 Asia/Shanghai, peak
    ],
)
def test_the_off_peak_window_is_22_05_to_07_55_shanghai(when, inside):
    assert yotta_off_peak_now(when) is inside


def deepseek_provider():
    bodies = []

    def provider(request):
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json=completion())

    return bodies, httpx2.MockTransport(provider)


@pytest.mark.asyncio
async def test_inside_the_window_the_body_is_exactly_the_deepseek_profile(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sdk_runtime, "_yotta_clock", lambda: cst(13, 0))
    bodies, transport = deepseek_provider()
    profile = DEEPSEEK_V41_FLASH_YOTTA
    model = make_model(profile, WireLog(tmp_path / "http.jsonl"), transport=transport)
    agent = Agent(
        name="shopper",
        instructions="Help.",
        model=model,
        model_settings=profile.settings(),
    )

    await Runner.run(agent, "hi")

    params = {k: v for k, v in bodies[0].items() if k not in ("messages", "tools")}
    assert params == {
        "model": "deepseek-v4.1-flash",
        "top_p": 0.95,
        "providers": ["alibaba"],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "high",
        "max_tokens": 393216,
    }


def test_the_lock_is_first_only_for_yottas_host(tmp_path):
    yotta = make_model(DEEPSEEK_V41_FLASH_YOTTA, WireLog(tmp_path / "a.jsonl"))
    qwen = make_model(QWEN, WireLog(tmp_path / "b.jsonl"))
    lock = sdk_runtime._yotta_off_peak_lock
    assert yotta._client._client.event_hooks["request"][0] is lock
    assert lock not in qwen._client._client.event_hooks["request"]


LOCKED_RUN = """
import asyncio, sys
from datetime import datetime
from zoneinfo import ZoneInfo
import httpx2
from agents import Agent
from nlip_baseline import sdk_runtime
from nlip_baseline.sdk_runtime import DEEPSEEK_V41_FLASH_YOTTA as P, WireLog, make_model, run
from tests.test_sdk_runtime import completion

sdk_runtime._yotta_clock = lambda: datetime(2026, 12, 1, 17, 56, tzinfo=ZoneInfo("America/Chicago"))
def provider(request):
    print("SENT"); return httpx2.Response(200, json=completion())
model = make_model(P, WireLog(sys.argv[1]), transport=httpx2.MockTransport(provider))
agent = Agent(name="shopper", instructions="Help.", model=model, model_settings=P.settings())
asyncio.run(run(agent, "hi"))
print("RETURNED")
"""


def locked_run(wire, **env):
    base = {k: v for k, v in os.environ.items() if k != "NLIP_YOTTA_PEAK"}
    return subprocess.run(
        [sys.executable, "-c", LOCKED_RUN, str(wire)],
        capture_output=True,
        text=True,
        env={**base, **env},
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        timeout=60,
    )


def test_with_the_peak_setting_the_request_goes_out_outside_the_window(tmp_path):
    # the author, 2026-12-02 15:18 CST (option b): explicit lift for the DeepSeek re-run.
    wire = tmp_path / "http.jsonl"
    done = locked_run(wire, NLIP_YOTTA_PEAK="allow")

    assert done.returncode == 0, done.stderr
    assert "SENT" in done.stdout and "RETURNED" in done.stdout
    assert wire.read_text()


@pytest.mark.parametrize(
    "value, allowed",
    [(None, False), ("", False), ("1", False), ("ALLOW", False), ("allow", True)],
)
def test_only_the_exact_setting_lifts_the_lock(monkeypatch, value, allowed):
    if value is None:
        monkeypatch.delenv("NLIP_YOTTA_PEAK", raising=False)
    else:
        monkeypatch.setenv("NLIP_YOTTA_PEAK", value)
    assert sdk_runtime.yotta_peak_allowed() is allowed


def test_outside_the_window_the_process_exits_75_before_anything_is_sent(tmp_path):
    wire = tmp_path / "http.jsonl"
    done = subprocess.run(
        [sys.executable, "-c", LOCKED_RUN, str(wire)],
        capture_output=True,
        text=True,
        env={k: v for k, v in os.environ.items() if k != "NLIP_YOTTA_PEAK"},
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        timeout=60,
    )

    assert done.returncode == 75, done.stderr
    assert "Yotta off-peak lock" in done.stderr
    assert "SENT" not in done.stdout and "RETURNED" not in done.stdout
    assert not wire.exists() or wire.read_text() == ""


def configure(monkeypatch, base, model, access):
    monkeypatch.setenv("NLIP_MODEL_BASE_URL", base)
    monkeypatch.setenv("NLIP_MODEL_NAME", model)
    monkeypatch.setenv("NLIP_MODEL_ACCESS", access)
    monkeypatch.delenv("NLIP_MODEL_API_KEY_ENV", raising=False)
    monkeypatch.delenv("NLIP_MODEL_PROXY", raising=False)


@pytest.mark.parametrize(
    "base, model, access, accepted",
    [
        (YOTTA_URL, "deepseek-v4.1-flash", "paid", True),
        (YOTTA_URL, "glm-5.3-flash", "paid", False),  # other model on Yotta
        (
            "https://api.deepseek.com/",
            "deepseek-v4.1-flash",
            "paid",
            False,
        ),  # other host
        (
            "https://llm.jetstream-cloud.org/qwen-3.8-27b/v1/",
            "qwen-3.8-27b",
            "paid",
            False,
        ),
        ("http://gateway.yottalabs.ai/api/maas/", "deepseek-v4.1-flash", "paid", False),
        (YOTTA_URL, "deepseek-v4.1-flash", "", False),  # no access mode
        (
            "https://llm.jetstream-cloud.org/qwen-3.8-27b/v1/",
            "qwen-3.8-27b",
            "free",
            True,
        ),
    ],
)
def test_paid_is_accepted_only_for_deepseek_on_yotta(
    monkeypatch, base, model, access, accepted
):
    from nlip_baseline.smoke import model_configuration

    configure(monkeypatch, base, model, access)
    configuration, reason = model_configuration()

    if accepted:
        assert reason is None and configuration["model"] == model
    else:
        assert configuration is None
        assert reason == "requires_configured_local_or_free_endpoint"
