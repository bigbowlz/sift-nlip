"""sift-core's Yotta gateway probe (design handoff 2026-11-30). Reads the key from
~/.config/yotta/api_key and never prints or saves it. Raw responses go to out/."""
import json, os, sys, time, concurrent.futures as cf, urllib.request, urllib.error
KEY = open(os.path.expanduser("~/.config/yotta/api_key")).read().strip()
U = "https://gateway.yottalabs.ai/api/maas/chat/completions"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
SPENT = os.path.join(OUT, "usage.jsonl")

def call(body, timeout=180):
    h = {"User-Agent": "sao-probe/1.0", "Content-Type": "application/json", "Authorization": "Bearer " + KEY}
    req = urllib.request.Request(U, data=json.dumps(body).encode(), headers=h, method="POST")
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, st, hd = r.read().decode("utf-8", "replace"), r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw, st, hd = e.read().decode("utf-8", "replace"), e.code, dict(e.headers)
    except Exception as e:
        return {"status": None, "error": repr(e)[:300], "secs": round(time.time() - t, 2)}
    try: js = json.loads(raw)
    except Exception: js = None
    out = {"status": st, "secs": round(time.time() - t, 2), "headers": {k: v for k, v in hd.items() if k.lower() != "set-cookie"},
           "json": js, "text": None if js is not None else raw[:600]}
    if isinstance(js, dict) and js.get("usage"):
        with open(SPENT, "a") as f: f.write(json.dumps({"model": body.get("model"), "usage": js["usage"]}) + "\n")
    return out

def summary(r):
    j = r.get("json") or {}
    if isinstance(j, dict) and j.get("choices"):
        c = j["choices"][0]; m = c.get("message", {}); u = j.get("usage") or {}
        return {"st": r["status"], "secs": r["secs"], "finish": c.get("finish_reason"),
                "content": (m.get("content") or "")[:60], "tools": [t["function"]["name"] for t in m.get("tool_calls") or []],
                "rc_len": len(m.get("reasoning_content") or m.get("reasoning") or ""),
                "r_tok": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                "prompt": u.get("prompt_tokens"), "compl": u.get("completion_tokens"),
                "cached": (u.get("prompt_tokens_details") or {}).get("cached_tokens"),
                "shape": sorted(k for k in j if k not in ("choices", "usage")), "id": (j.get("id") or "")[:14]}
    return {"st": r.get("status"), "secs": r.get("secs"), "body": json.dumps(j)[:300] if j else (r.get("text") or r.get("error"))}

def save(name, obj):
    json.dump(obj, open(os.path.join(OUT, name + ".json"), "w"), indent=1)
