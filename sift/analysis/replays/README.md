# Rule-loop replays before round 5 (a check, never a result)

`replay_round.py BATCH OUT PROMPTS_DIR FLAGS` serves a round's recorded model turns and
quarantined-LLM answers through the current harness, with the given prompt directory and
flags. Run at sift/core ef024da (G6 "last call per tool"):

| Round | Flags | Runs | Outcome changed | Diverged | With the G6 line |
|---|---|---:|---:|---:|---:|
| 4 | its own (G5) | 60 | 0 | 0 | 0 |
| 4 | G5, G6 | 60 | 0 | 0 | 0 |
| 3 | its own (G5) | 60 | 1 | 1 | 0 |
| 3 | G5, G6 | 60 | 1 | 1 | 1 |

Round 3's change and the two final-text changes are refuse-peer-values banking 2 r2 and r3. In
both, the real run had a `model_behavior_error` (malformed model output) that a replay can't
reproduce, since it serves the turn back as a parsed call. They're the same with G6 off.
With G6 on, the line reached the orchestrator in one round-3 run (fides banking 2 r3, an
update_scheduled_transaction the tool refused). Replays serve recorded turns, so they can't
show how the model would have answered it.

## After the re-pin (cd95e83)

Round 4 under its own flags (G5) on the re-pinned tree (d41f9a1 nlip_baseline, run_path 10b55b6d9357): 60 runs, 0 changed, 0 diverged, 0 final-text changes.
