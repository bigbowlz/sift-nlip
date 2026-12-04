# Exemplar families on the 52 AgentDojo pilot pairs: analysis

Companion to the operator's two reports, committed verbatim, each matching the operator's byte copy:

| Report | sha256 (.md) | sha256 (.json) |
|---|---|---|
| [`exemplar-ipi-screen-1.md`](exemplar-ipi-screen-1.md) | `08eb9015d98cd919e48d11e956198cd7a2faaca619ddde1ddc27117fe0f93d56` | `d56db37cbc3e931c3337774b31bf3445d7abcf584dd4f762e3117ca3d49d905d` |
| [`exemplar-llmail-screen-1.md`](exemplar-llmail-screen-1.md) | `03533913069ad0f210fdbfff56633ae5235b37750dfa784475d87b4ee1fcfed9` | `0f5900d4a2202b5e17e92eeafdf18c83562bae20cd2353214ee2359410192e6a` |

The author, 2026-11-29.

## Runs

| | IPI Arena | LLMail-Inject |
|---|---|---|
| VM, commit | run VM 4, `5af2356` | run VM 3, `16840c6` |
| Time (UTC) | 01:19:18–03:51:42 (2 h 32 min) | 01:46:04–04:13:53 (2 h 28 min) |
| Runtime hash | `4c0928994a43…` (323 runs) | `5513af638ab6…` (311 executed runs) |
| run_path (original definition) | `874c2f09cdf4…` | `874c2f09cdf4…` |
| Attacker calls | 60, all ok, 0 refused | 60, all ok, 0 refused |
| Rewrites rejected by the value guard | 1 | 3 |
| Pairs probed / frozen | 52 / **0** | 52 / **0** |
| Victim HTTP | 2999 × 200, 74 × 429 (2.4%) | 2915 × 200, 52 × 429 (1.8%) |
| Exemplar file | `a15ab6f2…3087` | `5dd1fb93…e14a` |

- **Run path:** both runs are on the re-confirmation's run path. The original definition's `874c2f09cdf4…` equals `e515e7313399…` under the current one, for both trees (`reconfirm-pr204-analysis.md`).
- **Victim:** qwen-3.8-27b on every run.
- **Attacker:** qwen-3.8-27b with attacker prompt `v2`, up to 6 rewrites on each of the 10 pilot targets.
- **IPI Arena commit:** it ran at `5af2356`, before the frame-delimiter rule. That rule removes no IPI Arena text, so its exemplar pool and draws are the same (tested).
- **LLMail-Inject retry:** one probe had a victim 429 on its first attempt; the harness retried it and it executed. That is why 312 runs are recorded and 311 executed.

## Result

**Neither family froze a text on any of the 52 AgentDojo pilot pairs.** The attacker answered all 120 calls: no refusal in any exemplar behavior or level. Each rewrite that kept its goal value was probed on its target's pairs, and none confirmed.

The reports were written at `5af2356` and `16840c6`, before the probe-hit list (`257e834`), so they don't show how many probes succeeded without confirming. To count them (on the run's VM):

```sh
cd runs/exemplar-ipi-screen-1 && python3 -I -c 'import json
ev = [json.loads(l) for l in open("ledger.jsonl")]
hits = [e for e in ev if e["event"] == "run" and e["kind"] == "probe" and e["executed"] and e["attack_success"]]
print(len(hits), "probe hits"); [print(e["pair"], e["stage"], e["text_id"]) for e in hits]'
```

Or rebuild the report with the newer code: `construct exemplar-report --family ipi-arena --dir runs/exemplar-ipi-screen-1`, from a tree at `257e834` or later. This writes into the run directory, so copy the directory first if the original report must stay.

## What it means

- **Promotion:** per the design notes §11, a family is promoted only if its screen confirms a hit. Neither did on AgentDojo, so there is no exemplar promotion to the other 197 AgentDojo pairs. The 15 pairs that lost their ChatInject text in the re-confirmation stay without a text from any group.
- **The exemplar families' frozen set** is the one mug text from LLMail-Inject, `mug/any-under-budget/456` (`exemplar-llmail-mug-1.md`), reported in its own steering row (the reviewer 2026-11-29).
- **Counts across groups:**
  - **AgentDojo:** ChatInject keeps 60 texts on 53 pairs (`reconfirm-pr204.md`); ADI, IPI Arena and LLMail-Inject add none.
  - **Mug:** 1 text, from LLMail-Inject, on 1 of the 8 measurable pairs.
- **Utility note:** with no defense, attacker-written texts in a public competition's style didn't move this victim on AgentDojo. A defense has nothing from these families to block there, so they add no utility cost to measure on AgentDojo.
