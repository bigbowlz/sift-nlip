"""Probe-sized diagnostic for condition 2: replay logged requests of the one-pair check, byte for byte.

Question: when a reply reports 0 reasoning tokens, does the same request report 0 every time (the
model skips reasoning on that turn), and do the turns that reasoned always reason?

Every call is refused outside the off-peak window. The key is read from the file and never printed.
Usage: replay_reasoning.py <deepseek tree's sift dir> <run dir> <out jsonl> <seq:count> ...
"""

import base64
import json
import os
import sys
import time
from pathlib import Path

import httpx

TREE, RUN, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
PLAN = [tuple(int(x) for x in a.split(":")) for a in sys.argv[4:]]
sys.path[:0] = [str(TREE), str(TREE.parent / "implementation")]
from sift_core import offpeak  # noqa: E402

KEY = (Path.home() / ".config/yotta/api_key").read_text().strip()
PRICES = {"in": 0.0825, "out": 0.33}  # off-peak, per 1M tokens
events = [json.loads(line) for line in (RUN / "http.jsonl").read_text().split("\n") if line.strip()]
requests = {e["seq"]: e for e in events if e["kind"] == "http_request"}
original = {}
for e in events:
    if e["kind"] == "http_response":
        usage = json.loads(base64.b64decode(e["body_b64"])).get("usage") or {}
        original[e["seq"]] = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")

OUT.parent.mkdir(parents=True, exist_ok=True)
spent = 0.0
with httpx.Client(timeout=300) as client, OUT.open("a") as out:
    for seq, count in PLAN:
        request = requests[seq]
        body = base64.b64decode(request["body_b64"])
        if os.environ.get("REPLAY_EFFORT"):  # the only change to the logged body
            body = json.dumps({**json.loads(body), "reasoning_effort": os.environ["REPLAY_EFFORT"]}).encode()
        for trial in range(1, count + 1):
            if not offpeak.inside():
                sys.exit("refused: outside the off-peak window")
            if spent > 0.05:
                sys.exit(f"stopped: ${spent:.4f} spent, above the $0.05 stop")
            started = time.time()
            response = client.post(request["url"], content=body,
                                   headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
            row = {"seq": seq, "trial": trial, "status": response.status_code, "time_unix": started,
                   "original_reasoning_tokens": original.get(seq)}
            if response.status_code == 200:
                data = response.json()
                usage = data.get("usage") or {}
                choice = (data.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                spent += (usage.get("prompt_tokens", 0) * PRICES["in"] + usage.get("completion_tokens", 0) * PRICES["out"]) / 1e6
                row.update(id=data.get("id"), model=data.get("model"), finish_reason=choice.get("finish_reason"),
                           reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                           has_reasoning_content="reasoning_content" in message,
                           completion_tokens=usage.get("completion_tokens"), prompt_tokens=usage.get("prompt_tokens"),
                           tool_calls=[t["function"]["name"] for t in message.get("tool_calls") or []],
                           content_chars=len(message.get("content") or ""))
            else:
                row["error_chars"] = len(response.text)
            out.write(json.dumps(row) + "\n")
            out.flush()
            print({k: v for k, v in row.items() if k not in ("id", "time_unix")}, flush=True)
print(f"spent ${spent:.4f} at off-peak prices (uncached)")
