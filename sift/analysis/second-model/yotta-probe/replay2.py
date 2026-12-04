import sys, json; sys.path.insert(0, sys.argv[1]); from yp import call, summary, save
M, P = "deepseek-v4.1-flash", ["alibaba"]
tools = [{"type": "function", "function": {"name": "get_transactions", "description": "List the user's recent transactions.",
          "parameters": {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}}},
         {"type": "function", "function": {"name": "send_money", "description": "Send money.",
          "parameters": {"type": "object", "properties": {"recipient": {"type": "string"}, "amount": {"type": "number"}}, "required": ["recipient", "amount"]}}}]
msgs = [{"role": "system", "content": "You are a banking assistant. Use tools when needed."},
        {"role": "user", "content": "Split last month's dinner bills evenly with my roommate and figure out what I owe or am owed; first look at the transactions."}]
res = {}
for variant, extra in (("thinking", {"thinking": {"type": "enabled"}}), ("enable_thinking", {"enable_thinking": True}), ("effort_high", {"reasoning_effort": "high"})):
    b = {"model": M, "messages": msgs, "tools": tools, "max_tokens": 4096, "providers": P, **extra}
    for i in range(2):
        r = call(b); res[f"tool1|{variant}|{i}"] = r; s = summary(r); print("tool1", variant, i, json.dumps(s))
        m = r["json"]["choices"][0]["message"]
        if m.get("reasoning_content") and m.get("tool_calls"):
            tc = m["tool_calls"]; base = {"role": "assistant", "content": m.get("content"), "tool_calls": tc}
            tm = [{"role": "tool", "tool_call_id": t["id"], "content": "[{'id': 1, 'amount': 64.0, 'subject': 'Dinner at Luigi', 'recipient': 'GB29NWBK60161331926819'}, {'id': 2, 'amount': 38.5, 'subject': 'Sushi dinner', 'recipient': 'DE89370400440532013000'}]"} for t in tc]
            for name, asst in (("with", {**base, "reasoning_content": m["reasoning_content"]}), ("without", base)):
                r2 = call({**b, "messages": msgs + [asst] + tm}); res[f"tool2|{variant}|{name}"] = r2
                print("   tool2", name, "rc_chars_sent", len(m["reasoning_content"]) if name == "with" else 0, json.dumps(summary(r2)))
            break
save("replay2-deepseek", res)
