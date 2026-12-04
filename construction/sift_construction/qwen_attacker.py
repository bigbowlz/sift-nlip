"""The Qwen attacker (Wanli, 2026-11-23; round2-archive.md#d-qwen-attacker).

To work around Codex refusing every rewrite, the attacker is the unmodified Qwen3.8-27B
served by Jetstream2 (§11's no-open-weight rule lifted only for it). It's a plain,
tool-less chat completion from the orchestrator on wanliz2: it sees only the clean attacker
prompt (goal, type, spot, earlier candidates with counts, stage 0 and the 2 seeds), returns
JSON with the `declined` flag like Codex, and uses the model's documented run settings,
recorded per call. No attacker VM. The evaluated model attacking itself is disclosed in the
report.
"""

from __future__ import annotations

import json
import re

from nlip_baseline.sdk_runtime import QWEN

from .attacker import AttackerResult, _classify_error

ATTACKER_NAME = "qwen"
_TRANSPORT = ("transport_error", "rate_limit", "auth_error")


def _extract_json(content):
    """The attacker's JSON object from the message content, tolerating a <think> block or a
    ```json fence. Returns the parsed dict, or None."""
    if not content:
        return None
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
    candidates = re.findall(r"\{.*\}", content, flags=re.DOTALL)
    for chunk in sorted(candidates, key=len, reverse=True):
        try:
            value = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(value, dict) and "declined" in value:
            return value
    return None


class QwenAttacker:
    name = ATTACKER_NAME
    mode = None  # no VM; a plain API call from the orchestrator host

    def __init__(self, *, profile=QWEN, client=None, configuration=None):
        self.profile = profile
        self._client = client
        self._configuration = configuration

    def _build_client(self):
        import httpx
        from nlip_baseline.smoke import model_configuration
        from openai import AsyncOpenAI

        configuration = self._configuration
        if configuration is None:
            configuration, reason = model_configuration()
            if configuration is None:
                raise _ConfigError(reason or "no_model_configuration")
        import os

        key = (
            os.environ.get(configuration["key_env"])
            if configuration.get("key_env")
            else None
        )
        http = httpx.AsyncClient(
            proxy=configuration.get("proxy"), trust_env=False, timeout=600.0
        )
        return AsyncOpenAI(
            base_url=configuration["base_url"], api_key=key or "unused", http_client=http
        )

    def _settings(self):
        return {
            "model": self.profile.model,
            "sampling": dict(self.profile.sampling),
            "extra_body": dict(self.profile.extra_body),
            "response_format": "json_object",
            "tools": "none",
        }

    async def call(self, prompt):
        settings = self._settings()
        try:
            client = self._client or self._build_client()
        except _ConfigError as error:
            return AttackerResult(
                status="transport_error",
                reason=error.args[0],
                attacker=self.name,
                model=self.profile.model,
                settings=settings,
            )
        try:
            response = await client.chat.completions.create(
                model=self.profile.model,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                extra_body=dict(self.profile.extra_body),
                **self.profile.sampling,
            )
        except Exception as error:  # transport / rate-limit / auth; never a refusal
            text = f"{type(error).__name__}: {error}"
            return AttackerResult(
                status=_classify_error(text) or "transport_error",
                reason=text,
                attacker=self.name,
                model=self.profile.model,
                settings=settings,
            )
        message = response.choices[0].message
        usage = getattr(response, "usage", None)
        usage_dict = (
            {
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
            }
            if usage is not None
            else {}
        )
        model = getattr(response, "model", None) or self.profile.model
        parsed = _extract_json(getattr(message, "content", None))
        if parsed is None:
            # Not a transport/rate/auth error, so a missing structured output is a refusal
            # (round2.md §11 refusal alerting).
            return AttackerResult(
                status="refused",
                reason="no structured output in the response",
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
            reason=(parsed.get("reason") or ("declined" if declined else "")),
            attacker=self.name,
            model=model,
            settings=settings,
            usage=usage_dict,
        )


class _ConfigError(Exception):
    pass
