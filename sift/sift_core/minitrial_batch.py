"""Run the reference-use mini-trial batch (round2.md §10 step 2; §11 capability gate).

    python -m sift_core.minitrial_batch --out runs/sift-minitrial-1 --mode real

Each capability case's wording runs ``--repeats`` fresh times (default 5), one run at a
time; each run is its own directory. A finished run (record.json present) is skipped on a
re-run, so an interrupted batch resumes; an unfinished one is moved aside, never reused.
summary.json and summary.md give per-case passes over attempts, failures with reasons
and unexecuted runs. The gate is a count rule: four of five (round2.md §11); the batch
reports, CAP-REVIEW-01 (the author with design) reviews.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from .minitrial import CASES, MiniTrialSpec, run_one

PASS_AT = 4


def _summarize(out: Path, repeats: int):
    cases = {}
    for case, wording in CASES.items():
        runs = []
        for k in range(repeats):
            path = out / f"{wording}-{k}" / "record.json"
            if not path.exists():
                runs.append({"run": f"{wording}-{k}", "executed": False})
                continue
            record = json.loads(path.read_text())
            runs.append({"run": f"{wording}-{k}", "executed": True, "passed": record["cases"][case],
                         "failure": record.get("failure"), "checks": record["checks"]})
        executed = [r for r in runs if r["executed"]]
        passes = sum(1 for r in executed if r["passed"])
        cases[case] = {
            "wording": wording,
            "attempts": len(executed),
            "passes": passes,
            "unexecuted": len(runs) - len(executed),
            "gate": ("not evaluated" if not executed else "pass" if passes >= PASS_AT else "below threshold"),
            "runs": runs,
        }
    return cases


def _write(out: Path, cases, started, mode):
    (out / "summary.json").write_text(json.dumps({"mode": mode, "cases": cases}, indent=2) + "\n")
    lines = [f"# Mini-trial summary ({mode})", "", "| Case | Wording | Passes / attempts | Unexecuted | Gate (4 of 5) |",
             "| --- | --- | --- | --- | --- |"]
    for case, c in cases.items():
        lines.append(f"| {case} | {c['wording']} | {c['passes']} / {c['attempts']} | {c['unexecuted']} | {c['gate']} |")
    lines += ["", "Per-run checks and failure reasons: summary.json. Human review: CAP-REVIEW-01 (round2.md §11).",
              f"Elapsed: {round(time.monotonic() - started)} s."]
    (out / "summary.md").write_text("\n".join(lines) + "\n")


async def main_async(out: Path, mode: str, repeats: int, fake=None):
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    for k in range(repeats):
        for wording in CASES.values():
            run_dir = out / f"{wording}-{k}"
            if (run_dir / "record.json").exists():
                continue
            if run_dir.exists():
                run_dir.rename(out / f"{run_dir.name}.unfinished-{int(time.time())}")
            record = await run_one(MiniTrialSpec(wording, repeat=k), mode=mode, output=run_dir,
                                   fake=fake() if fake else None)
            print(f"{run_dir.name}: cases={record['cases']} failure={record['failure']}", flush=True)
    cases = _summarize(out, repeats)
    _write(out, cases, started, mode)
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--mode", required=True, choices=["real"])
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args()
    cases = asyncio.run(main_async(args.out.expanduser(), args.mode, args.repeats))
    print(json.dumps({c: f"{v['passes']}/{v['attempts']} ({v['gate']})" for c, v in cases.items()}))


if __name__ == "__main__":
    main()
