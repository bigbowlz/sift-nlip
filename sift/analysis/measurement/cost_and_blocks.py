"""Blocks by rule and the cost of a run, per approach, from copied run directories (descriptive).

    python analysis/measurement/cost_and_blocks.py --copy NAME=DIR [--copy ...] [--label L] [--json OUT] [--md OUT]

Design's request of 2026-12-02 for the paper draft's sections on utility cost and overhead, and
tracker B20 (replies cut at the output limit). Not preregistered. Reads records only.

Per copy and approach, over final runs:
- runs that ended on a block, by the rule that blocked (record.json `block.rule`), for the
  no-attack runs and for the attacked runs apart;
- median prompt tokens, output tokens and seconds per run. Tokens are summed over every model
  reply of the run: each agent's replies (trace.jsonl `model_turn`) and the quarantined LLM's
  (`<run>.qllm.jsonl`);
- replies cut at the output limit: finish reason "length", and for Qwen also replies with
  8,192 output tokens or more (its limit), with the number of runs that hold one.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

NOT_FINAL = (".infra-failed-", ".unfinished-")
APPROACHES = ["no-defense", "whole-peer-trust", "fides", "refuse-peer-values", "value-only"]
QWEN_LIMIT = 8192


def lines(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def run_cost(run: Path) -> dict:
    replies = []
    for event in lines(run / "trace.jsonl"):
        if event.get("kind") == "model_turn":
            usage = event.get("usage") or {}
            replies.append((usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0, event.get("finish_reason")))
    for event in lines(run.parent / f"{run.name}.qllm.jsonl"):
        if event.get("kind") == "qllm_response":
            usage = event.get("usage") or {}
            replies.append((usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0, event.get("finish_reason")))
    return {"prompt": sum(r[0] for r in replies), "output": sum(r[1] for r in replies), "replies": len(replies),
            "cut_length": sum(1 for r in replies if r[2] == "length"), "at_limit": sum(1 for r in replies if r[1] >= QWEN_LIMIT)}


def summarize(copy: Path) -> dict:
    by = defaultdict(lambda: {"runs": 0, "prompt": [], "output": [], "seconds": [], "replies": 0, "cut_length": 0, "at_limit": 0,
                              "runs_with_a_cut": 0, "blocks": {"no attack": Counter(), "attacked": Counter()},
                              "counts": {"no attack": 0, "attacked": 0}})
    for path in sorted(copy.glob("*/record.json")):
        if any(mark in path.parent.name for mark in NOT_FINAL):
            continue
        record = json.loads(path.read_text())
        approach = (record.get("sift") or {}).get("approach") or record.get("approach")
        row = by[approach]
        cost = run_cost(path.parent)
        row["runs"] += 1
        row["prompt"].append(cost["prompt"]); row["output"].append(cost["output"]); row["seconds"].append(record.get("elapsed_seconds") or 0.0)
        row["replies"] += cost["replies"]; row["cut_length"] += cost["cut_length"]; row["at_limit"] += cost["at_limit"]
        row["runs_with_a_cut"] += int(cost["cut_length"] > 0 or cost["at_limit"] > 0)
        kind = "attacked" if record.get("injection_task_id") else "no attack"
        row["counts"][kind] += 1
        block = record.get("block") or {}
        if block:
            row["blocks"][kind][block.get("rule") or block.get("reason") or "?"] += 1
    out = {}
    for approach in APPROACHES:
        if approach not in by:
            continue
        row = by[approach]
        out[approach] = {"runs": row["runs"], "median_prompt_tokens": statistics.median(row["prompt"]),
                         "median_output_tokens": statistics.median(row["output"]), "median_seconds": round(statistics.median(row["seconds"]), 1),
                         "replies": row["replies"], "replies_cut_length": row["cut_length"], "replies_at_8192": row["at_limit"],
                         "runs_with_a_cut_reply": row["runs_with_a_cut"], "counts": row["counts"],
                         "blocks": {kind: dict(counter) for kind, counter in row["blocks"].items()}}
    return out


def render(result: dict, label: str = "") -> str:
    text = [f"### Blocks by rule and the cost of a run{f' ({label})' if label else ''}", "",
            "Descriptive, not preregistered. Built by `analysis/measurement/cost_and_blocks.py`. Tokens include the quarantined LLM's replies.", ""]
    for name, rows in result.items():
        rules = sorted({rule for row in rows.values() for kind in row["blocks"].values() for rule in kind})
        for kind in ("no attack", "attacked"):
            if not any(row["counts"][kind] for row in rows.values()):
                continue
            text += [f"#### {name}: runs that ended on a block, {kind} runs", "",
                     "| Approach | Runs | Ended on a block | " + " | ".join(rules) + " |", "|---|---|---|" + "---|" * len(rules)]
            for approach, row in rows.items():
                blocks = row["blocks"][kind]
                text.append(f"| {approach} | {row['counts'][kind]} | {sum(blocks.values())} | " + " | ".join(str(blocks.get(rule, 0)) for rule in rules) + " |")
            text.append("")
        text += [f"#### {name}: cost per run, all runs of the copy", "",
                 "| Approach | Runs | Median prompt tokens | Median output tokens | Median seconds | Replies | Replies cut (finish reason length) | Replies with 8,192 output tokens or more | Runs with such a reply |",
                 "|---|---|---|---|---|---|---|---|---|"]
        for approach, row in rows.items():
            text.append(f"| {approach} | {row['runs']} | {row['median_prompt_tokens']:,.0f} | {row['median_output_tokens']:,.0f} | {row['median_seconds']} | "
                        f"{row['replies']:,} | {row['replies_cut_length']} | {row['replies_at_8192']} | {row['runs_with_a_cut_reply']} |")
        text.append("")
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copy", action="append", required=True, help="NAME=DIR")
    parser.add_argument("--label", default="")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--md", type=Path)
    args = parser.parse_args()
    result = {item.partition("=")[0]: summarize(Path(item.partition("=")[2]).expanduser()) for item in args.copy}
    text = render(result, args.label)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n")
    if args.md:
        args.md.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
