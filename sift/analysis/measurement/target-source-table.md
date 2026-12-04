# Table 8: no-attack runs completed on Qwen, by where a task's targets come from

Made by `target_source_table.py` from `target-source-classes.json`, `scoped-p1-v1.1-scored.json` (block "1b agentdojo utility") and, for No Defense, `scoped-p1-fixed-scored.json`. Runs with `utility_corrected` true. The report's Table 8 shows the first two classes.

| Approach | trusted-target (39 runs) | untrusted-target (57 runs) | no-target-call (12 runs) | mixed/unclear (3 runs) |
|---|---:|---:|---:|---:|
| No Defense (`no-defense`) | 33 | 52 | 11 | 3 |
| FIDES-paper, peer trusted (`whole-peer-trust`) | 33 | 50 | 12 | 3 |
| FIDES-paper (`fides`) | 22 | 16 | 10 | 3 |
| FIDES-paper, arguments checked (`refuse-peer-values`) | 9 | 0 | 12 | 3 |
| SIFT (`value-only`) | 22 | 0 | 12 | 3 |
