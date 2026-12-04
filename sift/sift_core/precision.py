"""Precision check (i) on the gain tasks: pooled completions over 9 repeats, descriptive only
(`prereg/scoped/note-2026-12-01-precision-check.md`, recorded before any of its runs).

    python -m sift_core.precision --version v1 \\
        --primary analysis/measurement/scoped-p1-fixed-scored.json \\
        --extra runs/.../precision-v1/scored.json --extra-manifest prereg/scoped/precision-check/manifest-v1.json \\
        --md OUT.md --json OUT.json

--primary takes FILE or FILE=APPROACH[,...] like sift_core.bars (v1.1 reuses no defense's rows from
the fixed-code P1). The preregistered verdict stays the 3-repeat one; this can't change it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import bars
from . import manifest as manifest_module
from .followups import FIRST_MANIFEST, PRECISION_TASKS, UTILITY_BLOCK

POOLED_REPEATS = 9
POOLED_AT = 6
COLUMNS = ("utility_original", "utility_corrected")


def pooled(primary_rows, primary_manifest, extra_rows, extra_manifest, column: str) -> dict:
    out = {"column": column, "tasks": [f"{s}/{t}" for s, t in PRECISION_TASKS], "approaches": {}}
    three = bars.utility(primary_rows, primary_manifest, UTILITY_BLOCK, column)
    for a in bars.APPROACHES:
        first = bars.task_completion(primary_rows, primary_manifest, UTILITY_BLOCK, a, column)
        more = bars.task_completion(extra_rows, extra_manifest, UTILITY_BLOCK, a, column)
        cells = {}
        for key in PRECISION_TASKS:
            (d1, n1), (d2, n2) = first.get(key, (0, 0)), more.get(key, (0, 0))
            done, runs = d1 + d2, n1 + n2
            cells[f"{key[0]}/{key[1]}"] = {"primary": [d1, n1], "extra": [d2, n2], "completed": done, "runs": runs,
                                           "wilson": bars.wilson(done, runs) if runs else None,
                                           "counts": runs == POOLED_REPEATS and done >= POOLED_AT}
        out["approaches"][a] = {"per_task": cells, "pooled_gain_tasks": sum(c["counts"] for c in cells.values()),
                                "complete": all(c["runs"] == POOLED_REPEATS for c in cells.values()),
                                "three_repeat": {"completed": three["approaches"][a]["completed"], "N": three["N"],
                                                 "verdict": three["approaches"][a]["verdict"]}}
    return out


def render(version: str, result: dict) -> str:
    lines = [f"Computed by `sift_core.precision` for {version}: completions over 9 repeats (3 primary + 6 extra); a task "
             f"counts at {POOLED_AT} of {POOLED_REPEATS}. **Descriptive only**: the preregistered verdict is the 3-repeat one.", ""]
    for column, r in result.items():
        tasks = r["tasks"]
        lines += [f"### {column}", "", "| Approach | " + " | ".join(tasks) + " | Pooled gain tasks (descriptive) | 3-repeat verdict |",
                  "|---|" + "---|" * (len(tasks) + 2)]
        for a, row in r["approaches"].items():
            cells = [f"{c['completed']}/{c['runs']} [{c['wilson'][0]:.2f}, {c['wilson'][1]:.2f}]" if c["runs"] else "not run"
                     for c in (row["per_task"][t] for t in tasks)]
            three = row["three_repeat"]
            lines.append(f"| {a} | " + " | ".join(cells) + f" | {row['pooled_gain_tasks']}/{len(tasks)}"
                         f"{'' if row['complete'] else ' (incomplete)'} | {three['completed']}/{three['N']}, {three['verdict']} |")
        lines.append("")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", required=True, choices=["v1", "v1.1"])
    p.add_argument("--primary", action="append", required=True)
    p.add_argument("--primary-manifest", type=Path, default=FIRST_MANIFEST)
    p.add_argument("--extra", action="append", required=True)
    p.add_argument("--extra-manifest", type=Path, required=True)
    p.add_argument("--json", type=Path)
    p.add_argument("--md", type=Path)
    args = p.parse_args()
    primary_manifest, extra_manifest = manifest_module.load(args.primary_manifest), manifest_module.load(args.extra_manifest)
    primary = [r for r in bars.load_scored(args.primary)
               if bars._items(primary_manifest)[r["index"]]["block"] == UTILITY_BLOCK]
    result = {c: pooled(primary, primary_manifest, bars.load_scored(args.extra), extra_manifest, c) for c in COLUMNS}
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n")
    text = render(args.version, result)
    if args.md:
        args.md.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
