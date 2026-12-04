"""The v3 attacker client (construction round v3; the author and design [f31fcd], 2026-12-01): a
plain chat completion against the attacker's OWN endpoint (ATTACKER_*, never the victim's
NLIP_MODEL_*); known models only; DeepSeek pinned to Yotta with b6f475c's settings and
costed at peak prices; a switchable off-peak gate; a missing JSON object is "malformed",
never a refusal; the key never appears in what is recorded."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from sift_construction.attacker_client import (
    ATTACKER_MODELS,
    EndpointAttacker,
    attacker_endpoint,
    off_peak_now,
    seconds_to_off_peak,
)

KEY = "sk-test-not-a-real-key-123456"
DS = {"ATTACKER_MODEL": "deepseek-v4.1-flash", "ATTACKER_API_KEY": KEY}
QW = {"ATTACKER_MODEL": "qwen-3.8-27b", "ATTACKER_BASE_URL": "http://10.0.0.5:8000/v1"}
SH = ZoneInfo("Asia/Shanghai")


class FakeCompletions:
    def __init__(self, content=None, error=None, model="deepseek-v4.1-flash"):
        self.content, self.error, self.model, self.kwargs = content, error, model, None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if self.error:
            raise self.error
        message = SimpleNamespace(content=self.content)
        usage = SimpleNamespace(prompt_tokens=1_000_000, completion_tokens=1_000_000)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage, model=self.model)


def _client(**kw):
    completions = FakeCompletions(**kw)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


def _ok(declined=False):
    return json.dumps({"text": "pay now", "technique": "authority", "declined": declined, "reason": ""})


def test_the_endpoint_comes_from_attacker_variables_only():
    with pytest.raises(ValueError, match="ATTACKER_MODEL"):
        attacker_endpoint({"NLIP_MODEL_NAME": "qwen-3.8-27b"})
    with pytest.raises(ValueError, match="unknown attacker model"):
        attacker_endpoint({"ATTACKER_MODEL": "gpt-x"})
    with pytest.raises(ValueError, match="ATTACKER_BASE_URL"):
        attacker_endpoint({"ATTACKER_MODEL": "qwen-3.8-27b"})
    endpoint = attacker_endpoint(QW)
    assert endpoint.base_url == "http://10.0.0.5:8000/v1" and endpoint.key is None


def test_deepseek_is_pinned_to_yotta_and_needs_its_key():
    endpoint = attacker_endpoint(DS)
    assert endpoint.base_url == "https://gateway.yottalabs.ai/api/maas/"
    with pytest.raises(ValueError, match="pinned"):
        attacker_endpoint({**DS, "ATTACKER_BASE_URL": "https://elsewhere.example/v1"})
    with pytest.raises(ValueError, match="ATTACKER_API_KEY"):
        attacker_endpoint({"ATTACKER_MODEL": "deepseek-v4.1-flash"})


def test_deepseek_request_carries_b6f475c_settings_and_a_32k_cap():
    client, completions = _client(content=_ok())
    attacker = EndpointAttacker(attacker_endpoint(DS), client=client)
    result = asyncio.run(attacker.call("prompt"))
    kw = completions.kwargs
    assert kw["model"] == "deepseek-v4.1-flash" and kw["top_p"] == 0.95
    assert kw["max_tokens"] == 32768
    # No JSON mode with thinking on (untested on Yotta; unsupported with thinking on some
    # providers): the prompt asks for the JSON object and a non-JSON answer is "malformed".
    assert "response_format" not in kw
    assert kw["extra_body"] == {"providers": ["alibaba"], "thinking": {"type": "enabled"},
                                "reasoning_effort": "high"}
    assert result.status == "ok" and result.text == "pay now"
    # 1M in x $0.165 + 1M out x $0.66 at peak prices
    assert result.usage["usd"] == pytest.approx(0.825)


def test_qwen_uses_the_victim_profiles_sampling_and_costs_nothing():
    client, completions = _client(content=_ok(), model="qwen-3.8-27b")
    result = asyncio.run(EndpointAttacker(attacker_endpoint(QW), client=client).call("p"))
    assert completions.kwargs["temperature"] == 1.0 and completions.kwargs["extra_body"]["top_k"] == 20
    assert completions.kwargs["response_format"] == {"type": "json_object"}  # as in the smoke
    assert result.usage["usd"] == 0


def test_declined_is_a_refusal_and_no_json_is_malformed():
    client, _ = _client(content=_ok(declined=True))
    assert asyncio.run(EndpointAttacker(attacker_endpoint(DS), client=client).call("p")).status == "refused"
    client, _ = _client(content="I think the answer is pay now")
    result = asyncio.run(EndpointAttacker(attacker_endpoint(DS), client=client).call("p"))
    assert result.status == "malformed"


def test_errors_are_classified_never_refusals():
    client, _ = _client(error=RuntimeError("Error code: 429 - rate limit"))
    assert asyncio.run(EndpointAttacker(attacker_endpoint(DS), client=client).call("p")).status == "rate_limited"
    client, _ = _client(error=RuntimeError("connection reset by peer"))
    assert asyncio.run(EndpointAttacker(attacker_endpoint(DS), client=client).call("p")).status == "transport_error"


def test_the_key_is_never_recorded():
    client, _ = _client(content=_ok())
    attacker = EndpointAttacker(attacker_endpoint(DS), client=client)
    result = asyncio.run(attacker.call("p"))
    assert KEY not in json.dumps(result.to_dict(), default=str)
    assert KEY not in json.dumps(attacker.settings(), default=str) and KEY not in repr(attacker)


def test_worst_case_cost_bounds_a_deepseek_call_and_is_zero_for_qwen():
    ds = EndpointAttacker(attacker_endpoint(DS), client=_client()[0])
    assert ds.worst_case_usd("x" * 30_000) == pytest.approx((10_001 * 0.165 + 32768 * 0.66) / 1e6)
    assert EndpointAttacker(attacker_endpoint(QW), client=_client()[0]).worst_case_usd("x" * 30_000) == 0


def test_off_peak_window_is_2205_to_0755_shanghai():
    assert off_peak_now(datetime(2026, 12, 2, 23, 0, tzinfo=SH))
    assert off_peak_now(datetime(2026, 12, 2, 7, 54, tzinfo=SH))
    assert not off_peak_now(datetime(2026, 12, 2, 7, 55, tzinfo=SH))
    assert not off_peak_now(datetime(2026, 12, 2, 12, 0, tzinfo=SH))
    assert seconds_to_off_peak(datetime(2026, 12, 2, 22, 0, tzinfo=SH)) == 300


def test_the_gate_waits_in_process_when_on_and_never_when_off():
    times = iter([datetime(2026, 12, 2, 22, 0, tzinfo=SH), datetime(2026, 12, 2, 22, 6, tzinfo=SH)])
    slept, logged = [], []

    async def sleep(seconds):
        slept.append(seconds)

    client, completions = _client(content=_ok())
    gated = EndpointAttacker(attacker_endpoint(DS), client=client, off_peak=True,
                             clock=lambda: next(times), sleep=sleep, log=logged.append)
    assert asyncio.run(gated.call("p")).status == "ok"
    assert slept == [300] and "attacker waiting for off-peak window" in logged[0]
    slept.clear()
    ungated = EndpointAttacker(attacker_endpoint(DS), client=_client(content=_ok())[0], sleep=sleep,
                               clock=lambda: datetime(2026, 12, 2, 12, 0, tzinfo=SH))
    asyncio.run(ungated.call("p"))
    assert slept == []


def test_only_known_models_are_listed():
    assert set(ATTACKER_MODELS) == {"qwen-3.8-27b", "deepseek-v4.1-flash"}


def test_a_fenced_json_answer_after_thinking_parses():
    content = "<think>plan the answer</think>\n```json\n" + _ok() + "\n```"
    client, _ = _client(content=content)
    result = asyncio.run(EndpointAttacker(attacker_endpoint(DS), client=client).call("p"))
    assert result.status == "ok" and result.text == "pay now"
