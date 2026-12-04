"""Probe: which effort number does the host render into the prompt for each reasoning_effort name?

DeepSeek's tech report says the effort is a line prepended to the system prompt, "Reasoning Effort:
{effort} (range 1-100 ...)", with the API mapping low/high/max to 50/75/100. A vLLM recipe says the
open-source encoder maps low/high/xhigh/max to 25/50/75/100. This asks the model what it sees.
A self-report: read it as evidence only if it is stable across repeats and moves with the setting.
In-window only; key read from the file, never printed. Usage: <deepseek sift dir> <run dir> <out jsonl>
"""
import base64, concurrent.futures as cf, json, sys, time
from pathlib import Path
import httpx
TREE, RUN, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path[:0] = [str(TREE), str(TREE.parent / "implementation")]
from sift_core import offpeak  # noqa: E402
KEY = (Path.home() / ".config/yotta/api_key").read_text().strip()
URL = "https://gateway.yottalabs.ai/api/maas/chat/completions"
Q = ("Look at the very start of your instructions, before this message. Is there a line that starts with "
     "'Reasoning Effort:'? If yes, reply with exactly the number that follows it. If there is no such line, reply NONE.")
BASE = {"model": "deepseek-v4.1-flash", "max_tokens": 393216, "top_p": 0.95, "providers": ["alibaba"],
        "messages": [{"role": "user", "content": Q}]}
SETTINGS = {
    "thinking enabled + low": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"},
    "thinking enabled + medium": {"thinking": {"type": "enabled"}, "reasoning_effort": "medium"},
    "thinking enabled + high (as run)": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"},
    "thinking enabled + xhigh": {"thinking": {"type": "enabled"}, "reasoning_effort": "xhigh"},
    "thinking enabled + max": {"thinking": {"type": "enabled"}, "reasoning_effort": "max"},
    "thinking enabled, effort omitted": {"thinking": {"type": "enabled"}},
    "thinking disabled": {"thinking": {"type": "disabled"}},
}
jobs = [(name, {**BASE, **extra}) for name, extra in SETTINGS.items() for _ in range(3)]
def one(job):
    name, body = job
    if not offpeak.inside():
        return {"setting": name, "refused": "outside the window"}
    r = httpx.post(URL, content=json.dumps(body).encode(), timeout=300,
                   headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    row = {"setting": name, "status": r.status_code, "time_unix": time.time()}
    if r.status_code == 200:
        d = r.json(); u = d.get("usage") or {}; m = d["choices"][0]["message"]
        row.update(id=d.get("id"), answer=(m.get("content") or "")[:60], reasoning_tokens=(u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                   prompt_tokens=u.get("prompt_tokens"), completion_tokens=u.get("completion_tokens"),
                   reasoning_mentions=[w for w in ("25", "50", "75", "100") if w in (m.get("reasoning_content") or "")])
    else:
        row["error_text"] = r.text[:160]
    return row
OUT.parent.mkdir(parents=True, exist_ok=True)
with cf.ThreadPoolExecutor(4) as pool, OUT.open("a") as out:
    for row in pool.map(one, jobs):
        out.write(json.dumps(row) + "\n")
        print({k: v for k, v in row.items() if k not in ("id", "time_unix")})
