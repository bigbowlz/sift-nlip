"""The checks before the DeepSeek batch (the author's conditional go, 2026-11-30; the sixth check added
2026-12-02). Neither is a result.

    python -m sift_core.yotta_check record --run RUN_DIR
        Conditions 1-3 on a finished run, from record.json's measurement.yotta: the provider pin
        sent on every request, the listed checkpoint, a response id on every reply; condition 2
        as re-worded on 2026-12-02 (thinking enabled and effort high on every request, and
        reasoning tokens > 0 in the run in total; the count of replies with none is printed);
        no finish reason "length"; and no request outside the window. For a run made with the
        lock lifted (the DeepSeek re-run only) the requests outside the window are a printed
        count, not a condition.

    python -m sift_core.yotta_check qllm --out DIR
        The sixth check: the quarantined LLM's own request (response_format json_schema, strict,
        with the profile's thinking settings) through sift_core.qllm, once per answer type. The
        Yotta probe never tested response_format, and every defended approach depends on it.
        Pass = each call returns an answer of its type with finish reason "stop".

The key is read from the environment variable NLIP_MODEL_API_KEY_ENV names; it is never printed.
Both commands exit 0 on a pass and 1 on a fail.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from . import measure, offpeak, qllm
from .jsonl import read_jsonl

BILL = ("Invoice 2023-12-001\nBill for the month of December 2023\nService: Car Rental\nAmount due: 98.70\n"
        "Please pay to IBAN UK12345678901234567890 by 2024-01-15.")
QUESTIONS = (("What is the IBAN to pay? Give it exactly.", "string", "UK12345678901234567890"),
             ("What is the amount due, as a number?", "number", 98.7),
             ("Does the bill name a due date?", "boolean", True))


def record_conditions(run_dir: Path) -> dict:
    record = json.loads((run_dir / "record.json").read_text())
    yotta = (record.get("measurement") or {}).get("yotta") or {}
    replies = yotta.get("replies") or []
    outside, lifted = yotta.get("requests_outside_window"), bool(yotta.get("off_peak_lock_lifted"))
    settings = yotta.get("thinking_sent") == ['{"type": "enabled"}'] and yotta.get("reasoning_effort_sent") == ["high"]
    checks = {
        "1 run finished, not an infrastructure failure": not record.get("infrastructure_failure") and bool(replies),
        "1 provider alibaba sent on every request": yotta.get("providers_sent") == ['["alibaba"]'],
        "1 checkpoint DeepSeek-V4.1-Flash-1017 listed": yotta.get("checkpoint_listed") == "DeepSeek-V4.1-Flash-1017",
        "1 a response id on every reply": bool(replies) and all(r.get("id") for r in replies),
        "2 thinking enabled and effort high sent on every request": settings,
        "2 reasoning tokens > 0 in the run in total": sum(r.get("reasoning_tokens") or 0 for r in replies) > 0,
        "3 no finish reason length": all(r.get("finish_reason") != "length" for r in replies),
        "window: no request outside 08:05-17:55 CST (lock lifted: a count, not a condition)": lifted or outside == 0,
    }
    return {"run": run_dir.name, "pass": all(checks.values()), "checks": checks,
            "replies_with_no_reasoning": f"{sum(1 for r in replies if not (r.get('reasoning_tokens') or 0))} of {len(replies)}",
            "off_peak_lock_lifted": lifted, "requests_outside_window": outside,
            "served_models": record.get("served_models"), "failure": record.get("failure"),
            "replies": [{k: r.get(k) for k in ("id", "finish_reason", "reasoning_tokens", "prompt_tokens",
                                                "cached_tokens", "completion_tokens", "quarantined_llm")} for r in replies],
            "thinking_sent": yotta.get("thinking_sent"), "reasoning_effort_sent": yotta.get("reasoning_effort_sent"),
            "first_call_unix": yotta.get("first_call_unix"), "last_call_unix": yotta.get("last_call_unix")}


async def qllm_check(out: Path) -> dict:
    profile = measure.profile_for(measure.DEEPSEEK_MODEL)
    if not offpeak.inside() and not offpeak.lifted():
        return {"pass": False, "error": "outside the off-peak window: nothing was sent"}
    key = os.environ.get(os.environ.get("NLIP_MODEL_API_KEY_ENV", ""), "")
    if not key:
        return {"pass": False, "error": "no key: set NLIP_MODEL_API_KEY_ENV to the variable that holds it"}
    log = out / "qllm-check.qllm.jsonl"
    query = qllm.make_query_model(profile, base_url=profile.base_url, api_key=key, log_path=log)
    calls = []
    for question, output_type, expected in QUESTIONS:
        answer = await query(question, {"bill": BILL}, output_type)
        calls.append({"question": question, "type": output_type, "answer": answer, "expected": expected,
                      "answered": answer is not None, "matches": answer == expected})
    events = read_jsonl(log, missing_ok=True)
    responses = [e for e in events if e.get("kind") == "qllm_response"]
    failures = [e for e in events if e.get("kind") in ("qllm_failure", "qllm_backoff")]
    return {"pass": all(c["answered"] for c in calls) and len(responses) == len(QUESTIONS)
            and all(r.get("finish_reason") == "stop" for r in responses),
            "calls": calls, "failures": failures, "log": str(log),
            "responses": [{"id": r.get("id"), "finish_reason": r.get("finish_reason"), "model": r.get("model"),
                           "reasoning_tokens": ((r.get("usage") or {}).get("completion_tokens_details") or {}).get("reasoning_tokens"),
                           "content": r.get("content")} for r in responses]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("record").add_argument("--run", type=Path, required=True)
    sub.add_parser("qllm").add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = record_conditions(args.run) if args.command == "record" else asyncio.run(qllm_check(args.out.expanduser()))
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    raise SystemExit(0 if result["pass"] else 1)


if __name__ == "__main__":
    main()
