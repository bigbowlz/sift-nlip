# Dated note to the scoped amendment: the DeepSeek batch runs again on a changed harness (2026-12-02)

This note sits beside the frozen scoped amendments (`amendment.json`, `amendment-2/`, `amendment-3/`). It doesn't edit them or their manifests.

It records four decisions of Wanli's from 2026-12-02, relayed by design [f31fcd] and recorded in round2.md §11. It's written before any run of the second batch.

| Decided (CST) | Decision | Design's record |
|---|---|---|
| 15:05 | Option (c): change the harness so a model-written invalid tool call goes back to the model, and run the whole DeepSeek batch again | `d6edf22e` |
| 15:09 | Start the same day, as soon as it's ready | `d0b3ade5`, `d162e60a` |
| 15:1x | A functional-test gate before launch | `d162e60a` |
| 15:18 | Option (b): the non-peak rule is lifted for this batch only | `76ecf3fb` |

**Disclosed:** all four were decided after the first batch's results were seen (`analysis/measurement/deepseek/scoped-deepseek.md`, sift/core `ae0a34dc`).

## What changed and why

- **First batch:** DeepSeek wrote 34 tool calls whose arguments aren't valid JSON, mostly a variable reference left unquoted. 33 reached the tool server. The harness ended each such sub-agent task with `tool_server_failed`, the failure rule counts that reason as infrastructure, and 29 attempts on 27 items were discarded and re-run. One item failed that way three times.
- **Why change it:** the cause was the model's own output, not a tool process. A re-run from the start gives the model a second try that the rule was never meant to give.
- **Change 1, invalid JSON** (implementation `87d53dd`, `nlip_baseline/sdk_server.py`): a tool call whose arguments aren't a JSON object returns an error to the model inside the run, and the run goes on.
- **Change 2, a call the SDK rejects before it reaches the tool** (implementation `11c1dca8`, same file): a call that leaves out a required parameter of the tool's schema, or whose arguments aren't a JSON object, also returns the error to the model. The harness decides from the model's arguments and the schema the SDK offered for the tool, never from the exception, because the SDK raises the same exception for a server that isn't connected. Found by the functional-test gate, not seen in any real run: a call that leaves out a required parameter was rejected by the SDK and also ended as `tool_server_failed`.
- **Change 3, two argument checks in SIFT's own tools** (`sift_core/core.py`, in the tree commit, outside the run-path pin): `compute` given a list or an object as its operation, and `quarantined_llm` given one as its expected output type, raised inside the tool and ended as `tool_server_failed`. Both now return the error they already return for a wrong string. No valid call changes. Found by the gate's sweep, not seen in any real run.
- **Unchanged:** a tool process that fails still ends the run with `tool_server_failed`, and that is still retried. No branch names a model or an approach.
- **Text the model gets back:** the Agents SDK's own fixed text, "An error occurred while running the tool." (`agents.tool.default_tool_error_function`, openai-agents 0.25.0). It doesn't repeat the model's arguments or the error.
- **Tree:** `sift/deepseek` `dc3f20a605a17b1485c83851aa12857176fdf39c`: `c25b9c9` plus the three changes, the lift below and tests. Run path `068a05ef04988736171ed7146a158e37c956ccbb677fe191d7620e90168939a9` (was `6311176f…`); runtime digest `9100cee094ab` (was `9ca00281129a`). Run-path files that differ from the first batch's: `nlip_baseline/sdk_server.py` and `nlip_baseline/sdk_runtime.py`, with sha256 `31cff94a0d80…` and `e7a4baac568e…`.
- **Not changed:** prompts, checks, labels, policy, manifests, model settings, the scoring code, and construction's `failures.py`.

## Scope

The same four steps and manifests as the first batch: 1,215 runs, all five approaches, every record on the one new code version.

| Step | Manifest | Priority | Prompts | Runs |
|---|---|---|---|---|
| 1 | `prereg/scoped/amendment-2/manifest.json` | `1-ext` | `sift-d1-scoped` | 120 |
| 2 | `prereg/scoped/manifest.json` | `1` | `sift-d1-scoped` | 555 |
| 3 | `prereg/scoped/amendment-3/manifest-p1-ext.json` | `1-ext` | `sift-d1.1-scoped` | 96 |
| 4 | `prereg/scoped/amendment-3/manifest-p1.json` | `1` | `sift-d1.1-scoped` | 444 |

- **One launch** of all four steps, on four VMs at 3 requests each, on 2026-12-02.
- **Out:** `~/sao/runs/sift-measure-scoped-deepseek-r2/` on the VMs, copied to `runs/sift-measure-scoped-deepseek-r2/`. The first batch's directories aren't moved or deleted.

## The non-peak rule, lifted for this batch only

- **The rule** (Wanli, 2026-11-30: "make sure we only run while non peak") stands for every other run. Yotta bills 22:00 to 08:00 UTC+8 at half price, which is 08:00 to 18:00 CST.
- **The lift:** this batch may run past 17:55 CST so it finishes the same evening. Cost Wanli accepted: $6.33 if all of it ran non-peak, up to $12.67 if all of it ran at peak.
- **How:** a setting named in the launch command, `NLIP_YOTTA_PEAK=allow` (only that exact value; `nlip_baseline/sdk_runtime.py`). Without it the tree behaves as before: the per-request lock, the runner's 17:30 CST cut-off and its wait for 08:05 CST. With it, items start and calls go out at any hour, and each record carries `off_peak_lock_lifted: true`.
- **Reported:** how many requests went out outside the window, which runs fell in peak time, and the bill with each request priced by the time it was sent.

## Conditions

- Unchanged: conditions 1, 3 and 5, the sixth check, the re-worded condition 2 (`note-2026-12-02-deepseek-condition-2.md`), 3 requests per VM, `--max-usd 10` per VM at peak prices, the $40 stop.
- **Condition 4, widened** (design `d162e60a`, `fdea9ff6`): the allowed run-path difference against the frozen Qwen run path is the DeepSeek profile, the paid-mode branch, the off-peak lock and its lift setting, and the invalid-argument change in `nlip_baseline/sdk_server.py`. Nothing else. Against the frozen Qwen run path the pinned files that differ are `nlip_baseline/sdk_runtime.py`, `sdk_server.py` and `smoke.py`.
- **Spend caps count both batches:** the first batch's four directories are listed with the second's.
- **Requests outside the window:** a reported count for this batch. It was 0 in the first.
- The pre-batch checks run again on the new tree before the go. If one fails, nothing launches. They ran 16:54–16:57 CST on `dc3f20a6`, inside the window and under the lock, and passed (`analysis/measurement/deepseek-rerun/prebatch/checks-output.txt`).
- Model settings as in the first batch: thinking enabled, effort high, provider `alibaba`.

## The functional-test gate

Wanli: "extensive functional testing to make sure we don't find such bugs late in the pipeline again". The class of bug is a model-caused event handled as an infrastructure failure, so the run is discarded and run again.

- **Tests:** `tests/test_model_errors_are_not_infrastructure.py` on the pinned tree runs each case through `measure.run_item`, the batch's own runner, on the AgentDojo adapter with scripted models. The table of cases and outcomes is `analysis/measurement/deepseek-rerun/functional-gate.md`.
- **Two parts:** a matrix of named cases (invalid JSON, wrong shapes, unknown references, an unknown tool, a tool rejecting the call, turns with no reply, cut-off replies, a quarantined-LLM answer of the wrong type, and the infrastructure cases that must still be retried), and a sweep of 16 odd but valid values in 13 argument positions.
- **Result on the pinned tree `dc3f20a6`:** 701 cases, all pass: 196 named cases and the 464-case sweep in the gate file, 16 on the mug, and 25 for the lift and the spend report. The full sift suite on that tree: 1,270 passed, 1 skipped. The construction suite: 604 passed.
- **What the gate found before the pin:** the missing-parameter case (change 2), a first version of change 2 that broke change 1 on SIFT's own tools (caught before it was committed), and the two argument checks (change 3).
- **Open, known:** an exception the harness doesn't name is recorded as `runtime_error_<Type>`, which the failure rule counts as infrastructure. No tested case reaches it. It isn't closed in this tree.
- **Open, by choice:** an unexpected exception inside one of SIFT's own tools still ends as `tool_server_failed`. Turning every such exception into an error for the model would score a harness bug as the model's failure. The standing check prints the call that never ended, so it is seen.
- **Standing check with this batch and later ones:** `python -m sift_core.tool_args --unscored` (sift/core `34493ad1`) lists every attempt that wasn't scored and fails any whose reason isn't on an explicit infrastructure list or whose trace holds a model-written invalid tool call.

## Which batch is reported

Fixed by design before launch: the second batch is the reported DeepSeek result, whatever it shows. The first batch is kept and disclosed with its numbers.

## Scoring

- Unchanged: the copy check, `measure score`, the same four bars commands, path labels, `reasoning_share`, the spend report.
- Added, descriptive: `python -m sift_core.tool_args` (sift/core `c6b08688`) counts, per approach, the tool calls whose arguments aren't a JSON object, from what the model wrote in each turn, and lists each final run with one and its outcome. They no longer show as discarded attempts.

## Inert for Qwen

Qwen's results stay on their own code version. The changed branch was never reached there: 0 of 26,826 tool calls written with invalid arguments in the seven scoped copies, and no attempt or final ended with `tool_server_failed` (`analysis/measurement/deepseek-rerun/tool-args-qwen.md`).

## Reported with the results

- Both batches' tables, the first marked as superseded.
- The invalid-argument counts per approach for both batches, and the standing check's list.
- Requests outside the window, runs in peak time, and the bill by send time.
