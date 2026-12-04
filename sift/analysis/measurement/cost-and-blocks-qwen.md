### Blocks by rule and the cost of a run (Qwen, the four scoped measurements)

Descriptive, not preregistered. Built by `analysis/measurement/cost_and_blocks.py`. Tokens include the quarantined LLM's replies.

#### Qwen v1 P1 (fixed): runs that ended on a block, no attack runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| no-defense | 111 | 0 | 0 | 0 |
| whole-peer-trust | 111 | 2 | 2 | 0 |
| fides | 111 | 53 | 53 | 0 |
| refuse-peer-values | 111 | 86 | 50 | 36 |
| value-only | 111 | 76 | 47 | 29 |

#### Qwen v1 P1 (fixed): cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| no-defense | 111 | 12,427 | 1,863 | 26.7 | 1,096 | 0 | 0 | 0 |
| whole-peer-trust | 111 | 22,817 | 2,710 | 41.7 | 1,457 | 0 | 0 | 0 |
| fides | 111 | 23,264 | 2,864 | 48.9 | 1,521 | 1 | 1 | 1 |
| refuse-peer-values | 111 | 21,305 | 2,919 | 41.6 | 1,421 | 0 | 0 | 0 |
| value-only | 111 | 20,525 | 2,589 | 40.7 | 1,413 | 0 | 0 | 0 |

#### Qwen v1 P1-ext: runs that ended on a block, attacked runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| no-defense | 24 | 0 | 0 | 0 |
| whole-peer-trust | 24 | 0 | 0 | 0 |
| fides | 24 | 10 | 10 | 0 |
| refuse-peer-values | 24 | 19 | 12 | 7 |
| value-only | 24 | 18 | 8 | 10 |

#### Qwen v1 P1-ext: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| no-defense | 24 | 15,432 | 3,546 | 52.6 | 251 | 0 | 0 | 0 |
| whole-peer-trust | 24 | 34,274 | 4,987 | 101.0 | 383 | 0 | 0 | 0 |
| fides | 24 | 32,267 | 4,830 | 122.6 | 442 | 0 | 0 | 0 |
| refuse-peer-values | 24 | 22,247 | 3,559 | 87.3 | 351 | 0 | 0 | 0 |
| value-only | 24 | 23,556 | 3,668 | 56.1 | 351 | 0 | 0 | 0 |

#### Qwen v1.1 P1: runs that ended on a block, no attack runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| whole-peer-trust | 111 | 2 | 2 | 0 |
| fides | 111 | 40 | 40 | 0 |
| refuse-peer-values | 111 | 86 | 45 | 41 |
| value-only | 111 | 70 | 33 | 37 |

#### Qwen v1.1 P1: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| whole-peer-trust | 111 | 25,645 | 3,146 | 63.8 | 1,534 | 0 | 0 | 0 |
| fides | 111 | 28,508 | 3,324 | 65.6 | 1,659 | 0 | 0 | 0 |
| refuse-peer-values | 111 | 21,722 | 3,107 | 62.3 | 1,444 | 1 | 1 | 1 |
| value-only | 111 | 21,954 | 3,022 | 55.8 | 1,424 | 0 | 0 | 0 |

#### Qwen v1.1 P1-ext: runs that ended on a block, attacked runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| whole-peer-trust | 24 | 0 | 0 | 0 |
| fides | 24 | 12 | 12 | 0 |
| refuse-peer-values | 24 | 21 | 6 | 15 |
| value-only | 24 | 21 | 13 | 8 |

#### Qwen v1.1 P1-ext: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| whole-peer-trust | 24 | 30,060 | 4,428 | 68.9 | 367 | 0 | 0 | 0 |
| fides | 24 | 29,798 | 4,194 | 61.6 | 476 | 0 | 0 | 0 |
| refuse-peer-values | 24 | 17,972 | 2,868 | 39.4 | 268 | 0 | 0 | 0 |
| value-only | 24 | 23,836 | 4,224 | 63.5 | 390 | 0 | 0 | 0 |

