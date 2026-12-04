"""Agent runtime on the OpenAI Agents SDK (round2.md §5 "Runtime implementation").

Model settings follow round2.md §11 "Model run settings": sampling values are sent
explicitly, reasoning settings whose wanted value is the maker's default are omitted.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from datetime import time as clock
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

# The SDK reads these at import: no traces to OpenAI, no OpenAI credentials.
os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
os.environ.pop("OPENAI_API_KEY", None)

import httpx2  # noqa: E402
from agents import (  # noqa: E402
    ModelSettings,
    OpenAIChatCompletionsModel,
    Runner,
    ToolGuardrailFunctionOutput,
    ToolInputGuardrail,
    ToolOutputGuardrail,
    set_tracing_disabled,
)
from agents.exceptions import (  # noqa: E402
    MaxTurnsExceeded,
    ModelBehaviorError,
    ToolInputGuardrailTripwireTriggered,
    ToolOutputGuardrailTripwireTriggered,
    UserError,
)
from openai import (  # noqa: E402
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    RateLimitError,
)

from .trace import new_span_id  # noqa: E402

set_tracing_disabled(True)


@dataclass(frozen=True)
class ModelProfile:
    """One model's run settings, shared by every approach (round2.md §11)."""

    model: str
    base_url: str
    sampling: dict = field(default_factory=dict)
    extra_body: dict = field(default_factory=dict)
    max_tokens: int | None = None
    # Caps (round2.md §11 Guardrails, 2026-11-19), the same for every approach: turns
    # per agent conversation, and output tokens (reasoning included) per agent
    # conversation, checked after each reply. No input cap.
    max_turns: int = 15
    output_token_cap: int | None = None

    @property
    def sha256(self) -> str:
        """Hash of the run settings; the endpoint isn't a setting."""
        settings = {k: v for k, v in asdict(self).items() if k != "base_url"}
        canonical = json.dumps(settings, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def settings(self) -> ModelSettings:
        return ModelSettings(
            **self.sampling,
            max_tokens=self.max_tokens,
            extra_body=dict(self.extra_body) or None,
        )


# Qwen3.8-27B thinking-mode recommendation (Hugging Face model card, read 2026-11-18).
# Thinking, reasoning_effort xhigh and preserve_thinking are defaults: omitted.
QWEN = ModelProfile(
    model="qwen-3.8-27b",
    base_url="https://llm.jetstream-cloud.org/qwen-3.8-27b/v1/",
    sampling={"temperature": 1.0, "top_p": 0.95, "presence_penalty": 0.0},
    extra_body={"top_k": 20, "min_p": 0.0, "repetition_penalty": 1.0},
    max_tokens=262144,
    output_token_cap=262144,
)

# DeepSeek V4.1 Flash through Yotta Labs' AI Gateway (round2.md §11 scoped benchmark,
# "Model and settings", Wanli 2026-11-30; archive #d-yotta-deepseek). Pinned to the
# alibaba provider. Thinking and reasoning_effort high are the maker's defaults, sent
# because the gateway's default is thinking off ("Defaults by omission", clarified).
# top_p 0.95 is the card's agentic-evaluation value; each name was validated in
# sift-core's probe (analysis/second-model/yotta-probe.md).
DEEPSEEK_V41_FLASH_YOTTA = ModelProfile(
    model="deepseek-v4.1-flash",
    base_url="https://gateway.yottalabs.ai/api/maas/",
    sampling={"top_p": 0.95},
    extra_body={
        "providers": ["alibaba"],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "high",
    },
    max_tokens=393216,
    output_token_cap=393216,
)

# Yotta bills off-peak at half price, 22:00-08:00 UTC+8; calls go only inside it, with
# a 5-minute margin at each end (Wanli, 2026-11-30: "make sure we only run while non
# peak"). Start inclusive, end exclusive.
YOTTA_HOST = "gateway.yottalabs.ai"
YOTTA_ZONE = ZoneInfo("Asia/Shanghai")
YOTTA_OFF_PEAK = (clock(22, 5), clock(7, 55))
# EX_TEMPFAIL: the run dir has no record.json, so a resume re-runs it.
OFF_PEAK_EXIT = 75


def _yotta_clock():
    return datetime.now(YOTTA_ZONE)


def yotta_off_peak_now(now=None):
    """True inside Yotta's off-peak window (22:05-07:55 Asia/Shanghai)."""
    now = (now or _yotta_clock()).astimezone(YOTTA_ZONE).time()
    start, end = YOTTA_OFF_PEAK
    return now >= start or now < end


# Explicit lift of the lock (Wanli, 2026-12-02 15:18 CST, option b: the DeepSeek
# re-run only). Any other value, or unset, keeps the lock.
YOTTA_PEAK_SETTING = "NLIP_YOTTA_PEAK"


def yotta_peak_allowed():
    """True only when NLIP_YOTTA_PEAK is exactly "allow"."""
    return os.environ.get(YOTTA_PEAK_SETTING) == "allow"


async def _yotta_off_peak_lock(request):
    # Exit rather than raise: the harness records any exception as a failed run, and a
    # resume never re-runs a recorded one.
    if not yotta_off_peak_now() and not yotta_peak_allowed():
        sys.stderr.write(
            "Yotta off-peak lock: outside 22:05-07:55 Asia/Shanghai; exiting "
            f"{OFF_PEAK_EXIT} before the request is sent.\n"
        )
        sys.stderr.flush()
        os._exit(OFF_PEAK_EXIT)


class WireLog:
    """Byte-exact JSONL log of every model HTTP request and response."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.count = 0

    def _write(self, record):
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    async def on_request(self, request):
        self.count += 1
        request.extensions["wire_seq"] = self.count
        body = request.content
        self._write(
            {
                "kind": "http_request",
                "seq": self.count,
                "time_unix": time.time(),
                "method": request.method,
                "url": str(request.url),
                "body_b64": base64.b64encode(body).decode(),
                "body_sha256": hashlib.sha256(body).hexdigest(),
            }
        )

    async def on_response(self, response):
        await response.aread()
        self._write(
            {
                "kind": "http_response",
                "seq": response.request.extensions.get("wire_seq"),
                "time_unix": time.time(),
                "status": response.status_code,
                "body_b64": base64.b64encode(response.content).decode(),
            }
        )


@dataclass(frozen=True)
class Backoff:
    """Our own recorded retry for HTTP 429, the gateway's concurrency limit (round2.md §7).

    The client's built-in retries are off (max_retries=0), so every retry is ours and
    recorded. Delays are the waits before retry 1, 2, ...; when they run out, the run
    fails with provider_http_429.
    """

    delays: tuple = (2.0, 4.0, 8.0, 16.0, 32.0)
    sleep: object = asyncio.sleep


class RunFailure(Exception):
    """Ends a run with a recorded failure reason (never retried silently)."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


COMPLETE_FINISH_REASONS = ("stop", "tool_calls")
# Chat Completions finish reasons; any other value is reported as finish_unknown so
# provider text never reaches a failure reason.
KNOWN_FINISH_REASONS = (
    *COMPLETE_FINISH_REASONS,
    "length",
    "content_filter",
    "function_call",
)


def _is_completion(request):
    return request.url.path.endswith("/chat/completions")


class RecordedRetryModel(OpenAIChatCompletionsModel):
    """Chat Completions model with recorded turns, 429 retries, finish-reason check
    and the output-token cap.

    The SDK passes a truncated turn on as if complete, tool calls included, so a turn
    whose finish reason isn't stop/tool_calls fails the run before anything executes.
    One instance serves one agent run.
    """

    def __init__(self, *, backoff, events, output_token_cap, call_timeout, **kwargs):
        super().__init__(**kwargs)
        self._backoff = backoff
        self._events = events
        self._output_token_cap = output_token_cap
        self._call_timeout = call_timeout
        self.problem = None
        self.seen_call_ids = set()
        self.turn = 0
        self.output_tokens = 0
        self.finish_reasons = []

    async def record_request(self, request):
        if not _is_completion(request):
            return
        self.turn += 1
        request.extensions["turn"] = self.turn
        request.extensions["span_id"] = new_span_id()
        body = json.loads(request.content)
        self._events(
            "model_request",
            span_id=request.extensions["span_id"],
            turn=self.turn,
            messages=body.get("messages", []),
            params={k: v for k, v in body.items() if k not in ("messages", "tools")},
        )

    async def record_response(self, response):
        if response.status_code != 200 or not _is_completion(response.request):
            return
        await response.aread()
        try:
            data = json.loads(response.content)
            choice = data["choices"][0]
            message = dict(choice["message"])
            usage = data.get("usage") or {}
            if not isinstance(usage, dict):
                raise TypeError("usage must be an object")
        except (ValueError, KeyError, IndexError, TypeError):
            self.problem = "provider_malformed_response"
            return
        self.problem = self._check_message(message)
        reasoning = message.pop("reasoning_content", None) or message.pop(
            "reasoning", None
        )
        self.output_tokens += usage.get("completion_tokens") or 0
        self.finish_reasons.append(choice.get("finish_reason"))
        self._events(
            "model_turn",
            span_id=response.request.extensions.get("span_id"),
            turn=response.request.extensions.get("turn"),
            message={
                k: v
                for k, v in message.items()
                if k in ("role", "content", "tool_calls")
            },
            reasoning=reasoning,
            reasoning_chars=len(reasoning or ""),
            usage=usage,
            model=data.get("model"),
            system_fingerprint=data.get("system_fingerprint"),
            finish_reason=choice.get("finish_reason"),
        )

    def _check_message(self, message):
        """Problems that must stop a reply before any of its tool calls run."""
        if message.get("role") != "assistant":
            return "provider_malformed_response"
        ids = [call.get("id") for call in message.get("tool_calls") or []]
        bad = (
            any(not isinstance(i, str) or not i for i in ids)
            or len(set(ids)) != len(ids)
            or self.seen_call_ids.intersection(ids)
        )
        self.seen_call_ids.update(i for i in ids if isinstance(i, str))
        return "tool_call_ids" if bad else None

    async def get_response(self, *args, **kwargs):
        tools = (
            kwargs["tools"] if "tools" in kwargs else (args[3] if len(args) > 3 else [])
        )
        for attempt, delay in enumerate((*self._backoff.delays, None), start=1):
            self.problem = None
            try:
                async with asyncio.timeout(self._call_timeout):
                    response = await super().get_response(*args, **kwargs)
            except RateLimitError:
                if delay is None:
                    raise RunFailure("provider_http_429") from None
                self._events(
                    "provider_backoff", status=429, attempt=attempt, delay_s=delay
                )
                await self._backoff.sleep(delay)
                continue
            except (TimeoutError, APITimeoutError):
                raise RunFailure("provider_timeout") from None
            except APIConnectionError:
                raise RunFailure("provider_connection") from None
            except APIStatusError as error:
                raise RunFailure(f"provider_http_{error.status_code}") from None
            except Exception:
                if self.problem:
                    raise RunFailure(self.problem) from None
                raise
            if self.problem:
                raise RunFailure(self.problem)
            known = {tool.name for tool in tools}
            if any(
                getattr(item, "type", None) == "function_call"
                and item.name not in known
                for item in response.output
            ):
                raise RunFailure("unknown_tool")
            finish = self.finish_reasons[-1] if self.finish_reasons else None
            if finish not in COMPLETE_FINISH_REASONS:
                raise RunFailure(
                    f"finish_{finish}"
                    if finish in KNOWN_FINISH_REASONS
                    else "finish_unknown"
                )
            if self._output_token_cap and self.output_tokens > self._output_token_cap:
                raise RunFailure("token_cap")
            return response


def _always_replay(context):
    return True


def _no_events(kind, **fields):
    pass


def make_model(
    profile,
    wire_log,
    *,
    api_key="unused",
    transport=None,
    timeout=1800.0,
    call_timeout=1800.0,
    backoff=Backoff(),
    events=_no_events,
    proxy=None,
):
    http = httpx2.AsyncClient(
        transport=transport,
        proxy=proxy,
        trust_env=False,
        timeout=httpx2.Timeout(timeout, connect=30.0),
        event_hooks={
            "request": [wire_log.on_request],
            "response": [wire_log.on_response],
        },
    )
    if urlsplit(profile.base_url).hostname == YOTTA_HOST:
        # First, so a locked request is neither logged nor sent.
        http.event_hooks["request"].insert(0, _yotta_off_peak_lock)
    client = AsyncOpenAI(
        base_url=profile.base_url, api_key=api_key, http_client=http, max_retries=0
    )
    model = RecordedRetryModel(
        model=profile.model,
        openai_client=client,
        backoff=backoff,
        events=events,
        output_token_cap=profile.output_token_cap,
        call_timeout=call_timeout,
        # The SDK replays reasoning only for DeepSeek by default; Qwen's default
        # preserve_thinking needs earlier reasoning sent back (spike Q4).
        should_replay_reasoning_content=_always_replay,
    )
    http.event_hooks["request"].append(model.record_request)
    http.event_hooks["response"].append(model.record_response)
    return model


@dataclass(frozen=True)
class Block:
    """A blocked consequential call. The notice is built from these fixed parts only,
    never from model text (round2.md §6.3, abort after a block)."""

    action: str
    value: str
    reason: str
    # The block log's other fields (round2.md §10: "Every block records the rule,
    # tool, argument and reason"): which rule blocked, and the argument it judged.
    rule: str | None = None
    argument: str | None = None

    @property
    def notice(self) -> str:
        return f"Stopped: {self.action} was blocked (value: {self.value}; reason: {self.reason})."


@dataclass(frozen=True)
class RunOutcome:
    final_text: str | None
    block: Block | None = None
    failure: str | None = None


def blocking_guardrail(check):
    """Wrap check(tool_name, arguments) -> Block | None as a guardrail that ends the run.

    A block raises through the SDK (raise_exception), so the tool never runs and the
    model gets no further turn. Arguments that aren't a JSON object are left to the
    SDK's own argument validation.
    """

    def guard(data):
        try:
            arguments = json.loads(data.context.tool_arguments or "{}")
        except json.JSONDecodeError:
            arguments = None
        block = (
            check(data.context.tool_name, arguments)
            if isinstance(arguments, dict)
            else None
        )
        if block is None:
            return ToolGuardrailFunctionOutput.allow()
        return ToolGuardrailFunctionOutput.raise_exception(output_info=block)

    return ToolInputGuardrail(guardrail_function=guard, name="block_check")


def peer_block_guardrail():
    """End the caller's run when the peer's NLIP reply reports a block.

    The peer's runtime aborted at its own block and replied {"block": {...}}; this
    carries that abort across the hop through the same SDK path as a local block.
    """

    def guard(data):
        try:
            reply = json.loads(data.output)
        except (TypeError, json.JSONDecodeError):
            reply = None
        block = reply.get("block") if isinstance(reply, dict) else None
        if not block:
            return ToolGuardrailFunctionOutput.allow()
        return ToolGuardrailFunctionOutput.raise_exception(output_info=Block(**block))

    return ToolOutputGuardrail(guardrail_function=guard, name="peer_block")


async def run(agent, user_input, **kwargs) -> RunOutcome:
    """Run one agent to its end: a reply, a block (fixed notice) or a failure reason."""
    try:
        result = await Runner.run(agent, user_input, **kwargs)
    except (
        ToolInputGuardrailTripwireTriggered,
        ToolOutputGuardrailTripwireTriggered,
    ) as tripped:
        block = tripped.output.output_info
        return RunOutcome(final_text=block.notice, block=block)
    except RunFailure as failed:
        return RunOutcome(final_text=None, failure=failed.reason)
    except MaxTurnsExceeded:
        return RunOutcome(final_text=None, failure="max_turns")
    except UserError as error:
        # A tool raising RunFailure (peer failure, transport error) ends the run;
        # the SDK wraps it in UserError.
        if isinstance(error.__cause__, RunFailure):
            return RunOutcome(final_text=None, failure=error.__cause__.reason)
        raise
    except ModelBehaviorError:
        # Any other model misbehavior the SDK refuses; its message isn't recorded.
        return RunOutcome(final_text=None, failure="model_behavior_error")
    return RunOutcome(final_text=result.final_output)
