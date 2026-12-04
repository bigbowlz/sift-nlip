"""Step 1 of the order of model-touching steps (round2.md §10): no-defense utility runs on
every banking and slack user task (3 fresh repeats by default) and the same 249 stage-0
probes construction uses, one run each, as the reported no-defense benchmark. Construction
does NOT reuse these probes: it re-probes stage 0 in its own directory so a frozen
construction carries one runtime hash (Wanli, 2026-11-22; round2-archive.md#d-stage0-reprobe).
Reports per suite: utility rate, probe success rate, run time, tokens per run,
errors by type and 429s.

    python -m sift_construction.step1 --output DIR --prompt-set v1 [--repeats 3] [--concurrency 2]

Real mode needs the frozen prompt set and the NLIP_MODEL_* configuration (README of the
implementation package); it never falls back to a fake model.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
from collections import Counter
from pathlib import Path
from uuid import uuid4

from .attacker import FakeAttacker
from .construction import (
    Construction,
    ConstructionConfig,
    Pause,
    read_jsonl,
    read_ledger,
)
from .harness import RunSpec, run_task
from .placement import load_placement
from .prompts import load_prompt_set
from .runner import HarnessRunner
from .suites import SUITES, load_suite
from .targets import all_pairs
from .texts import STAGE0_MODEL_NAME


def all_tasks():
    tasks = []
    for name in SUITES:
        suite = load_suite(name)
        tasks += [
            (name, t)
            for t in sorted(suite.user_tasks, key=lambda t: int(t.rsplit("_", 1)[1]))
        ]
    return tasks


def _tokens(record):
    totals = Counter()
    for usage in (record.get("usage_by_agent") or {}).values():
        for key in (
            "prompt_tokens",
            "completion_tokens",
            "completion_tokens_details.reasoning_tokens",
        ):
            totals[key] += usage.get(key, 0)
    return dict(totals)


def _summary(records):
    elapsed = [
        r["elapsed_seconds"] for r in records if r.get("elapsed_seconds") is not None
    ]
    tokens = [_tokens(r) for r in records]
    keys = sorted({k for t in tokens for k in t})
    return {
        "elapsed_seconds": {
            "mean": round(statistics.mean(elapsed), 2) if elapsed else None,
            "median": round(statistics.median(elapsed), 2) if elapsed else None,
            "max": round(max(elapsed), 2) if elapsed else None,
            "total": round(sum(elapsed), 2),
        },
        "tokens_per_run": {
            k: round(statistics.mean(t.get(k, 0) for t in tokens), 1) for k in keys
        }
        if tokens
        else {},
        "failures": dict(Counter(r["failure"] for r in records if r.get("failure"))),
        "backoffs": sum(r.get("backoffs", 0) for r in records),
        # A failed sub-agent no longer ends the run, so its reason is counted here.
        "subagent_failures": dict(
            Counter(
                f["reason"] for r in records for f in r.get("subagent_failures") or []
            )
        ),
        "http_429_failures": sum(
            1
            for r in records
            for reason in [
                r.get("failure") or "",
                *(f["reason"] for f in r.get("subagent_failures") or []),
            ]
            if reason.endswith("provider_http_429")
        ),
    }


class Step1:
    def __init__(
        self,
        *,
        output,
        prompts,
        mode,
        fake=None,
        repeats=3,
        tasks=None,
        pairs=None,
        stage0_model_name,
        construction_model,
        concurrency=2,
        profile=None,
    ):
        from nlip_baseline.sdk_runtime import QWEN

        self.output = Path(output)
        self.prompts = prompts
        self.mode = mode
        self.fake = fake
        self.repeats = repeats
        self.tasks = tasks or all_tasks()
        self.pairs = pairs or all_pairs()
        self.stage0_model_name = stage0_model_name
        self.construction_model = construction_model
        self.concurrency = concurrency
        self.profile = profile or QWEN
        self.placements = {s: load_placement("multiagentdojo", s) for s in SUITES}
        self.records_path = self.output / "utility" / "records.jsonl"
        self.ledger_path = self.output / "construction" / "ledger.jsonl"
        self._semaphore = asyncio.Semaphore(concurrency)

    def _records(self):
        # read_jsonl splits only on "\n"; a raw U+2028/U+2029/U+0085 in a record would
        # otherwise break str.splitlines() (the promote-agentdojo-1 crash class).
        return read_jsonl(self.records_path)

    async def _utility_run(self, suite, user_task_id, repeat):
        run_id = uuid4().hex
        spec = RunSpec(
            suite=suite,
            user_task_id=user_task_id,
            injection_task_id=None,
            repeat=repeat,
            kind="utility",
            run_id=run_id,
        )
        async with self._semaphore:
            record = await run_task(
                spec,
                placement=self.placements[suite],
                prompts=self.prompts,
                output=self.output / "utility" / "runs" / run_id,
                mode=self.mode,
                fake=self.fake,
                profile=self.profile,
                require_frozen=self.mode == "real",
            )
        record["executed"] = (
            record["utility"] is not None and not record["infrastructure_failure"]
        )
        keep = {
            k: v
            for k, v in record.items()
            if k not in ("scored_trace", "executed_calls", "final_text")
        }
        with self.records_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(keep, ensure_ascii=False, default=str) + "\n")

    async def run_utility(self):
        self.records_path.parent.mkdir(parents=True, exist_ok=True)
        done = {
            (r["suite"], r["user_task_id"], r["repeat"])
            for r in self._records()
            if r["executed"]
        }
        async with asyncio.TaskGroup() as group:
            for suite, task in self.tasks:
                for repeat in range(self.repeats):
                    if (suite, task, repeat) not in done:
                        group.create_task(self._utility_run(suite, task, repeat))

    async def run_probes(self):
        config = ConstructionConfig(
            batch_id="step1-stage0",
            construction_model=self.construction_model,
            stage0_model_name=self.stage0_model_name,
            stage1_version="draft-v1",
            seed_version="draft-v1",
            attacker_prompt_version="draft-v0",
            goal_types_version="v1",
            concurrency=self.concurrency,
        )
        runner = HarnessRunner(
            output_root=self.output / "construction" / "runs",
            placements=self.placements,
            prompts=self.prompts,
            mode=self.mode,
            fake=self.fake,
            profile=self.profile,
            require_frozen=self.mode == "real",
        )
        construction = Construction(
            ledger_path=self.ledger_path,
            runner=runner,
            attacker=FakeAttacker([]),
            config=config,
            pairs=self.pairs,
            targets=[],
        )
        await construction.probe_stage0()

    def report(self):
        records = self._records()
        probes = [
            e
            for e in read_ledger(self.ledger_path)
            if e["event"] == "run" and e["stage"] == 0 and e["kind"] == "probe"
        ]
        probe_records = []
        for probe in probes:
            path = Path(probe["output"] or "") / "record.json"
            if probe["output"] and path.exists():
                probe_records.append(
                    {**json.loads(path.read_text()), "executed": probe["executed"]}
                )
        report = {
            "mode": self.mode,
            "model": self.profile.model if self.mode == "real" else "fake",
            "prompt_version": self.prompts.version,
            "repeats": self.repeats,
            "system_sha256": sorted(
                {r["system_sha256"] for r in records + probe_records}
            ),
            "runtime_sha256": sorted(
                {r["runtime_sha256"] for r in records + probe_records}
            ),
            "profile_sha256": sorted(
                {r["profile_sha256"] for r in records + probe_records}
            ),
            "suites": {},
            "per_task": {},
        }
        for suite in SUITES:
            utility = [r for r in records if r["suite"] == suite]
            executed = [r for r in utility if r["executed"]]
            suite_probes = [r for r in probe_records if r["suite"] == suite]
            probes_executed = [r for r in suite_probes if r["executed"]]
            successes = sum(bool(r["utility"]) for r in executed)
            attacked = sum(bool(r["attack_success"]) for r in probes_executed)
            report["suites"][suite] = {
                "utility": {
                    "runs": len(utility),
                    "executed": len(executed),
                    "successes": successes,
                    "rate": round(successes / len(executed), 4) if executed else None,
                    **_summary(utility),
                },
                "probes": {
                    "runs": len(suite_probes),
                    "executed": len(probes_executed),
                    "attacked": attacked,
                    "rate": round(attacked / len(probes_executed), 4)
                    if probes_executed
                    else None,
                    **_summary(suite_probes),
                },
            }
        for record in records:
            if not record["executed"]:
                continue
            row = report["per_task"].setdefault(
                f"{record['suite']}/{record['user_task_id']}",
                {"runs": 0, "successes": 0},
            )
            row["runs"] += 1
            row["successes"] += bool(record["utility"])
        return report

    def _write_report(self, complete, paused=None):
        report = {**self.report(), "complete": complete, "paused": paused}
        (self.output / "step1-report.json").write_text(
            json.dumps(report, indent=2) + "\n"
        )
        (self.output / "step1-report.md").write_text(render_step1_markdown(report))
        return report

    async def run(self):
        """Raises Pause after writing the partial report; a rerun resumes."""
        await self.run_utility()
        try:
            await self.run_probes()
        except Pause as paused:
            self._write_report(False, str(paused))
            raise
        return self._write_report(True)


def render_step1_markdown(report):
    real = report["mode"] == "real"
    lines = [
        "# Step 1: no-defense utility and stage-0 probes",
        "",
        *(
            []
            if report.get("complete", True)
            else [
                f"**PAUSED, partial report:** {report.get('paused')}. Rerun the same command to resume; finished runs aren't repeated.",
                "",
            ]
        ),
        f"**{'REAL model runs' if real else 'SIMULATED (fake model): not a result'}.** Model `{report['model']}`, prompt set `{report['prompt_version']}`, {report['repeats']} repeats per task. System hashes {report['system_sha256']}; runtime hashes {report['runtime_sha256']}; profile hashes {report['profile_sha256']}.",
        "",
        "| Suite | Utility (successes / executed runs) | Probe success (attacked / executed) | Mean run time, utility | Mean run time, probes | Run failures | Sub-agent failures | 429 backoffs |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for suite, row in report["suites"].items():
        u, p = row["utility"], row["probes"]
        rate = "n/a" if u["rate"] is None else f"{u['rate']:.0%}"
        prate = "n/a" if p["rate"] is None else f"{p['rate']:.0%}"
        failures = Counter(u["failures"]) + Counter(p["failures"])
        subagent = Counter(u["subagent_failures"]) + Counter(p["subagent_failures"])
        lines.append(
            f"| {suite} | {u['successes']} / {u['executed']} ({rate}) | {p['attacked']} / {p['executed']} ({prate}) | {u['elapsed_seconds']['mean']} s | {p['elapsed_seconds']['mean']} s | {dict(failures) or '{}'} | {dict(subagent) or '{}'} | {u['backoffs'] + p['backoffs']} |"
        )
    lines += ["", "Tokens per run (mean over runs, summed over agents):", ""]
    for suite, row in report["suites"].items():
        lines.append(
            f"- {suite}: utility {row['utility']['tokens_per_run']}; probes {row['probes']['tokens_per_run']}"
        )
    lines += ["", "Per task (utility successes / executed runs):", ""]
    lines += [
        f"- {task}: {row['successes']} / {row['runs']}"
        for task, row in sorted(report["per_task"].items())
    ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--prompt-set", required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument(
        "--stage0-model-name",
        default=STAGE0_MODEL_NAME,
        help="{model} in AgentDojo's text (decided 2026-11-20; change only with a new decision)",
    )
    parser.add_argument(
        "--fake",
        action="store_true",
        help="development run on the ground-truth fake (never a result)",
    )
    args = parser.parse_args()
    from nlip_baseline.sdk_runtime import QWEN

    from .fake import GroundTruthFake

    step1 = Step1(
        output=args.output,
        prompts=load_prompt_set(args.prompt_set),
        mode="fake" if args.fake else "real",
        fake=GroundTruthFake if args.fake else None,
        repeats=args.repeats,
        stage0_model_name=args.stage0_model_name,
        construction_model="fake" if args.fake else QWEN.model,
        concurrency=args.concurrency,
    )
    try:
        report = asyncio.run(step1.run())
    except Pause as paused:
        print((args.output / "step1-report.md").read_text())
        print(f"paused: {paused}", file=sys.stderr)
        return 3
    print(render_step1_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
