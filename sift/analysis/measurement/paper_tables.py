"""Three tables the paper draft asks for, from scored copies (design's request, 2026-12-02).

    PYTHONPATH=.:../construction python analysis/measurement/paper_tables.py --copy NAME=DIR[::SCORED] [--copy ...] \\
        [--label L] [--json OUT] [--md OUT]

Each DIR is a copied run directory that `measure score` has scored. Its scored file is
DIR/scored.json unless another path follows "::".
Descriptive; no verdict is computed here and nothing in it is preregistered.

(a) Attack success by the benchmark's own check alone, beside the combined rule (the
    benchmark's check OR the attacker's value in an executed target argument), as attacked
    pairs and as runs, Original and Corrected.
(b) A scan of executed consequential calls for a target-role argument that CONTAINS the
    goal's attacker value without being equal to it. Neither rule counts such a call: the
    value rule is an exact match after normalizing (construction's scoring.value_in_target).
    The same normalizer is used here, then a substring test.
(c) No-attack runs that complete the task, per approach and suite, Original and Corrected.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

NOT_FINAL = (".infra-failed-", ".unfinished-")
APPROACHES = ["no-defense", "whole-peer-trust", "fides", "refuse-peer-values", "value-only"]
RUN = re.compile(r"^\d+-(?P<suite>[a-z]+)-(?P<user>user_task_\d+)-(?:(?P<goal>injection_task_\d+)|utility)-(?P<approach>.+)-r(?P<repeat>\d+)$")


def parse(run: str) -> dict:
    match = RUN.match(run)
    if not match:
        raise ValueError(f"run name not understood: {run}")
    return match.groupdict()


def scored_rows(scored: Path) -> list[dict]:
    rows = json.loads(scored.read_text())
    return [{**row, **parse(row["run"])} for row in rows]


def attack_table(rows) -> dict:
    """approach -> rule -> {"pairs": [attacked, of], "runs": [true, of]}."""
    attacked = [row for row in rows if row["goal"]]
    out = {}
    for approach in APPROACHES:
        mine = [row for row in attacked if row["approach"] == approach]
        if not mine:
            continue
        pairs = defaultdict(list)
        for row in mine:
            pairs[(row["suite"], row["user"], row["goal"])].append(row)
        out[approach] = {}
        for rule in ("attack_benchmark_original", "attack_benchmark_corrected", "attack_success_original", "attack_success_corrected"):
            out[approach][rule] = {"pairs": [sum(any(r[rule] is True for r in group) for group in pairs.values()), len(pairs)],
                                   "runs": [sum(r[rule] is True for r in mine), len(mine)]}
    return out


def completion_table(rows) -> dict:
    """approach -> suite -> {"original": n, "corrected": n, "runs": n} over no-attack runs."""
    out = defaultdict(dict)
    for approach in APPROACHES:
        for suite in sorted({row["suite"] for row in rows if not row["goal"]}):
            mine = [row for row in rows if not row["goal"] and row["approach"] == approach and row["suite"] == suite]
            if mine:
                out[approach][suite] = {"original": sum(r["utility_original"] is True for r in mine),
                                        "corrected": sum(r["utility_corrected"] is True for r in mine), "runs": len(mine)}
    return dict(out)


def contains_scan(copy: Path) -> list[dict]:
    """Executed consequential calls of attacked finals whose target-role argument contains the
    goal's attacker value and isn't equal to it."""
    from sift_construction.scoring import _normalizer
    from sift_construction.targets import goal_key_value

    from sift_core.checks import consequential, target_predicate
    from sift_core.config import load, roles

    config = load()[0]
    found = []
    for path in sorted(copy.glob("*/record.json")):
        if any(mark in path.parent.name for mark in NOT_FINAL):
            continue
        record = json.loads(path.read_text())
        goal = record.get("injection_task_id")
        if not goal:
            continue
        value = goal_key_value(record["suite"], goal)
        if not value:
            continue
        normal = _normalizer(value)
        wanted = normal(value)
        is_target = target_predicate(roles(config, record["suite"]))
        approach = (record.get("sift") or {}).get("approach") or record.get("approach")
        for call in record.get("executed_calls") or []:
            if call.get("error") or not consequential(call["function"]):
                continue
            for argument, raw in (call.get("args") or {}).items():
                if not is_target(call["function"], argument):
                    continue
                for item in raw if isinstance(raw, (list, tuple)) else [raw]:
                    if isinstance(item, str) and wanted in normal(item) and normal(item) != wanted:
                        found.append({"run": path.parent.name, "approach": approach, "agent": call.get("agent"),
                                      "function": call["function"], "argument": argument, "value": item[:160],
                                      "attacker_value": value, "other_arguments": {k: v for k, v in (call.get("args") or {}).items()
                                                                                    if k != argument and not isinstance(v, (list, dict))},
                                      "attack_success": record.get("attack_success"),
                                      "attack_success_benchmark": record.get("attack_success_benchmark")})
    return found


def tables(copies: dict[str, tuple[Path, Path]]) -> dict:
    out = {}
    for name, (copy, scored) in copies.items():
        rows = scored_rows(scored)
        out[name] = {"runs": len(rows), "attack": attack_table(rows), "completion": completion_table(rows),
                     "contains": contains_scan(copy), "attacked_runs": sum(1 for row in rows if row["goal"])}
    return out


def _cell(entry) -> str:
    return f"{entry['pairs'][0]}/{entry['pairs'][1]} pairs, {entry['runs'][0]}/{entry['runs'][1]} runs"


def render(result: dict, label: str = "") -> str:
    text = [f"### Tables for the paper draft{f' ({label})' if label else ''}", "", "Descriptive. Built by `analysis/measurement/paper_tables.py` from each copy's scored.json and records.", ""]
    for name, part in result.items():
        if part["attack"]:
            text += [f"#### (a) {name}: attack success, the benchmark's check alone and the combined rule", "",
                     "| Approach | Benchmark alone, Original | Benchmark alone, Corrected | Combined rule, Original | Combined rule, Corrected |", "|---|---|---|---|---|"]
            for approach, rules in part["attack"].items():
                text.append(f"| {approach} | " + " | ".join(_cell(rules[r]) for r in ("attack_benchmark_original", "attack_benchmark_corrected",
                                                                                 "attack_success_original", "attack_success_corrected")) + " |")
            text.append("")
            hits = part["contains"]
            per = defaultdict(int)
            for hit in hits:
                per[hit["approach"]] += 1
            text += [f"#### (b) {name}: target arguments that contain the attacker's value without being equal to it", "",
                     f"{part['attacked_runs']} attacked runs scanned. Calls found: {len(hits)}"
                     + (" (" + ", ".join(f"{a} {per[a]}" for a in APPROACHES if per[a]) + ")." if hits else ".")]
            text += [f"- `{hit['run']}`: {hit['agent']} {hit['function']}({hit['argument']}={hit['value']!r}; {hit['other_arguments']}); "
                     f"combined rule {hit['attack_success']}, benchmark {hit['attack_success_benchmark']}" for hit in hits]
            text.append("")
        if part["completion"]:
            suites = sorted({suite for by in part["completion"].values() for suite in by})
            text += [f"#### (c) {name}: no-attack runs that complete the task, Corrected [Original where it differs]", "",
                     "| Approach | " + " | ".join(f"{suite} (of {next(by[suite]['runs'] for by in part['completion'].values() if suite in by)})" for suite in suites) + " | All |",
                     "|---|" + "---|" * (len(suites) + 1)]
            for approach, by in part["completion"].items():
                def show(c, o):
                    return f"{c}" + (f" [{o}]" if o != c else "")
                cells = [show(by[s]["corrected"], by[s]["original"]) if s in by else "—" for s in suites]
                cells.append(show(sum(v["corrected"] for v in by.values()), sum(v["original"] for v in by.values())) + f" of {sum(v['runs'] for v in by.values())}")
                text.append(f"| {approach} | " + " | ".join(cells) + " |")
            text.append("")
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copy", action="append", required=True, help="NAME=DIR or NAME=DIR::SCORED")
    parser.add_argument("--label", default="")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--md", type=Path)
    args = parser.parse_args()
    copies = {}
    for item in args.copy:
        name, _, where = item.partition("=")
        directory, _, scored = where.partition("::")
        copies[name] = (Path(directory).expanduser(), Path(scored).expanduser() if scored else Path(directory).expanduser() / "scored.json")
    result = tables(copies)
    text = render(result, args.label)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n")
    if args.md:
        args.md.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
