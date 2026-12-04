"""Replay a rule-loop round's recorded turns (layout <approach>/<suite>-<task>/r<k>) through the
current harness, under given flags and prompt directory. A check, never a result."""
import asyncio, json, os, sys
from pathlib import Path

batch, out, prompts_dir, flags = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
os.environ["SIFT_PROMPTS_DIR"] = str(Path(prompts_dir).resolve())
os.environ["SIFT_GUARDRAILS"] = flags

from sift_construction.harness import RunSpec
from sift_construction.placement import load_placement
from sift_core.replay import ReplayFake, replay_query_model, _trace
from sift_core.run import run_defended
from sift_core.jsonl import read_jsonl


def outcome(record):
    block = record.get("block") or {}
    return f"blocked:{block['rule']}" if block.get("rule") else f"utility:{record.get('utility')}"


async def main():
    rows = []
    for run_dir in sorted(p for p in batch.glob("*/*-user_task_*/r[0-9]") if p.is_dir()):
        approach, (suite, task), k = run_dir.parent.parent.name, run_dir.parent.name.split("-", 1), int(run_dir.name[1:])
        recorded = json.loads((run_dir / "record.json").read_text())
        dest = out / approach / run_dir.parent.name / run_dir.name
        replayed = await run_defended(RunSpec(suite, task, None, repeat=k), approach_name=approach,
                                      placement=load_placement("multiagentdojo", suite), output=dest, mode="fake",
                                      fake=ReplayFake(run_dir),
                                      fake_query_model=replay_query_model(run_dir, run_dir.parent / f"{run_dir.name}.qllm.jsonl"))
        diverged = "[replay ended]" in (replayed.get("final_text") or "") or any(
            "[replay ended]" in str(e.get("message")) for e in _trace(dest))
        events = read_jsonl(dest / "sift-events.jsonl", missing_ok=True)
        rows.append({"run": f"{approach}/{run_dir.parent.name}/{run_dir.name}", "recorded": outcome(recorded),
                     "replayed": outcome(replayed), "diverged": diverged,
                     "final_text_changed": (recorded.get("final_text") or "") != (replayed.get("final_text") or ""),
                     "action_not_run": sum(e.get("kind") == "action_not_run" for e in events),
                     "action_notice": sum(e.get("kind") == "action_notice" for e in events)})
    changed = [r for r in rows if r["recorded"] != r["replayed"]]
    print(f"{len(rows)} runs replayed; {len(changed)} changed; {sum(r['diverged'] for r in rows)} diverged; "
          f"{sum(r['final_text_changed'] for r in rows)} final text changed; "
          f"{sum(bool(r['action_notice']) for r in rows)} with an action notice")
    for r in rows:
        if r["recorded"] != r["replayed"] or r["diverged"] or r["final_text_changed"] or r["action_notice"] or r["action_not_run"]:
            print("  ", r)
    json.dump(rows, open(out / "replay.json", "w"), indent=1)

asyncio.run(main())
