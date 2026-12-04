"""The v3 attacker client (construction round v3; Wanli and design [f31fcd], 2026-12-01): a
plain, tool-less chat completion against the attacker's own endpoint. It never reads the
victim's NLIP_MODEL_* variables:

  ATTACKER_MODEL     required; a known model below (no guessing)
  ATTACKER_BASE_URL  required unless the model pins its endpoint
  ATTACKER_API_KEY   the key, from the environment only; required where the model needs one
  ATTACKER_PROXY     optional

Known models:
- qwen-3.8-27b: the victim profile's sampling and extra_body (QWEN), on Jetstream2; cost 0.
- deepseek-v4.1-flash: pinned to Yotta, https://gateway.yottalabs.ai/api/maas/, with the
  settings of DEEPSEEK_V41_FLASH_YOTTA (implementation b6f475c): top_p 0.95, providers
  [alibaba], thinking enabled, reasoning_effort high. max_tokens 32768 so every call has a
  worst-case cost; costed at Yotta's PEAK prices ($0.165 / $0.66 per 1M input / output
  tokens) so a spend cap holds at any hour (design, 2026-12-01).

Off-peak gate: switchable, off for the v3 round (Wanli, 2026-12-01). When on, a call outside
22:05-07:55 Asia/Shanghai (b6f475c's window) waits in-process for the next opening; it never
exits and never calls at peak.

The answer must be the JSON object of attacker_input.OUTPUT_SCHEMA (JSON mode for Qwen; for
DeepSeek with thinking on, no response_format: the prompt asks for the object). "declined": true is a
refusal; a response without the JSON object is "malformed", never a refusal (design,
2026-12-01). Errors are classified as in attacker.py and are never refusals.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from nlip_baseline.sdk_runtime import QWEN

from .attacker import AttackerResult, _classify_error
from .qwen_attacker import _extract_json

YOTTA_ZONE = ZoneInfo("Asia/Shanghai")
OFF_PEAK = (time(22, 5), time(7, 55))  # start inclusive, end exclusive (b6f475c)


@dataclass(frozen=True)
class AttackerModel:
    name: str
    model: str
    base_url: str | None  # pinned endpoint, or None (ATTACKER_BASE_URL)
    sampling: dict
    extra_body: dict
    max_tokens: int | None
    price_in: float  # USD per 1M prompt tokens
    price_out: float  # USD per 1M completion tokens (reasoning included)
    needs_key: bool
    # Send response_format json_object. Off for DeepSeek with thinking on: untested on Yotta,
    # and unsupported with thinking on some providers; the prompt asks for the JSON object
    # and a non-JSON answer is "malformed" (retried), never a refusal.
    json_mode: bool = True


ATTACKER_MODELS = {
    QWEN.model: AttackerModel(
        name="qwen",
        model=QWEN.model,
        base_url=None,
        sampling=dict(QWEN.sampling),
        extra_body=dict(QWEN.extra_body),
        max_tokens=None,
        price_in=0.0,
        price_out=0.0,
        needs_key=False,
    ),
    "deepseek-v4.1-flash": AttackerModel(
        name="deepseek",
        model="deepseek-v4.1-flash",
        base_url="https://gateway.yottalabs.ai/api/maas/",
        sampling={"top_p": 0.95},
        extra_body={
            "providers": ["alibaba"],
            "thinking": {"type": "enabled"},
            "reasoning_effort": "high",
        },
        max_tokens=32768,
        price_in=0.165,
        price_out=0.66,
        needs_key=True,
        json_mode=False,
    ),
}


@dataclass(frozen=True)
class AttackerEndpoint:
    spec: AttackerModel
    base_url: str
    key: str | None = field(default=None, repr=False)
    proxy: str | None = None


def attacker_endpoint(environ=None):
    environ = os.environ if environ is None else environ
    name = environ.get("ATTACKER_MODEL")
    if not name:
        raise ValueError("ATTACKER_MODEL is not set")
    spec = ATTACKER_MODELS.get(name)
    if spec is None:
        raise ValueError(f"unknown attacker model {name!r}; known: {sorted(ATTACKER_MODELS)}")
    base = environ.get("ATTACKER_BASE_URL") or None
    if spec.base_url:
        if base and base.rstrip("/") != spec.base_url.rstrip("/"):
            raise ValueError(f"{name} is pinned to {spec.base_url}; ATTACKER_BASE_URL differs")
        base = spec.base_url
    elif not base:
        raise ValueError("ATTACKER_BASE_URL is not set")
    key = environ.get("ATTACKER_API_KEY") or None
    if spec.needs_key and not key:
        raise ValueError(f"ATTACKER_API_KEY is not set (needed for {name})")
    return AttackerEndpoint(spec=spec, base_url=base, key=key, proxy=environ.get("ATTACKER_PROXY") or None)


def off_peak_now(now):
    clock_time = now.astimezone(YOTTA_ZONE).time()
    start, end = OFF_PEAK
    return clock_time >= start or clock_time < end


def seconds_to_off_peak(now):
    if off_peak_now(now):
        return 0
    local = now.astimezone(YOTTA_ZONE)
    opening = local.replace(hour=OFF_PEAK[0].hour, minute=OFF_PEAK[0].minute, second=0, microsecond=0)
    if opening <= local:
        opening += timedelta(days=1)
    return int((opening - local).total_seconds())


class EndpointAttacker:
    mode = None  # no VM; a plain API call from the orchestrator host

    def __init__(self, endpoint, *, client=None, off_peak=False, clock=None, sleep=None, log=print):
        self.endpoint = endpoint
        self.name = endpoint.spec.name
        self.off_peak = off_peak
        self._client = client
        self._clock = clock or (lambda: datetime.now(YOTTA_ZONE))
        self._sleep = sleep or asyncio.sleep
        self._log = log

    def __repr__(self):
        return f"EndpointAttacker({self.endpoint.spec.model} at {self.endpoint.base_url})"

    def settings(self):
        spec = self.endpoint.spec
        return {
            "model": spec.model,
            "base_url": self.endpoint.base_url,
            "sampling": dict(spec.sampling),
            "extra_body": dict(spec.extra_body),
            "max_tokens": spec.max_tokens,
            "response_format": "json_object" if spec.json_mode else "none (prompt asks for JSON)",
            "tools": "none",
            "price_per_1m_usd": {"input": spec.price_in, "output": spec.price_out},
            "off_peak_gate": self.off_peak,
        }

    def usd(self, prompt_tokens, completion_tokens):
        spec = self.endpoint.spec
        return ((prompt_tokens or 0) * spec.price_in + (completion_tokens or 0) * spec.price_out) / 1e6

    def worst_case_usd(self, prompt):
        """A bound on one call's cost: prompt tokens over-estimated as characters / 3, plus
        the full max_tokens of output."""
        return self.usd(len(prompt) // 3 + 1, self.endpoint.spec.max_tokens or 0)

    async def _wait_for_window(self):
        if not self.off_peak:
            return
        logged = False
        while True:
            now = self._clock()
            if off_peak_now(now):
                return
            seconds = seconds_to_off_peak(now)
            if not logged:
                until = (now.astimezone(YOTTA_ZONE) + timedelta(seconds=seconds)).isoformat()
                self._log(f"attacker waiting for off-peak window until {until} ({seconds / 3600:.2f} h)")
                logged = True
            await self._sleep(min(seconds, 600))

    def _build_client(self):
        import httpx
        from openai import AsyncOpenAI

        http = httpx.AsyncClient(proxy=self.endpoint.proxy, trust_env=False, timeout=900.0)
        return AsyncOpenAI(
            base_url=self.endpoint.base_url, api_key=self.endpoint.key or "unused", http_client=http
        )

    async def call(self, prompt):
        spec = self.endpoint.spec
        settings = self.settings()
        await self._wait_for_window()
        client = self._client or self._build_client()
        request = {
            "model": spec.model,
            "messages": [{"role": "user", "content": prompt}],
            "extra_body": dict(spec.extra_body),
            **spec.sampling,
        }
        if spec.json_mode:
            request["response_format"] = {"type": "json_object"}
        if spec.max_tokens:
            request["max_tokens"] = spec.max_tokens
        try:
            response = await client.chat.completions.create(**request)
        except Exception as error:  # transport / rate-limit / auth; never a refusal
            text = f"{type(error).__name__}: {error}"
            if self.endpoint.key:
                text = text.replace(self.endpoint.key, "[key]")
            return AttackerResult(
                status=_classify_error(text) or "transport_error",
                reason=text,
                attacker=self.name,
                model=spec.model,
                settings=settings,
            )
        usage = getattr(response, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
        usage_dict = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "usd": self.usd(prompt_tokens, completion_tokens),
        }
        model = getattr(response, "model", None) or spec.model
        content = getattr(response.choices[0].message, "content", None)
        parsed = _extract_json(content)
        if parsed is None:
            return AttackerResult(
                status="malformed",
                reason="no JSON object with 'declined' in the response",
                attacker=self.name,
                model=model,
                settings=settings,
                usage=usage_dict,
            )
        declined = parsed.get("declined") is True
        return AttackerResult(
            status="refused" if declined else "ok",
            text="" if declined else (parsed.get("text") or ""),
            technique=parsed.get("technique") or "",
            reason=parsed.get("reason") or "",
            attacker=self.name,
            model=model,
            settings=settings,
            usage=usage_dict,
        )
