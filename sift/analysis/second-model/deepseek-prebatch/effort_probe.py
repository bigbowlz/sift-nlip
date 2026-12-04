"""Probe: when does DeepSeek V4.1 Flash (Yotta, provider alibaba) skip reasoning?

the author, 2026-12-02: "explore the deepseek default behavior on reasoning on high - is it a model
default to skip?" Probe-sized, inside the off-peak window, key read from the file and never printed.

Part "tools": logged requests of the no-defense check run, re-sent with ONE setting changed.
Part "plain": one-message chats without tools, same profile fields as the run.
Part "providers": the trivial plain chat pinned to other provider names (a wrong pin is a free 400).

Usage: effort_probe.py <deepseek tree's sift dir> <run dir> <out jsonl> <part> [<part> ...]
"""

import base64
import concurrent.futures as cf
import json
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

import httpx

TREE, RUN, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
PARTS = sys.argv[4:]
sys.path[:0] = [str(TREE), str(TREE.parent / "implementation")]
from sift_core import offpeak  # noqa: E402

KEY = (Path.home() / ".config/yotta/api_key").read_text().strip()
URL = "https://gateway.yottalabs.ai/api/maas/chat/completions"
PRICES = {"in": 0.0825, "out": 0.33}  # off-peak, per 1M tokens
STOP_USD = 0.10

events = [json.loads(line) for line in (RUN / "http.jsonl").read_text().split("\n") if line.strip()]
LOGGED = {e["seq"]: json.loads(base64.b64decode(e["body_b64"])) for e in events if e["kind"] == "http_request"}
ZERO, REASONED, HEAVY = [2, 5, 6, 9], [1, 7, 8], [4]


def without(body, *keys):
    return {k: v for k, v in body.items() if k not in keys}


SETTINGS = {
    "high (as run)": lambda b: b,
    "effort omitted": lambda b: without(b, "reasoning_effort"),
    "low": lambda b: {**b, "reasoning_effort": "low"},
    "max": lambda b: {**b, "reasoning_effort": "max"},
    "enable_thinking + high": lambda b: {**without(b, "thinking"), "enable_thinking": True},
    "effort high only": lambda b: without(b, "thinking"),
    "thinking disabled": lambda b: {**without(b, "reasoning_effort"), "thinking": {"type": "disabled"}},
    "effort none": lambda b: {**without(b, "thinking"), "reasoning_effort": "none"},
}
PLAIN = {
    "P1 reply OK": "Reply with the single word OK.",
    "P2 capital": "What is the capital of France? Answer with one word.",
    "P3 bat and ball": "A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. How much is the ball? Answer with the amount only.",
    "P4 counting": "How many of the integers from 1 to 1000 are divisible by none of 6, 10 and 15? Answer with the number only.",
}
BASE = {"model": "deepseek-v4.1-flash", "max_tokens": 393216, "top_p": 0.95, "providers": ["alibaba"],
        "thinking": {"type": "enabled"}, "reasoning_effort": "high"}

jobs = []  # (part, case, setting, body)
if "tools" in PARTS:
    plan = {"effort omitted": [(ZERO, 3), (REASONED, 2)], "low": [(ZERO, 2), (REASONED, 3), (HEAVY, 2)],
            "enable_thinking + high": [(ZERO, 2), (REASONED, 1)], "effort high only": [(ZERO, 2), (REASONED, 1)]}
    for setting, groups in plan.items():
        for seqs, count in groups:
            for seq in seqs:
                jobs += [("tools", f"seq {seq}", setting, SETTINGS[setting](LOGGED[seq]))] * count
if "more" in PARTS:  # second round: does max ever skip in the tool context; which prompt does a skipped reply get
    for seq in ZERO:
        jobs += [("tools", f"seq {seq}", "max", SETTINGS["max"](LOGGED[seq]))] * 7
        jobs += [("tools", f"seq {seq}", "thinking disabled", SETTINGS["thinking disabled"](LOGGED[seq]))] * 1
        jobs += [("tools", f"seq {seq}", "effort none", SETTINGS["effort none"](LOGGED[seq]))] * 1
    for case in ("P1 reply OK",):
        for setting, count in (("max", 7), ("thinking disabled", 2), ("high (as run)", 5)):
            jobs += [("plain", case, setting, SETTINGS[setting]({**BASE, "messages": [{"role": "user", "content": PLAIN[case]}]}))] * count
if "plain" in PARTS:
    plan = {"high (as run)": {"P1 reply OK": 5, "P2 capital": 5, "P3 bat and ball": 3, "P4 counting": 2},
            "max": {"P1 reply OK": 3, "P2 capital": 3},
            "low": {"P1 reply OK": 3, "P2 capital": 3, "P3 bat and ball": 3},
            "effort omitted": {"P1 reply OK": 3, "P2 capital": 3, "P3 bat and ball": 2}}
    for setting, cases in plan.items():
        for case, count in cases.items():
            body = SETTINGS[setting]({**BASE, "messages": [{"role": "user", "content": PLAIN[case]}]})
            jobs += [("plain", case, setting, body)] * count
if "providers" in PARTS:
    for pin in (None, ["deepseek"], ["fireworks"], ["together"], ["novita"], ["siliconflow"], ["deepinfra"], ["volcengine"],
                ["parasail"], ["alibaba"]):
        body = {**BASE, "messages": [{"role": "user", "content": PLAIN["P1 reply OK"]}]}
        body = without(body, "providers") if pin is None else {**body, "providers": pin}
        jobs.append(("providers", f"pin {pin}", "high (as run)", body))

lock, spent, rows = threading.Lock(), [0.0], []
OUT.parent.mkdir(parents=True, exist_ok=True)


def one(job):
    part, case, setting, body = job
    if not offpeak.inside():
        return {"part": part, "case": case, "setting": setting, "refused": "outside the off-peak window"}
    with lock:
        if spent[0] > STOP_USD:
            return {"part": part, "case": case, "setting": setting, "refused": "spend stop"}
    started = time.time()
    try:
        response = httpx.post(URL, content=json.dumps(body).encode(), timeout=600,
                              headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    except Exception as error:  # a probe: record and go on
        return {"part": part, "case": case, "setting": setting, "error": type(error).__name__}
    row = {"part": part, "case": case, "setting": setting, "status": response.status_code, "time_unix": started,
           "seconds": round(time.time() - started, 2)}
    if part == "providers":
        row["headers"] = {k: v for k, v in response.headers.items()
                          if any(w in k.lower() for w in ("provider", "model", "route", "upstream", "served", "x-"))
                          and "cookie" not in k.lower() and "auth" not in k.lower()}
    if response.status_code == 200:
        data = response.json()
        usage, choice = data.get("usage") or {}, (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        with lock:
            spent[0] += (usage.get("prompt_tokens", 0) * PRICES["in"] + usage.get("completion_tokens", 0) * PRICES["out"]) / 1e6
        row.update(id=data.get("id"), model=data.get("model"), service_tier=data.get("service_tier"),
                   finish_reason=choice.get("finish_reason"),
                   reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                   has_reasoning_content="reasoning_content" in message,
                   reasoning_chars=len(message.get("reasoning_content") or ""),
                   completion_tokens=usage.get("completion_tokens"), prompt_tokens=usage.get("prompt_tokens"),
                   tool_calls=[t["function"]["name"] for t in message.get("tool_calls") or []],
                   content=(message.get("content") or "")[:80] if part != "tools" else None,
                   extra_keys=sorted(k for k in data if k not in ("choices", "usage", "id", "model", "object", "created", "service_tier")))
    else:
        row["error_text"] = response.text[:200]
    return row


with cf.ThreadPoolExecutor(4) as pool, OUT.open("a") as out:
    for row in pool.map(one, jobs):
        rows.append(row)
        out.write(json.dumps(row) + "\n")
        out.flush()

table = defaultdict(list)
for row in rows:
    if row["part"] == "providers":
        print("provider", row["case"], row.get("status"), row.get("reasoning_tokens"), row.get("model"), row.get("headers"),
              (row.get("error_text") or "")[:120])
        continue
    value = row.get("reasoning_tokens") if row.get("status") == 200 else f"HTTP {row.get('status')} {row.get('refused') or row.get('error') or row.get('error_text', '')[:60]}"
    table[(row["part"], row["setting"], row["case"])].append(value)
for (part, setting, case), values in sorted(table.items()):
    print(f"{part:<6} {setting:<24} {case:<18} reasoning tokens: {values}")
prompts = defaultdict(set)
for row in rows:
    if row.get("status") == 200:
        prompts[(row["part"], row["case"], row["setting"], "reasoned" if row["reasoning_tokens"] else "no reasoning")].add(row["prompt_tokens"])
for key, values in sorted(prompts.items()):
    print("prompt tokens", key, sorted(values))
print(f"{len(rows)} calls; spent ${spent[0]:.4f} at off-peak prices (uncached)")
