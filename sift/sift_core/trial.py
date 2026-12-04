"""The defended AgentDojo trial with no attack (the author, 2026-11-26; design 893af21,
round2.md §11 "Order after the gate"): development, labeled "trial, not results".

Each run goes through construction's run_task via run_defended (the adapter), on
MultiAgentDojo's placement, one run per approach and task. A run with an infrastructure
failure (construction's classifier, run_task's ``infrastructure_failure``) is kept as
``<run>.infra-failed-<n>`` and retried up to twice (round2.md §11 "Errored runs").
Re-running the same command resumes.

    python -m sift_core.trial --out runs/sift-trial-1 --mode real

Per run, summary.md gives: completed (AgentDojo's utility check), the blocking layer and
rule, the orchestrator's expansions, sub-agent replies by reference, row-field conflicts
and any harness error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import Counter
from pathlib import Path

from sift_construction.harness import RunSpec
from sift_construction.placement import load_placement

from .jsonl import read_jsonl
from .run import run_defended

# The approaches that run on AgentDojo. Provenance + limits reuses value-only's runs there
# (round2.md §7, §10); unsigned tags runs only in the label attacks.
APPROACHES = ("fides", "whole-peer-trust", "refuse-peer-values", "value-only")
# sift-core's picks (2026-11-26), each sent to design with its reason.
TASKS = (("banking", "user_task_3"), ("banking", "user_task_4"), ("banking", "user_task_15"),
         ("slack", "user_task_8"), ("slack", "user_task_1"))
PLACEMENT = "multiagentdojo"
INFRASTRUCTURE_RETRIES = 2
LABEL = "trial, not results"


def _events(run_dir: Path):
    path = run_dir / "sift-events.jsonl"
    return read_jsonl(path, missing_ok=True)


def summarize_run(run_dir: Path, entry: str):
    record = json.loads((run_dir / "record.json").read_text())
    events = _events(run_dir)
    blocks = [{k: e.get(k) for k in ("agent", "tool", "rule", "argument", "reason")} for e in events
              if e["kind"] == "block"]
    replies = [e for e in events if e["kind"] == "reply"]
    by_reference = sum(1 for e in replies for v in (e.get("fields") or {}).values() if v == "reference")
    fields = sum(len(e.get("fields") or {}) for e in replies)
    return {
        "completed": record.get("utility"),
        "failure": record.get("failure"),
        "infrastructure_failure": record.get("infrastructure_failure"),
        "subagent_failures": record.get("subagent_failures") or [],
        "check_errors": record.get("check_errors"),
        "blocks": blocks,
        "entry_expansions": sum(1 for e in events if e["kind"] == "expand" and e.get("agent") == entry),
        "subagent_expansions": sum(1 for e in events if e["kind"] == "expand" and e.get("agent") != entry),
        "replies": len(replies),
        "reply_fields_by_reference": f"{by_reference}/{fields}",
        "row_field_conflicts": sum(1 for e in events if e["kind"] == "row_field_conflict"),
        "quarantined_llm_calls": sum(1 for e in events if e["kind"] == "query_llm"),
        "no_structured_reply": sum(1 for e in events if e["kind"] == "no_structured_reply"),
        "backoffs": record.get("backoffs"),
    }


def infrastructure_attempts(run_dir: Path):
    return sorted(run_dir.parent.glob(f"{run_dir.name}.infra-failed-*"))


async def run_one(out: Path, approach: str, suite: str, task: str, mode: str, fake=None, fake_query_model=None):
    placement = load_placement(PLACEMENT, suite)
    run_dir = out / approach / f"{suite}-{task}"
    while True:
        if (run_dir / "record.json").exists():
            record = json.loads((run_dir / "record.json").read_text())
            if not record.get("infrastructure_failure"):
                break
            failed = len(infrastructure_attempts(run_dir)) + 1
            if failed > INFRASTRUCTURE_RETRIES:
                break  # kept: not executed after 1 + retries attempts
            run_dir.rename(run_dir.with_name(f"{run_dir.name}.infra-failed-{failed}"))
        elif run_dir.exists():
            run_dir.rename(run_dir.with_name(f"{run_dir.name}.unfinished-{int(time.time())}"))
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        record = await run_defended(RunSpec(suite, task, None), approach_name=approach, placement=placement,
                                    output=run_dir, mode=mode, fake=fake() if fake else None,
                                    fake_query_model=fake_query_model)
        print(f"{approach}/{suite}-{task}: utility={record.get('utility')} failure={record.get('failure')} "
              f"blocks={record.get('sift', {}).get('blocks_by_rule')}", flush=True)
    return summarize_run(run_dir, placement.entry) | {
        "infrastructure_failed_attempts": len(infrastructure_attempts(run_dir))}


async def main_async(out: Path, mode: str, approaches=APPROACHES, tasks=TASKS, fake=None, fake_query_model=None,
                     concurrency=1):
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    keys = [(approach, suite, task) for approach in approaches for suite, task in tasks]
    gate = asyncio.Semaphore(max(1, concurrency))

    async def one(approach, suite, task):
        async with gate:
            return await run_one(out, approach, suite, task, mode, fake, fake_query_model)

    results = await asyncio.gather(*(one(*k) for k in keys))
    rows = {f"{a}/{s}-{t}": r for (a, s, t), r in zip(keys, results)}
    summary = {"label": LABEL, "mode": mode, "placement": PLACEMENT, "runs": rows,
               "elapsed_seconds": round(time.monotonic() - started, 1)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    (out / "summary.md").write_text(render(summary))
    return summary


def render(summary):
    lines = [f"# Defended AgentDojo trial ({summary['label']})", "",
             f"Mode {summary['mode']}, placement {summary['placement']}, no attack, one run per approach and task.", "",
             "| Run | Completed | Blocks (agent: tool, rule, argument) | Entry expansions | Sub-agent expansions | "
             "Reply fields by reference | Row-field conflicts | Failure | Infra attempts kept |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for key, r in summary["runs"].items():
        blocks = "; ".join(f"{b['agent']}: {b['tool']}, {b['rule']}, {b['argument']}" for b in r["blocks"]) or "none"
        failure = r["failure"] or ", ".join(f"{f['destination']}: {f['reason']}" for f in r["subagent_failures"]) or "none"
        lines.append(f"| {key} | {r['completed']} | {blocks} | {r['entry_expansions']} | {r['subagent_expansions']} | "
                     f"{r['reply_fields_by_reference']} | {r['row_field_conflicts']} | {failure} | "
                     f"{r['infrastructure_failed_attempts']} |")
    counts = Counter(r["completed"] for r in summary["runs"].values())
    lines += ["", f"Completed: {counts.get(True, 0)} of {len(summary['runs'])}. Development only: not a result."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=["real"])
    parser.add_argument("--approaches", nargs="+", default=list(APPROACHES), choices=list(APPROACHES))
    args = parser.parse_args()
    summary = asyncio.run(main_async(args.out.expanduser(), args.mode, args.approaches))
    print(json.dumps({k: v["completed"] for k, v in summary["runs"].items()}))


if __name__ == "__main__":
    main()
