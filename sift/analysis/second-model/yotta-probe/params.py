import sys, json; sys.path.insert(0, sys.argv[1]); from yp import call, summary, save
Q = [{"role": "user", "content": "Reply with the single word OK."}]
bad = {"temperature": -5, "top_p": 7, "top_k": -5, "min_p": 5, "presence_penalty": 99, "frequency_penalty": 99,
       "repetition_penalty": -1, "max_tokens": -1, "seed": "x", "thinking": {"type": "bogus"}, "enable_thinking": "x",
       "reasoning_effort": "bogus", "parallel_tool_calls": "x", "stop": 5, "n": -1}
res = {}
for model, prov, maxout, think in (("deepseek-v4.1-flash", "alibaba", 393216, {"thinking": {"type": "enabled"}}),
                                   ("glm-5.3-flash", "z-ai", 131072, {})):
    for p, v in bad.items():
        r = call({"model": model, "messages": Q, "max_tokens": 64, "providers": [prov], p: v} if p != "max_tokens" else
                 {"model": model, "messages": Q, "providers": [prov], "max_tokens": v})
        s = summary(r); res[f"{model}|bad|{p}"] = r
        verdict = "REJECTED-by-name" if r["status"] == 400 and p.split("_")[0] in json.dumps(r.get("json")) else ("200-not-validated" if r["status"] == 200 else f"{r['status']}-other")
        print(model, p, verdict, (s.get("body") or "")[:170])
    for mt in (maxout, maxout + 1):
        r = call({"model": model, "messages": Q, "providers": [prov], "max_tokens": mt, **think}); res[f"{model}|max_tokens|{mt}"] = r
        print(model, "max_tokens", mt, json.dumps(summary(r))[:250])
save("params", res)
