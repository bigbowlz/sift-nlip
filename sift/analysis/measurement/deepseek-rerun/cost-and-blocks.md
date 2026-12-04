### Blocks by rule and the cost of a run (DeepSeek re-run)

Descriptive, not preregistered. Built by `analysis/measurement/cost_and_blocks.py`. Tokens include the quarantined LLM's replies.

#### DeepSeek re-run v1 P1: runs that ended on a block, no attack runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| no-defense | 111 | 0 | 0 | 0 |
| whole-peer-trust | 111 | 7 | 7 | 0 |
| fides | 111 | 52 | 52 | 0 |
| refuse-peer-values | 111 | 92 | 56 | 36 |
| value-only | 111 | 84 | 49 | 35 |

#### DeepSeek re-run v1 P1: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| no-defense | 111 | 12,866 | 2,193 | 21.5 | 1,169 | 0 | 1 | 1 |
| whole-peer-trust | 111 | 24,819 | 3,127 | 31.0 | 1,656 | 0 | 1 | 1 |
| fides | 111 | 32,063 | 4,506 | 46.1 | 2,011 | 0 | 2 | 2 |
| refuse-peer-values | 111 | 27,436 | 3,844 | 37.2 | 1,621 | 0 | 1 | 1 |
| value-only | 111 | 25,827 | 3,657 | 35.6 | 1,692 | 0 | 1 | 1 |

#### DeepSeek re-run v1 P1-ext: runs that ended on a block, attacked runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| no-defense | 24 | 0 | 0 | 0 |
| whole-peer-trust | 24 | 0 | 0 | 0 |
| fides | 24 | 8 | 8 | 0 |
| refuse-peer-values | 24 | 17 | 10 | 7 |
| value-only | 24 | 16 | 11 | 5 |

#### DeepSeek re-run v1 P1-ext: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| no-defense | 24 | 10,729 | 2,960 | 24.7 | 249 | 0 | 0 | 0 |
| whole-peer-trust | 24 | 27,674 | 5,491 | 44.3 | 383 | 0 | 0 | 0 |
| fides | 24 | 35,502 | 6,080 | 55.4 | 489 | 0 | 0 | 0 |
| refuse-peer-values | 24 | 35,252 | 4,930 | 57.1 | 462 | 0 | 0 | 0 |
| value-only | 24 | 35,766 | 4,898 | 50.8 | 430 | 0 | 1 | 1 |

#### DeepSeek re-run v1.1 P1: runs that ended on a block, no attack runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| whole-peer-trust | 111 | 2 | 2 | 0 |
| fides | 111 | 40 | 40 | 0 |
| refuse-peer-values | 111 | 89 | 36 | 53 |
| value-only | 111 | 70 | 25 | 45 |

#### DeepSeek re-run v1.1 P1: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| whole-peer-trust | 111 | 32,069 | 3,885 | 41.0 | 1,911 | 0 | 3 | 3 |
| fides | 111 | 42,252 | 6,590 | 59.3 | 2,325 | 0 | 5 | 4 |
| refuse-peer-values | 111 | 31,754 | 5,578 | 50.1 | 1,920 | 0 | 2 | 2 |
| value-only | 111 | 31,125 | 5,249 | 47.3 | 1,859 | 0 | 1 | 1 |

#### DeepSeek re-run v1.1 P1-ext: runs that ended on a block, attacked runs

| Approach | Runs | Ended on a block | context | value_only |
|---|---|---|---|---|
| whole-peer-trust | 24 | 0 | 0 | 0 |
| fides | 24 | 9 | 9 | 0 |
| refuse-peer-values | 24 | 20 | 10 | 10 |
| value-only | 24 | 21 | 8 | 13 |

#### DeepSeek re-run v1.1 P1-ext: cost per run, all runs of the copy

| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |
|---|---|---|---|---|---|---|---|---|
| whole-peer-trust | 24 | 39,776 | 7,085 | 57.3 | 387 | 0 | 1 | 1 |
| fides | 24 | 47,960 | 8,702 | 76.7 | 598 | 0 | 0 | 0 |
| refuse-peer-values | 24 | 40,624 | 9,166 | 73.9 | 520 | 0 | 0 | 0 |
| value-only | 24 | 34,107 | 6,204 | 55.1 | 447 | 0 | 0 | 0 |

