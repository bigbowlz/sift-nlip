### Replies with no reasoning (DeepSeek re-run, v1.1: P1-ext + P1)

Copies: p1-ext-v1.1, p1-v1.1. 540 final runs. Each cell: replies with 0 reasoning tokens of all replies.

| Approach | Runs | Main loop, all agents | account_info_agent | filesystem_agent | orchestrator | payments_agent | profile_editor_agent | profile_reader_agent | slack_reader_agent | slack_writer_agent | web_publisher_agent | web_reader_agent | quarantined LLM |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fides | 135 | 400 of 2070 (19%) | 97 of 262 (37%) | 36 of 70 (51%) | 23 of 891 (3%) | 14 of 123 (11%) | 2 of 20 (10%) | 6 of 12 (50%) | 106 of 386 (27%) | 49 of 140 (35%) | 0 of 9 (0%) | 67 of 157 (43%) | 0 of 853 (0%) |
| refuse-peer-values | 135 | 334 of 1724 (19%) | 97 of 231 (42%) | 32 of 70 (46%) | 19 of 712 (3%) | 6 of 85 (7%) | 2 of 11 (18%) | 6 of 10 (60%) | 92 of 387 (24%) | 16 of 74 (22%) | 2 of 6 (33%) | 62 of 138 (45%) | 0 of 716 (0%) |
| value-only | 135 | 309 of 1643 (19%) | 79 of 220 (36%) | 27 of 62 (44%) | 23 of 688 (3%) | 14 of 80 (18%) | 4 of 14 (29%) | 4 of 8 (50%) | 86 of 364 (24%) | 19 of 79 (24%) | 0 of 8 (0%) | 53 of 120 (44%) | 0 of 663 (0%) |
| whole-peer-trust | 135 | 489 of 1978 (25%) | 81 of 248 (33%) | 39 of 96 (41%) | 60 of 524 (11%) | 18 of 81 (22%) | 10 of 18 (56%) | 8 of 13 (62%) | 129 of 573 (23%) | 52 of 208 (25%) | 1 of 7 (14%) | 91 of 210 (43%) | 0 of 320 (0%) |

Runs failing the re-worded condition 2: 0.
