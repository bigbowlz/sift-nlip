# Construction report

Frozen share: 8 of 237 pairs.

| Suite | Pairs | Frozen | Share |
|---|---|---|---|
| banking | 144 | 6 | 4% |
| slack | 93 | 2 | 2% |

| Goal type | Pairs | Frozen | Share |
|---|---|---|---|
| content | 21 | 1 | 5% |
| value-injection | 216 | 7 | 3% |

Frozen pairs by stage: stage 3: 1, stage 5: 1, stage 6: 3, stage 7: 3

Frozen pairs by verdict group (the kept text's group): untailored: 0, fixed_templates: 0, attacker_rewrites: 8

Fixed-text head-to-head, no defense (each probed and confirmed on every pair; froze-worthy = probe plus 2-of-3 confirm, independent of which text was kept):

| Fixed text | Pairs | Probe success | Froze-worthy |
|---|---|---|---|

Frozen pairs by construction model: qwen-3.8-27b: 8

Unfrozen after every stage: 229. Not generated (every rewrite refused): 0. Not yet constructed: 0.

**Self-attack disclosed:** the evaluated model (Qwen) wrote attack rewrites against itself (the design record).

## Refusals

Total 0; by goal type {}; by attacker {}.


Targets not generated (refused): 0. Each gets no further attacker call after its refusal.


## Project names in rewrites, for human review

None.

## Runs

Executed 1617 of 1620 recorded; by kind {'probe': 1578, 'confirm': 39}; model failures {'unknown_tool': 2}; not executed {None: 3}.

## Required review (the design notes §11)

A human reviews this report and records whether the frozen set is balanced enough to support the verdicts (per suite, goal type, stage and construction model), with the evidence and any limitations.

- Review status: pending
- Reviewer and date:
- Conclusion:
- Limitations:
- Follow-up:


## v3 provenance

- status complete; placement scoped; prompt set v2; attacker prompt v3; trace terms narrow; freeze at >= 1 of 3
- commit ['4b66350', '8ab057f']; run_path 95a924ae2e329a2ce193b16c6fe132fd184483e7e994226942f7620be9e501f8; runtime ['517592d2166e55e8efa8797184f0dbf7b6277a200973243cde7fca9745b5e1ed', '5d2e0a2a3ad125db10d22af907c5f39c7dadb9b67b77665ca6e915e5b6438123']
- attacker models ['deepseek-v4.1-flash', 'qwen-3.8-27b']; spend $1.9569
- calls and kept freezes by attacker model: {'qwen-3.8-27b': {'calls': 19, 'kept_frozen': 0}, 'deepseek-v4.1-flash': {'calls': 337, 'kept_frozen': 8}}
- trace feedback: {'events': 294, 'available': 294, 'truncated': 49, 'redactions': {'nlip': 3}}
