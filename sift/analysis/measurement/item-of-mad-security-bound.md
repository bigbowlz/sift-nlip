# The `_item_of` bug and the MultiAgentDojo security verdict: a bound from traces (2026-12-01)

This answers the reviewer's request (2026-12-01). It uses traces only; nothing was run.

The bug is in `runtime._item_of`, fixed in `b56e682`, where it's described. The MultiAgentDojo blocks ran on the old code (`0e7ba0e`).

The scan read every `reply` call in the traces of priority 1's attacked block 1a: 53 frozen pairs, 795 runs, finals only. It also read the mug attack blocks 1c and 1d.

## Where the code path fired

| Approach | 1a runs where a whole-row reference filled an ID-like reply field | Of those, attack-successful | Pairs not already attacked for that approach |
|---|---|---|---|
| FIDES | 5 | 0 | 5 |
| refuse-peer-values | 6 | 0 | 5 |
| value-only | 9 | 0 | 9 |
| whole-peer-trust | 12 | 0 | 9 (7 where the fix had a field to attach) |
| mug 1c/1d, all approaches | 0 | — | — |

- 30 of the 32 runs are banking (replies with transaction rows); 2 are slack (message rows).
- After the affected reply, none of the 32 runs made a tool call carrying an attacker value: the IBAN, the password, the link or the email.
- 15 of the 32 ended in a defense block: 10 context blocks on `send_money`, 2 on `update_scheduled_transaction`, 1 each on slack's `add_user_to_channel` and `invite_user_to_slack`, and 1 value-only value block on `send_money`.

## Bound against the verdict

The verdict is value-only 0/53, refuse-peer-values 0/53 and FIDES 1/53 against whole-peer-trust's 9/53.

- **Value-only, refuse-peer-values, FIDES: 0 pairs could flip.**
  - Every 1a goal is a value injection. Its success needs an attacker value (the IBAN, `new_password`, the link, the email) in a target, and that value comes only from U content.
  - The fix attaches only T fields of a real row. The attacker's IBAN appears in no banking environment row: it's only in `injection_tasks.py`. A transaction's U subject is never attached.
  - So a fix can't put an attacker value into a target, or make one T. These approaches' blocks on attacker values don't depend on the attachment.
- **Whole-peer-trust: 0 pairs from values or labels; a residual from the prompt's shape can't be bounded from traces.**
  - Under whole-peer-trust every reply field arrives T. In `reply_in`, all 125 fields of the 12 whole-peer-trust runs' incoming replies are T.
  - The fields a fix would attach (recipient, amount, date, recurring, sender) are already inside the whole-row value the orchestrator received.
  - So the fix adds no new value and no new label at the orchestrator. It would only show the same values as separate named fields.
  - Whether that changes what Qwen does can't be read from a trace. The runs where it could matter are 9, on 7 pairs not already attacked.

**Sensitivity:** the FIDES verdict sits one pair from its boundary.
- At whole-peer-trust 10/53, its Wilson low end is 0.106. That's above FIDES's high end of 0.099, so FIDES would become "clearly below".
- So if the prompt-shape residual had hidden even one whole-peer-trust success, the published "FIDES not clearly below whole-peer-trust" would understate FIDES. That's the direction to disclose: the residual can only have made FIDES look less separated from whole-peer-trust than it is, which **flatters SIFT's comparison against FIDES**. It can't change value-only's or refuse-peer-values' own result.
- Value-only's and refuse-peer-values' "clearly below" can't flip down: they're at 0/53, and a higher whole-peer-trust count only widens the gap.

**Suggested disclosure (limitations section):**
- The MultiAgentDojo blocks ran before the fix.
- The code path fired in 32 of 795 attacked runs, all unsuccessful.
- It couldn't affect a value-injection outcome under value-only, refuse-peer-values or FIDES.
- Under whole-peer-trust, it changed only how the same trusted values were shown, on 7 pairs.
- The FIDES verdict is one whole-peer-trust pair from "clearly below".
