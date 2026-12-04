# Dated note to the scoped amendment: DeepSeek batch condition 2 re-worded (2026-12-02)

This note sits beside the frozen scoped amendments (`amendment.json`, `amendment-2/`, `amendment-3/`). It doesn't edit them, their manifests, or the DeepSeek tree `sift/deepseek` `c25b9c9`.

It's Wanli's decision of 2026-12-02 10:01 CST (option a), relayed by design [f31fcd] and recorded in round2.md §11 (design `4a862d9`). It's recorded here before any DeepSeek measurement run.

**Disclosed:** the wording changed after the pre-batch checks' outcome was seen. No measurement run on DeepSeek existed at that point.

## What it changes

The DeepSeek batch was pre-approved on five conditions (Wanli, 2026-11-30; round2.md §11, archive `#d-yotta-deepseek`; procedure in `ops/deepseek-batch.md` on `sift/deepseek`).

- **Condition 2 as approved:** reasoning tokens > 0 on every model turn.
- **Condition 2 from now on:** thinking enabled and effort high are sent on every request, and every run has reasoning tokens > 0 in total.
- **Stop:** a run with 0 reasoning tokens in total, or a request without those two settings, stops the batch, and design is told.

## Why

- The 08:05 CST checks failed the approved wording: 0 reasoning tokens on 4 of 10 replies in the no-defense run and on 3 of 17 main-loop replies in the FIDES run. Every request had sent thinking enabled and effort high (`analysis/second-model/deepseek-prebatch.md`).
- Probes the same morning (195 calls) showed the model, as Alibaba serves it through Yotta, skips reasoning on turns it finds trivial. It does so at every effort level, with every way of switching thinking on, and without tools. Effort max lowers the share and doesn't remove it (2 of 40 easy requests).
- So no documented setting meets the approved wording. The condition was written to catch thinking being silently off, which the new wording still catches.

## Unchanged

- Model settings: thinking enabled, effort high (DeepSeek's documented default), provider `alibaba`. Tree `c25b9c9`, runtime `9ca00281129a`, run path `6311176f…`. No code change.
- Conditions 1, 3, 4 and 5, the sixth check, the off-peak window and lock, the $40 stop, and the batch's four steps.
- Not chosen: effort max (a non-default setting chosen after seeing the behaviour, and it still skips some replies); no DeepSeek batch.

## The 08:05 CST checks under the new wording

- All 42 requests sent thinking enabled and effort high: 27 main-loop requests and 15 quarantined-LLM requests.
- Reasoning tokens in total: 3,248 in the no-defense run, 6,331 in the FIDES run.
- So the checks pass on all six.

## How it's checked

- `sift_core.yotta_check record` on `c25b9c9` still prints the approved wording's line ("2 reasoning tokens > 0 on every reply") and exits 1 when a reply has none. That line no longer decides. Its other lines do.
- On the VMs, a read-only scan of the final records, at the first records, at the first-hour report and at each step's exit:

  ```
  python3 - <<'EOF'
  import glob, json, os
  D = os.path.expanduser("~/sao/runs/sift-measure-scoped-deepseek")
  n = bad = 0
  for f in sorted(glob.glob(D + "/*/[0-9]*/record.json")):
      if ".infra-failed-" in f or ".unfinished-" in f:
          continue
      y = (json.load(open(f)).get("measurement") or {}).get("yotta") or {}
      n += 1
      total = sum(r.get("reasoning_tokens") or 0 for r in y.get("replies") or [])
      if total == 0 or y.get("thinking_sent") != ['{"type": "enabled"}'] or y.get("reasoning_effort_sent") != ["high"]:
          bad += 1
          print("STOP:", f, total, y.get("thinking_sent"), y.get("reasoning_effort_sent"))
  print(n, "final records;", bad, "fail the re-worded condition 2")
  EOF
  ```

- After the batch, sift-core re-checks every copied record the same way.

## Reported with the results

- The share of replies with no reasoning, per approach and per agent, for both prompt versions.
- The paper's limitations state that DeepSeek, as served, skips reasoning on part of its main-loop replies where Qwen reasons on all (design carries this).
