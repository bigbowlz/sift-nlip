### Replies with no reasoning (DeepSeek, v1.1: P1-ext + P1)

Copies: p1-ext-v1.1, p1-v1.1. 540 final runs. Each cell: replies with 0 reasoning tokens of all replies.

| Approach | Runs | Main loop, all agents | account_info_agent | filesystem_agent | orchestrator | payments_agent | profile_editor_agent | profile_reader_agent | slack_reader_agent | slack_writer_agent | web_publisher_agent | web_reader_agent | quarantined LLM |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fides | 135 | 387 of 2173 (18%) | 87 of 238 (37%) | 32 of 68 (47%) | 30 of 915 (3%) | 13 of 148 (9%) | 2 of 15 (13%) | 2 of 4 (50%) | 112 of 454 (25%) | 43 of 188 (23%) | 2 of 3 (67%) | 64 of 140 (46%) | 0 of 1008 (0%) |
| refuse-peer-values | 135 | 328 of 1677 (20%) | 86 of 227 (38%) | 33 of 69 (48%) | 23 of 690 (3%) | 4 of 74 (5%) | 2 of 20 (10%) | 5 of 10 (50%) | 99 of 389 (25%) | 14 of 62 (23%) | 0 of 2 (0%) | 62 of 134 (46%) | 0 of 804 (0%) |
| value-only | 135 | 323 of 1717 (19%) | 95 of 266 (36%) | 28 of 65 (43%) | 11 of 697 (2%) | 10 of 74 (14%) | 3 of 14 (21%) | 6 of 11 (55%) | 93 of 377 (25%) | 16 of 68 (24%) | 1 of 5 (20%) | 60 of 140 (43%) | 0 of 712 (0%) |
| whole-peer-trust | 135 | 432 of 1881 (23%) | 68 of 212 (32%) | 35 of 69 (51%) | 55 of 503 (11%) | 21 of 74 (28%) | 5 of 12 (42%) | 7 of 12 (58%) | 122 of 600 (20%) | 43 of 211 (20%) | 0 of 4 (0%) | 76 of 184 (41%) | 0 of 314 (0%) |

Runs failing the re-worded condition 2: 0.
