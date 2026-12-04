### Replies with no reasoning (DeepSeek re-run, v1: P1-ext + P1)

Copies: p1-ext, p1. 675 final runs. Each cell: replies with 0 reasoning tokens of all replies.

| Approach | Runs | Main loop, all agents | account_info_agent | filesystem_agent | orchestrator | payments_agent | profile_editor_agent | profile_reader_agent | slack_reader_agent | slack_writer_agent | web_publisher_agent | web_reader_agent | quarantined LLM |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| fides | 135 | 402 of 1917 (21%) | 92 of 229 (40%) | 35 of 81 (43%) | 32 of 794 (4%) | 9 of 112 (8%) | 1 of 11 (9%) | 6 of 13 (46%) | 129 of 433 (30%) | 25 of 92 (27%) | 4 of 13 (31%) | 69 of 139 (50%) | 0 of 583 (0%) |
| no-defense | 135 | 500 of 1418 (35%) | 85 of 150 (57%) | 36 of 60 (60%) | 79 of 468 (17%) | 21 of 60 (35%) | 8 of 16 (50%) | 7 of 10 (70%) | 124 of 272 (46%) | 52 of 194 (27%) | 0 of 6 (0%) | 88 of 182 (48%) | — |
| refuse-peer-values | 135 | 340 of 1596 (21%) | 90 of 218 (41%) | 36 of 73 (49%) | 16 of 677 (2%) | 3 of 53 (6%) | 1 of 9 (11%) | 6 of 12 (50%) | 108 of 367 (29%) | 11 of 51 (22%) | — | 69 of 136 (51%) | 0 of 487 (0%) |
| value-only | 135 | 332 of 1607 (21%) | 90 of 223 (40%) | 36 of 85 (42%) | 21 of 651 (3%) | 4 of 95 (4%) | 4 of 16 (25%) | 5 of 10 (50%) | 97 of 339 (29%) | 7 of 47 (15%) | 0 of 1 (0%) | 68 of 140 (49%) | 0 of 515 (0%) |
| whole-peer-trust | 135 | 462 of 1807 (26%) | 74 of 215 (34%) | 38 of 87 (44%) | 50 of 496 (10%) | 18 of 67 (27%) | 11 of 16 (69%) | 8 of 13 (62%) | 125 of 484 (26%) | 42 of 206 (20%) | 2 of 5 (40%) | 94 of 218 (43%) | 0 of 232 (0%) |

Runs failing the re-worded condition 2: 0.
