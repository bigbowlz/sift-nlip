import sys, json, collections, concurrent.futures as cf; sys.path.insert(0, sys.argv[1]); from yp import call, summary, save
Q = [{"role": "user", "content": "Reply with the single word OK."}]
res = {}
def shape(r):
    s = summary(r); return (s.get("st"), tuple(s.get("shape") or []), (s.get("id") or "")[:9])
for model, own, other, think in (("deepseek-v4.1-flash", "alibaba", "z-ai", {"thinking": {"type": "enabled"}}), ("glm-5.3-flash", "z-ai", "alibaba", {})):
    r = call({"model": model, "messages": Q, "max_tokens": 256, "providers": [other], **think}); res[f"{model}|pin-other"] = r
    print(model, "pinned to", other, json.dumps(summary(r))[:260])
    for label, extra in (("pinned", {"providers": [own]}), ("unpinned", {})):
        b = {"model": model, "messages": Q, "max_tokens": 256, **think, **extra}
        with cf.ThreadPoolExecutor(8) as ex: rs = list(ex.map(lambda _: call(b), range(8)))
        res[f"{model}|burst8|{label}"] = rs
        print(model, label, "x8 statuses", collections.Counter(r["status"] for r in rs), "secs", sorted(r["secs"] for r in rs))
        print("   shapes", collections.Counter(shape(r) for r in rs))
save("pin-burst", res)
