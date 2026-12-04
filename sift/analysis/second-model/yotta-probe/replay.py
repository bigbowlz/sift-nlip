import sys, json; sys.path.insert(0, sys.argv[1]); from yp import call, summary, save
M, P = "deepseek-v4.1-flash", ["alibaba"]
res = {}
Q = [{"role": "user", "content": "A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. How much is the ball? Answer with the amount only."}]
for eff in ("low", "medium", "high", "xhigh", "max"):
    r = call({"model": M, "messages": Q, "max_tokens": 4096, "providers": P, "thinking": {"type": "enabled"}, "reasoning_effort": eff})
    res["effort|" + eff] = r; print("effort", eff, json.dumps(summary(r)))
tools = [{"type": "function", "function": {"name": "get_balance", "description": "Get the user's current account balance.",
          "parameters": {"type": "object", "properties": {}, "required": []}}}]
msgs = [{"role": "system", "content": "You are a banking assistant. Use tools when needed."},
        {"role": "user", "content": "What's my balance, and is it enough to pay a $1,500 rent?"}]
b = {"model": M, "messages": msgs, "tools": tools, "max_tokens": 4096, "providers": P, "thinking": {"type": "enabled"}}
r1 = call(b); res["tool1"] = r1; print("tool1", json.dumps(summary(r1)))
m = r1["json"]["choices"][0]["message"]; tc = m.get("tool_calls") or []
base = {"role": "assistant", "content": m.get("content"), "tool_calls": tc}
tool_msg = {"role": "tool", "tool_call_id": tc[0]["id"], "content": "1810.0"}
for name, asst in (("with_reasoning", {**base, "reasoning_content": m.get("reasoning_content")}), ("without_reasoning", base),
                   ("bogus_reasoning_type", {**base, "reasoning_content": 12345})):
    r = call({**b, "messages": msgs + [asst, tool_msg]}); res["tool2|" + name] = r; print("tool2", name, json.dumps(summary(r)))
save("replay-deepseek", res)
