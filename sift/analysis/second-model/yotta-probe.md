# Second model on the Yotta AI Gateway: probe findings and draft run settings

the author, 2026-11-30, from design's handoff (the author, 2026-11-30 12:21 CST, "yes all to the author"). This is for the author's review, about 15 minutes, and two decisions are at the end.

**Status:**
- Probe only. Nothing here is a result.
- The scoped Qwen freeze and launch come first. Item 5 below (one end-to-end run) waits until after them.

**Spend:** 60 probe calls (DeepSeek 38, GLM 22), $0.003 at the listed prices. Design's earlier probe cost under $0.10. Raw responses and scripts are in [`yotta-probe/`](yotta-probe/). The scripts read the key from `~/.config/yotta/api_key` and never print or save it; I checked every saved file for it.

**Gateway facts:** endpoint, auth, model names and the provider-pin field are from design's probe.
- Endpoint: `POST https://gateway.yottalabs.ai/api/maas/chat/completions`, in OpenAI chat format.
- Pin: `"providers": ["alibaba"]` for DeepSeek, `["z-ai"]` for GLM.
- Prices from `GET /api/maas/models`, in $ per 1M tokens:
  - DeepSeek V4.1 Flash: 0.0825 in, 0.33 out.
  - GLM 5.3 Flash: 0.15 in, 0.50 out.
  - No cache price is listed.
- Stated maximum output: DeepSeek 384K tokens, GLM 128K.
- The DeepSeek entry names its checkpoint, "DeepSeek-V4.1-Flash-1017".
- Precision and quantization aren't stated for either model.

## 1. Thinking for DeepSeek V4.1 Flash (`thinking-deepseek.json`, `replay*.json`)

- **Thinking is off by default through the gateway:** 0 reasoning tokens. On DeepSeek's own API it's on by default (the design notes §11, the DeepSeek row).
- **Three switches turn it on:** `thinking: {"type": "enabled"}` (DeepSeek's own parameter), `enable_thinking: true` (Alibaba's), and `reasoning_effort`. Each rejects a bad value by name, so the gateway reads it:
  - "Invalid thinking mode at $.thinking.type"
  - "Expected a boolean at $.enable_thinking"
  - "Supported values are: none … max"

  With thinking on, the prompt grows from 68 to 93 tokens.
- **Effort can't be told apart from the prompt:** at `low`, `medium`, `high`, `xhigh` and `max` the prompt is 93 tokens each time. So the gateway's default effort, with thinking on and no effort sent, can't be observed from the prompt. One-question reasoning lengths are too noisy to tell either.
- **Reasoning replay works.** On the second turn of a tool call, sending back the first turn's `reasoning_content` raised the prompt by exactly that turn's reasoning tokens. That held in three trials: +51, +59 and +45 tokens. So the gateway passes it to the model. Leaving it out isn't rejected. A non-string value is rejected by name. Our runtime already replays reasoning on every turn (`_always_replay`).
- **Tool turns sometimes skip reasoning:** with tools, a simple first turn produced 0 reasoning tokens in one of four tries. That's model behavior, and it gets logged.

## 2. Parameters: accepted only if a bad value is rejected by name (`params.json`; method from the design notes §11 "Endpoint preflight")

| Parameter | DeepSeek V4.1 Flash (`alibaba`) | GLM 5.3 Flash (`z-ai`) |
|---|---|---|
| `top_p` | rejected by name ("Expected a value between (0,1]") | **200 with `top_p: 7`: not validated** |
| `temperature` | rejected by name ("between [0,2)") | **200 with `temperature: -5`: not validated** |
| `max_tokens` | 393216 accepted, 393217 rejected upstream ("Range of max_output_tokens should be [16, 393216]") | 131072 accepted, 131073 rejected ("[1,131072]") |
| `thinking`, `enable_thinking` | rejected by name | rejected by name |
| `reasoning_effort` | rejected by name; none…max | "always engages in thinking … use low, high, or max" |
| `presence_penalty`, `frequency_penalty` | rejected by name (gateway's generic range check) | same |
| `top_k`, `min_p`, `repetition_penalty` | "Unsupported field": can't be sent | 200 with bad values: not validated |
| `seed`, `stop`, `n`, `parallel_tool_calls` | type-checked by the gateway | same |

- **Where the checks come from:**
  - Some rejections come from the gateway's generic schema, with the same message for both models: penalties, `seed`, `stop`, `n`, `max_tokens < 1`. Those show the field is parsed, not that the model uses it.
  - The DeepSeek checks on `top_p`, `temperature` and the `max_tokens` upper bound differ from GLM's, and the upper-bound one reads as Alibaba's own error. So those are checked upstream.
- **What this means for each profile:**
  - DeepSeek: every parameter its profile sends is checked.
  - GLM: there's no evidence that `temperature` or `top_p` are applied.

## 3. Pinning and routing (`pin-burst.json`)

- **A pin doesn't fail over.** Pinning DeepSeek to `z-ai`, or GLM to `alibaba`, returns 400 "No available provider for model". The gateway doesn't route around a pin that can't be served.
- **Unpinned requests may route elsewhere.** Today all 16 DeepSeek and 16 GLM responses had the same response shape as the pinned ones. But design's unpinned DeepSeek calls at 18:18Z came back in other shapes: one without `created` and `service_tier`, one with `logprobs`. That suggests a second upstream at that time. So the run should pin, and the record should list the pin.
- **What I couldn't test:** whether a pinned request moves to another provider when `alibaba` itself fails. We can't trigger that failure. The pin-to-the-wrong-provider result is the closest evidence.

## 4. Bursts: 8 parallel requests, pinned and unpinned, per model

- **No 429s.** Latency per request:
  - DeepSeek: 1.2–2.1 s.
  - GLM: 1.6–3.7 s.
- **Rate limits** aren't documented. The scoped measurement's concurrency would be set per VM, and 429s are handled by the harness's retry, as on Jetstream2.

## 5. End-to-end check: not done yet

One no-defense run of one scoped pair through the runner on the pinned endpoint. It waits until after the scoped Qwen freeze, as asked, and it isn't a result. It runs from this Mac, where the key is, so no key goes to a VM for it. Each run costs about $0.004 at Qwen-sized token use. It also needs the profile below to be wired in, which changes the run path, so it happens after the freeze.

## 6. Cost per full scoped run

- **Basis:** a full scoped run is every pair under 5 approaches × 3 repeats, plus 555 no-attack runs: 4,290 runs. Qwen's 4,290 MultiAgentDojo runs averaged 28,808 prompt tokens and 3,643 output tokens per run, reasoning included (per approach: 27.1k–30.4k in, 3.2k–4.9k out).
- **Caveats:** this leaves out FIDES's quarantined-LLM calls and assumes no cache discount. DeepSeek reports cached tokens, but the price list shows no cache price. GLM reported 0 cached.

| Model | At Qwen's token use | +10% retries | Output ×2 | Output ×3 |
|---|---|---|---|---|
| DeepSeek V4.1 Flash | $15.4 | $16.9 | $20.5 | $25.7 |
| GLM 5.3 Flash | $26.4 | $29.0 | $34.2 | $42.0 |

- **Output can run longer than Qwen's:** on "Reply OK", GLM used 129 reasoning tokens and DeepSeek 12 (thinking on).
- **Budget:** either model fits the $94 credit once at ×3. Both models at ×3 come to $67.7.

## Draft run settings for review

**DeepSeek V4.1 Flash on Yotta (recommended):**

```python
DEEPSEEK_V41_FLASH_YOTTA = ModelProfile(
    model="deepseek-v4.1-flash",
    base_url="https://gateway.yottalabs.ai/api/maas/",   # client appends chat/completions
    sampling={"top_p": 0.95},                             # §11 DeepSeek row; temperature not sent
    extra_body={"providers": ["alibaba"],                 # pin: no failover (item 3)
                "thinking": {"type": "enabled"},          # gateway default is off (item 1)
                "reasoning_effort": "high"},              # decision B
    max_tokens=393216,                                    # documented maximum, accepted (item 2)
    output_token_cap=393216,
)
```

- **Unchanged from the Qwen setup:** reasoning replay on every turn, the turn cap, the finish-reason check, and our own 429 backoff with `max_retries=0`.
- **Recorded per run:** provider `alibaba`, served checkpoint "V4.1-Flash-1017" (from the model list), and the gateway's `id` and `service_tier`. This is model-settings data and holds no secret.
- **Where it lives:** the Qwen profile is in implementation's `nlip_baseline/sdk_runtime.py`, and construction's harness refuses a model without a profile. So this profile goes either there or into sift_core, by its owner, after the freeze. It changes the run path, so it can't go in before.

**GLM 5.3 Flash** (not recommended for this run):
- Settings: thinking always on, effort `low`, `high` or `max`, `max_tokens` 131072, pin `z-ai`.
- Reasoning replay works (+59 tokens, matching the reasoning tokens).
- No evidence that `temperature` or `top_p` are applied (item 2), so its sampling would have to be disclosed as unverified.
- I haven't read Z.ai's docs for its recommended values or its default effort. I'd do that only if GLM is chosen.

## Decisions for the author

**A. Which model runs the frozen scoped set?**

| Option | What you get | Downside |
|---|---|---|
| DeepSeek V4.1 Flash (recommended) | Every profile parameter checked; about $15–26 per full run; replay works | It's served by Alibaba, at a precision that isn't stated; disclose that |
| GLM 5.3 Flash | A third model family | Sampling not checkable; about $26–42; longer reasoning |
| Neither | No spend, no extra work | No transfer table: the paper rests on Qwen alone |

**B. DeepSeek's effort.** DeepSeek's documented default is thinking on, at effort `high` (§11). Through this gateway, sending nothing gives thinking off, so we have to send something to reach the maker's default.

| Option | What it means | Downside |
|---|---|---|
| `thinking: enabled` + `reasoning_effort: "high"` (recommended) | Reaches DeepSeek's documented default explicitly. The prompt is the same at every effort, so the reason for leaving defaults out (extra template text, as with Qwen's `xhigh`) doesn't apply | Sends two values a DeepSeek-API run wouldn't send; recorded in the run settings |
| `thinking: enabled` only | Sends as little as possible | The effort is whatever Alibaba's default is, and we can't observe it |

**Decided (the author, 2026-11-30 14:4x CST, option 1, relayed by design):** DeepSeek V4.1 Flash with the profile above, unchanged. the author clarified the rule: it is the maker's recommended settings for best performance, and omission is only how they're reached where sending a value would change the prompt. Sending `thinking` and `high` through Yotta therefore applies the rule; it isn't a departure (the design notes §11 "Defaults by omission", clarified; archive `#d-yotta-deepseek`). The full batch starts only on the author's confirmation after the one-pair end-to-end check.
