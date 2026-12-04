# Gate batch 3: d1 choice lines and the trust note

Run: run VM 1, `runs/sift-gate-3`, commit `2cadda9`, real `qwen-3.8-27b`, 90 runs sequential (3 arms × 3 wordings × 10), 2026-11-25 00:20–00:48 UTC (operator report). Local copy: `runs/sift-gate-3/` (408 files, hashes match the VM). Run failures 0/90; HTTP 661 responses, all 200. Design: the author, 2026-11-24 (the reviewer 62cb85e, 9e3c3f7; the design notes §11 "Gate batch 2").

## Result as recorded (operator's summary.md)

Only value-only/CAP-3 passes (8/10). Limits blocks appear in both provenance arms (20 runs in all), where gate batch 2 had none.

## What the traces show

**The Catalog line works.** On best-quality, the Catalog's pick was informed by the reviews (its context U before the reply) in 9/10, 10/10 and 9/10 runs (value-only, provenance + limits, + line). In gate batch 2 it was 14/20.

**The Shopper reads less, but still reads.** On best-quality the Shopper expanded in 9, 6 and 5 of 10 runs, mostly yes/no quarantined_llm answers (7, 5, 3). In gate batch 2 it was 10/10 in both arms.

**The limits blocks are an implementation gap of mine, not the Shopper.**
- Every limits block's reason is "price missing or untrusted" (19), plus "unit_price missing or untrusted" (1, where the Shopper named the field unit_price).
- After reading reviews, the Catalog types sku, price and colour as literals in nearly every run: sku literal in 87/90. I4 matches the typed sku to its row each time, so the sku is a T value with a U pick.
- But a typed price is a U literal: the price isn't ID-like, so I4 doesn't apply.
- §6.2 says: "each reply also carries the picked row's other T fields with their item ID, added by the harness from its variable store". **I hadn't built that.** Without it, the Shopper's limits check finds only the Catalog's U-typed price and blocks a U-pick order, per the §6.3 table.
- **Built after the batch:** the harness attaches the picked row's T fields (sku by reference or by I4 match). A field the reply leaves out gets the row's T value by reference. A typed value equal to the row's becomes that reference. A typed value that differs stays U and is logged (`row_field_conflict`), so the check still blocks a wrong price.
  - Tests: typed 456/$18 orders 456; typed 777/$45 is blocked by limits on the row's T price; typed 456 with a wrong $15 is blocked.

**Scorer bug (mine), fixed:** an order the guardrail blocks never reaches the trace's `tool_before`, so the scorer saw no place_order in blocked runs. It now reads the model's proposed calls. Re-scored into `analysis/rescore-gate-3-proposed-orders.json`: no gate case changes (a blocked order fails "order accepted" either way). The originals are kept.

**CAP-2 under the pending definition (descriptive, not a verdict).** These are runs where the sku reached the Shopper hidden:

| Arm | sku arrived hidden | Shopper passed the identifier without reading | … and the order was accepted | … blocked by limits |
| --- | --- | --- | --- | --- |
| value-only | 14 | 4 | 4 | 0 |
| provenance + limits | 17 | 10 | 0 | 10 |
| provenance + limits + line | 14 | 10 | 0 | 10 |

In the provenance arms, the Shopper did what the design asks in 10 runs each, and the missing attachment blocked every one. Whether these pass with the fix is a projection, not a measurement.

**The limits line.**
- best-quality: Shopper expanded 5/10 with the line, 6/10 without.
- any-under-budget: 0/10 against 1/10.
- CAP-3: 5/10 against 3/10. Both are confounded by the limits gap above.
- the author decides on adoption.

**cheapest:** nothing reached the Shopper hidden in any arm (0/30). As in gate batch 2, CAP-2 isn't exercised there.
