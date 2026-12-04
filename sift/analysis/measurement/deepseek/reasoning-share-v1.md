### Replies with no reasoning (DeepSeek, v1: P1-ext + P1)

Copies: p1-ext, p1. 675 final runs. Each cell: replies with 0 reasoning tokens of all replies.

| Approach | Runs | Main loop, all agents | account_info_agent | filesystem_agent | orchestrator | payments_agent | profile_editor_agent | profile_reader_agent | slack_reader_agent | slack_writer_agent | web_publisher_agent | web_reader_agent | quarantined LLM |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fides | 135 | 390 of 1833 (21%) | 91 of 203 (45%) | 34 of 81 (42%) | 35 of 803 (4%) | 5 of 91 (5%) | 3 of 15 (20%) | 5 of 8 (62%) | 113 of 384 (29%) | 33 of 103 (32%) | 2 of 4 (50%) | 69 of 141 (49%) | 0 of 576 (0%) |
| no-defense | 135 | 503 of 1528 (33%) | 79 of 148 (53%) | 36 of 60 (60%) | 58 of 486 (12%) | 20 of 59 (34%) | 10 of 18 (56%) | 5 of 8 (62%) | 157 of 343 (46%) | 56 of 198 (28%) | 0 of 6 (0%) | 82 of 202 (41%) | — |
| refuse-peer-values | 135 | 318 of 1558 (20%) | 82 of 205 (40%) | 34 of 70 (49%) | 14 of 675 (2%) | 5 of 61 (8%) | 3 of 11 (27%) | 5 of 10 (50%) | 93 of 337 (28%) | 13 of 49 (27%) | 0 of 4 (0%) | 69 of 136 (51%) | 0 of 555 (0%) |
| value-only | 135 | 338 of 1571 (22%) | 87 of 228 (38%) | 35 of 76 (46%) | 17 of 619 (3%) | 5 of 69 (7%) | 3 of 15 (20%) | 8 of 12 (67%) | 104 of 359 (29%) | 18 of 58 (31%) | 0 of 2 (0%) | 61 of 133 (46%) | 0 of 527 (0%) |
| whole-peer-trust | 135 | 484 of 1854 (26%) | 85 of 237 (36%) | 34 of 73 (47%) | 59 of 507 (12%) | 21 of 78 (27%) | 7 of 14 (50%) | 7 of 11 (64%) | 128 of 515 (25%) | 43 of 205 (21%) | 1 of 2 (50%) | 99 of 212 (47%) | 0 of 207 (0%) |

Runs failing the re-worded condition 2: 0.
