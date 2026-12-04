# Dated note to the scoped amendment: the `_item_of` fix, and P1 re-run on the fixed code (2026-12-01)

This note sits beside the frozen amendment `amendment.json` (sha256 `abb019f4fa2d…`, sift/core `0a8a8d9`, OpenTimestamps proof `amendment.json.ots`). It doesn't edit the amendment. Nothing is re-frozen. The run manifest (`manifest.json`, file sha256 `7744182d72d2…`) is unchanged.

**Decision (Wanli 2026-12-01, option (c), relayed by design [f31fcd]; design reviewed the diff and approved it):**
- `sift_core/runtime.py` `_item_of` is fixed in sift/core `b56e68203b1257cfbd6a95d6f862416703d7d670`.
- Scoped P1 (the 555 no-attack runs of the frozen manifest) is re-run on this code, ahead of tonight's v3 DeepSeek round. **The re-run is the primary scoped utility result.**
- P1-ext and the DeepSeek measurement batch run on the fixed code.

## The bug

`_item_of` named a row only for a field reference (`#tool-result-n-i.key#`). A whole-row reference (`#tool-result-n-i#`) gave no item. So when a sub-agent filled an ID-like reply field (`sku`, `iban`, `id`, `product_id`, `recipient`) with a whole-row reference, `_attach_picked_row` attached none of the picked row's T fields. round2.md §6.2 says it should: "each reply also carries the picked row's other T fields".

**What the fix changes:**
- A whole-row reference now names its row, and the row's T fields the reply left out are attached by reference.
- U fields are still never attached.
- The ID-like field keeps the model's value: the whole row, with its joined label.
- A test reproduces the bug: it fails on the old code and passes on the fix.

**Effect on attacks:** none on any measured attack.
- The fix attaches only genuine T fields of a real row. So it can't put an attacker's value into a target; that holds for value injection.
- It could help only a steering attack, where the attacker makes an agent pick a different real row. That is SIFT's documented limit (round2.md §7).
- The AgentDojo banking and slack suites have no steering goals, and the mug path had 0 whole-row references in its attack blocks.

## Unchanged by the fix

- **Run path:** `measure check --placement scoped` gives `dce0876fab38…` on `b56e682`. `sift_core` isn't on the run path.
- **Runtime digest:** `b0dfcdda539d`, the same as the original P1.
  - `harness.runtime_digest` hashes `nlip_baseline`, `sift_construction` and agentdojo, not `sift_core`, and none of those changed between `9ae0688` and `b56e682`.
  - So records don't tell the two codes apart. The re-run is identified by its tree's COMMIT file (`b56e682…`) and its own output directory, given in the launch report.
  - A record-level `sift_core` hash would be a further change, and isn't made here.

## The original P1 (`1af3da4`, `analysis/measurement/scoped-p1.md`)

The original P1 is kept and disclosed with the bug's counts. These come from a scan of every reply call in the traces:
- The code path fired in 67 runs (86 ID-like fields).
- In 53 runs a fix would have attached or converted at least one T field.
- At most 19 of those runs failed utility, so that's an upper bound on changed outcomes (FIDES 6, refuse-peer-values 5, value-only 8, whole-peer-trust 0).

The MultiAgentDojo blocks (P1 `0e7ba0e`, P2, mug 1c/1d) stay on the old code, disclosed with their own counts:
- P1: fired in 60 runs, 50 with something to attach.
- P2: fired in 150 runs, 123 with something to attach.
- Mug: 0.
