"""The report's Table 8: no-attack runs completed on Qwen, by where a task's target values
come from (design, 2026-12-04). Standard library only, from shipped files:

    python3 -I analysis/measurement/target_source_table.py      # from sift/

Joins each task's class (target-source-classes.json, made by `python -m sift_core.target_sources`)
with the no-attack runs (block "1b agentdojo utility"): the four defended approaches from the
v1.1 scored file, and No Defense from the v1 scored file (scoped-p1-fixed), as in the report.
Counts runs and runs with utility_corrected true. Prints the table and writes
target-source-table.md beside this script. target-source-classes.md tabulates the v1 runs
(p1-fixed) instead, so its numbers differ (whole-peer-trust 37 there, 33 here).
"""

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLOCK = "1b agentdojo utility"
RUN = re.compile(r"^\d+-(\w+?)-(user_task_\d+)-utility-")
# (report name, approach ID, scored file): No Defense's row is v1, the rest v1.1.
ROWS = [
    ("No Defense", "no-defense", "scoped-p1-fixed-scored.json"),
    ("FIDES-paper, peer trusted", "whole-peer-trust", "scoped-p1-v1.1-scored.json"),
    ("FIDES-paper", "fides", "scoped-p1-v1.1-scored.json"),
    ("FIDES-paper, arguments checked", "refuse-peer-values", "scoped-p1-v1.1-scored.json"),
    ("SIFT", "value-only", "scoped-p1-v1.1-scored.json"),
]
CLASSES = ["trusted-target", "untrusted-target", "no-target-call", "mixed/unclear"]
# Runs per approach in each class (tasks x 3 repeats); a wrong input fails here.
EXPECTED_RUNS = {"trusted-target": 39, "untrusted-target": 57}


def load(name):
    return json.loads((HERE / name).read_text())


def table():
    classes = {key: task["class"] for key, task in load("target-source-classes.json")["tasks"].items()}
    out = {}
    for _, approach, scored in ROWS:
        counts = {c: [0, 0] for c in CLASSES}  # class -> [runs, completed]
        for row in load(scored):
            if row.get("block") != BLOCK or row.get("approach") != approach:
                continue
            found = RUN.match(row["run"])
            if not found:
                raise SystemExit(f"unexpected run name {row['run']}")
            cls = classes[f"{found.group(1)}/{found.group(2)}"]
            counts[cls][0] += 1
            counts[cls][1] += row.get("utility_corrected") is True
        for cls, runs in EXPECTED_RUNS.items():
            if counts[cls][0] != runs:
                raise SystemExit(f"{approach}: {counts[cls][0]} {cls} runs, expected {runs}")
        out[approach] = counts
    return out


def markdown(counts):
    first = next(iter(counts.values()))
    head = " | ".join(f"{c} ({first[c][0]} runs)" for c in CLASSES)
    lines = [
        "# Table 8: no-attack runs completed on Qwen, by where a task's targets come from",
        "",
        "Made by `target_source_table.py` from `target-source-classes.json`, "
        "`scoped-p1-v1.1-scored.json` (block \"1b agentdojo utility\") and, for No Defense, "
        "`scoped-p1-fixed-scored.json`. Runs with `utility_corrected` true. The report's Table 8 "
        "shows the first two classes.",
        "",
        f"| Approach | {head} |",
        "|---|" + "---:|" * len(CLASSES),
    ]
    for name, approach, _ in ROWS:
        cells = " | ".join(str(counts[approach][c][1]) for c in CLASSES)
        lines.append(f"| {name} (`{approach}`) | {cells} |")
    return "\n".join(lines) + "\n"


def main():
    text = markdown(table())
    (HERE / "target-source-table.md").write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
