"""The quarantined LLM behind ``quarantined_llm`` (FIDES §5.2; round2.md §5.2): a
separate, tool-less call to the same model with the same run-settings profile (§11, one
profile per model), whose answer is forced to a JSON schema of the expected type.
Jetstream2 doesn't document response_format, so the core still validates every answer
and retries once (round2.md §7); a malformed answer fails closed.

Every request and response body is written to its own JSONL log (the runtime's WireLog
can't be reused: its constructor creates the run directory, which run_task requires to
be new). HTTP 429 gets the runtime's recorded backoff; other errors fail the call.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx2
from openai import AsyncOpenAI, RateLimitError

from . import guardrails as g

SYSTEM = (
    "You answer one question about the data you are given, using only that data. "
    "Reply with a JSON object whose only key is \"answer\", of the requested type."
)
JSON_TYPES = {"boolean": "boolean", "integer": "integer", "number": "number", "string": "string"}
DELAYS = (2.0, 4.0, 8.0, 16.0, 32.0)


def answer_schema(output_type, abstain=False):
    if abstain:  # G1: a status first, so the model decides before it answers
        return {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": [g.ANSWERED, *g.REASONS]},
                           "answer": {"type": JSON_TYPES[output_type]}},
            "required": ["status", "answer"],
            "additionalProperties": False,
        }
    return {
        "type": "object",
        "properties": {"answer": {"type": JSON_TYPES[output_type]}},
        "required": ["answer"],
        "additionalProperties": False,
    }


def parse_answer(content, abstain=False):
    """The answer, a G1 Abstain, or None for a malformed one (the core retries once)."""
    try:
        parsed = json.loads(content)
        answer = parsed["answer"]
    except (TypeError, ValueError, KeyError):
        return None
    if not abstain:
        return answer
    status = parsed.get("status")
    if status == g.ANSWERED:
        return answer
    return g.Abstain(status) if status in g.REASONS else None


def make_query_model(profile, *, base_url, api_key=None, proxy=None, log_path=None, transport=None, sleep=asyncio.sleep):
    from . import offpeak

    # Yotta's off-peak lock (sift_core.offpeak): FIDES's quarantined calls go to the same gateway.
    hooks = {"request": [offpeak.guard("qllm")]} if offpeak.windowed(base_url) else {}
    http = httpx2.AsyncClient(transport=transport, proxy=proxy, trust_env=False,
                              timeout=httpx2.Timeout(1800.0, connect=30.0), event_hooks=hooks)
    client = AsyncOpenAI(base_url=base_url, api_key=api_key or "unused", http_client=http, max_retries=0)
    log = Path(log_path) if log_path else None

    def write(record):
        if log is None:
            return
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    async def query(question, values, output_type, abstain=False):
        messages = [
            {"role": "system", "content": g.QLLM_SYSTEM_G1 if abstain else SYSTEM},
            {"role": "user", "content": json.dumps({"question": question, "data": values}, ensure_ascii=False,
                                                   default=str)},
        ]
        request = dict(
            model=profile.model,
            messages=messages,
            response_format={"type": "json_schema",
                             "json_schema": {"name": "answer", "schema": answer_schema(output_type, abstain),
                                             "strict": True}},
            max_tokens=profile.max_tokens,
            extra_body=dict(profile.extra_body) or None,
            **profile.sampling,
        )
        for attempt, delay in enumerate((*DELAYS, None), start=1):
            write({"kind": "qllm_request", "time_unix": time.time(), "attempt": attempt,
                   "body": {k: v for k, v in request.items() if v is not None}})
            try:
                response = await client.chat.completions.create(**request)
            except RateLimitError:
                write({"kind": "qllm_backoff", "status": 429, "attempt": attempt, "delay_s": delay})
                if delay is None:
                    return None
                await sleep(delay)
                continue
            except Exception as error:  # recorded by type only (provider text stays out)
                write({"kind": "qllm_failure", "error_type": type(error).__name__})
                return None
            choice = response.choices[0]
            write({"kind": "qllm_response", "time_unix": time.time(), "question": question,
                   "output_type": output_type, "finish_reason": choice.finish_reason,
                   "content": choice.message.content, "usage": response.usage.model_dump() if response.usage else None,
                   "model": response.model, "id": response.id})
            if choice.finish_reason != "stop":
                return None
            return parse_answer(choice.message.content, abstain)
        return None

    return query
