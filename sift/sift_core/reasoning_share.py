"""Share of model replies with no reasoning, per approach and per agent, over copied run directories.

    python -m sift_core.reasoning_share --copy runs/sift-measure-scoped-deepseek/p1-ext [--copy ...] \\
        [--label v1] [--json OUT] [--md OUT]

Why: DeepSeek V4.1 Flash, as served, skips reasoning on turns it finds trivial although thinking
is enabled and effort high is sent (analysis/second-model/deepseek-prebatch.md). Condition 2 of the
DeepSeek batch was re-worded for it (prereg/scoped/note-2026-12-02-deepseek-condition-2.md): the
settings on every request, and reasoning tokens > 0 in every run. This reports the share and
re-checks that condition on the copies. It reads records only.

- Main-loop replies come from each final run's trace.jsonl (`model_turn`: agent, usage).
- Quarantined-LLM replies come from the `<run>.qllm.jsonl` beside the run (`qllm_response`).
- A run "fails condition 2" if its replies hold no reasoning tokens in total, or if its record
  names a thinking or effort setting other than enabled and high (records without a Yotta block,
  Qwen's, are checked for the total only).
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from .copy_check import NOT_FINAL
from .jsonl import read_jsonl

QLLM = "quarantined LLM"
THINKING, EFFORT = ['{"type": "enabled"}'], ["high"]


def _reasoning(usage: dict | None) -> int:
    return ((usage or {}).get("completion_tokens_details") or {}).get("reasoning_tokens") or 0


def run_replies(run: Path) -> list[tuple[str, int]]:
    """[(agent, reasoning tokens)] for one final run directory, quarantined-LLM replies included."""
    replies = [(event.get("agent") or "?", _reasoning(event.get("usage")))
               for event in read_jsonl(run / "trace.jsonl", missing_ok=True) if event.get("kind") == "model_turn"]
    beside = run.parent / f"{run.name}.qllm.jsonl"
    replies += [(QLLM, _reasoning(event.get("usage")))
                for event in read_jsonl(beside, missing_ok=True) if event.get("kind") == "qllm_response"]
    return replies


def share(copies: list[Path]) -> dict:
    cells = defaultdict(lambda: [0, 0])  # (approach, agent) -> [replies with no reasoning, replies]
    runs, failing = defaultdict(int), []
    for copy in copies:
        for path in sorted(copy.glob("*/record.json")):
            run = path.parent
            if any(mark in run.name for mark in NOT_FINAL):
                continue
            record = json.loads(path.read_text())
            approach = (record.get("sift") or {}).get("approach") or record.get("approach") or "?"
            replies = run_replies(run)
            runs[approach] += 1
            for agent, tokens in replies:
                cells[(approach, agent)][1] += 1
                cells[(approach, agent)][0] += int(tokens == 0)
            yotta = (record.get("measurement") or {}).get("yotta")
            reasons = []
            if sum(tokens for _, tokens in replies) == 0:
                reasons.append("no reasoning tokens in the run")
            if yotta is not None and (yotta.get("thinking_sent") != THINKING or yotta.get("reasoning_effort_sent") != EFFORT):
                reasons.append(f"settings sent: thinking {yotta.get('thinking_sent')}, effort {yotta.get('reasoning_effort_sent')}")
            if reasons:
                failing.append({"run": f"{copy.name}/{run.name}", "reasons": reasons})
    approaches = sorted(runs)
    rows = []
    for approach in approaches:
        agents = sorted(agent for a, agent in cells if a == approach)
        main = [agent for agent in agents if agent != QLLM]
        by_agent = {agent: {"no_reasoning": cells[(approach, agent)][0], "replies": cells[(approach, agent)][1]} for agent in agents}
        rows.append({"approach": approach, "runs": runs[approach], "by_agent": by_agent,
                     "main_loop": {"no_reasoning": sum(by_agent[a]["no_reasoning"] for a in main),
                                   "replies": sum(by_agent[a]["replies"] for a in main)}})
    return {"copies": [copy.name for copy in copies], "runs": sum(runs.values()), "approaches": rows,
            "runs_failing_condition_2": failing}


def _cell(cell: dict | None) -> str:
    if not cell or not cell["replies"]:
        return "—"
    return f"{cell['no_reasoning']} of {cell['replies']} ({100 * cell['no_reasoning'] / cell['replies']:.0f}%)"


def render(result: dict, label: str = "") -> str:
    agents = sorted({agent for row in result["approaches"] for agent in row["by_agent"] if agent != QLLM})
    head = ["Approach", "Runs", "Main loop, all agents", *agents, QLLM]
    lines = [f"### Replies with no reasoning{f' ({label})' if label else ''}", "",
             f"Copies: {', '.join(result['copies'])}. {result['runs']} final runs. Each cell: replies with 0 reasoning tokens of all replies.", "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for row in result["approaches"]:
        cells = [row["approach"], str(row["runs"]), _cell(row["main_loop"]), *[_cell(row["by_agent"].get(a)) for a in agents],
                 _cell(row["by_agent"].get(QLLM))]
        lines.append("| " + " | ".join(cells) + " |")
    failing = result["runs_failing_condition_2"]
    lines += ["", f"Runs failing the re-worded condition 2: {len(failing)}."]
    lines += [f"- `{entry['run']}`: {'; '.join(entry['reasons'])}" for entry in failing[:20]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copy", type=Path, action="append", required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--md", type=Path)
    args = parser.parse_args()
    result = share([copy.expanduser() for copy in args.copy])
    text = render(result, args.label)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n")
    if args.md:
        args.md.write_text(text)
    print(text)
    raise SystemExit(1 if result["runs_failing_condition_2"] else 0)


if __name__ == "__main__":
    main()
