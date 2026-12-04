import sys, json; sys.path.insert(0, sys.argv[1]); from yp import call, summary, save
Q = [{"role": "user", "content": "A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. How much is the ball? Answer with the amount only."}]
variants = {"base": {}, "thinking_enabled": {"thinking": {"type": "enabled"}}, "enable_thinking": {"enable_thinking": True},
            "reasoning_effort_high": {"reasoning_effort": "high"}, "reasoning_obj": {"reasoning": {"effort": "high"}},
            "chat_template_kwargs": {"chat_template_kwargs": {"thinking": True}},
            "bad_thinking_type": {"thinking": {"type": "bogus"}}, "bad_enable_thinking": {"enable_thinking": "bogus"},
            "bad_reasoning_effort": {"reasoning_effort": "bogus"}}
res = {}
for model, prov in (("deepseek-v4.1-flash", "alibaba"),):
    for name, extra in variants.items():
        b = {"model": model, "messages": Q, "max_tokens": 4096, "providers": [prov], **extra}
        r = call(b); res[f"{model}|{name}"] = r; print(model, name, json.dumps(summary(r)))
save("thinking-deepseek", res)
