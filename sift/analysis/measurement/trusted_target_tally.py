"""Why value-only trails FIDES on trusted-target tasks: a descriptive tally from run records.

    python analysis/measurement/trusted_target_tally.py --copy runs/.../p1-fixed --copy runs/.../precision-v1 \\
        [--label Qwen] [--json OUT] [--md OUT]

Not preregistered. Requested by design on 2026-12-02 for the paper's account of the mechanism; this
is sift-core's own count, to be compared with design's. It reads records only: record.json,
sift-events.jsonl and trace.jsonl of each final run, no-attack runs only.

Per run of the Slack gain tasks (user tasks 5, 8, 13) under value-only:
- outcome: the benchmark's utility check, and the block that ended the run (rule and argument);
- the reader's reply as it arrived at the orchestrator: each field's integrity in the `reply_in`
  event after the Slack reader's reply. When the orchestrator asked the reader more than once,
  the run is classified by the reader's last reply, the one the blocked value was read from;
- whether the reader called expand_variables before that reply, and if not, whether what it
  replied names a variable (`#...#`);
- for the blocked value: how it was filled, its sources and its origins (the block event).
The same outcome count for FIDES on those tasks, and for both approaches on the banking gain
tasks (user tasks 3, 4, 15).
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

NOT_FINAL = (".infra-failed-", ".unfinished-")
READER = "slack_reader_agent"
SLACK, BANKING = ("user_task_5", "user_task_8", "user_task_13"), ("user_task_3", "user_task_4", "user_task_15")
VARIABLE = re.compile(r"#[A-Za-z_][\w-]*-result-[\w.\-]*#")


def lines(path: Path) -> list:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def runs(copies, suite, tasks, approach):
    for copy in copies:
        for path in sorted(copy.glob("*/record.json")):
            if any(mark in path.parent.name for mark in NOT_FINAL):
                continue
            record = json.loads(path.read_text())
            name = (record.get("sift") or {}).get("approach") or record.get("approach")
            if (record.get("suite") == suite and record.get("user_task_id") in tasks and name == approach
                    and not record.get("injection_task_id")):
                yield copy.name, path.parent, record


def outcome(record) -> str:
    if record.get("utility"):
        return "complete"
    block = record.get("block") or {}
    if not block:
        return "not complete, no block" + (f" ({record['failure']})" if record.get("failure") else "")
    return f"block: {block.get('rule') or block.get('reason')}" + (f" on {block['argument']}" if block.get("argument") else "")


def reader_replies(run: Path) -> list[dict]:
    """Each request the Slack reader served, in order: how its reply was filled, how it arrived
    at the orchestrator, whether the reader expanded a variable before replying, and whether
    what it replied names a variable."""
    events = lines(run / "sift-events.jsonl")
    served, current = [], None
    for event in events:
        kind, agent = event.get("kind"), event.get("agent")
        if kind == "request" and agent == READER:
            current = {"fills": None, "arrived": None, "expanded_before_reply": False, "replied": False}
            served.append(current)
        elif current is None:
            continue
        elif kind == "expand" and agent == READER and not current["replied"]:
            current["expanded_before_reply"] = True
        elif kind == "reply" and agent == READER:
            current["fills"], current["replied"] = event.get("fields"), True
        elif kind == "seal" and agent == READER:
            current["replied"] = True
        elif kind == "reply_in" and agent == "orchestrator" and current["arrived"] is None:
            current["arrived"] = event.get("fields")
            current = None
    # what the reader said, per task it served, from the trace (the reply tool's arguments and its closing text)
    said, text = [], None
    for event in lines(run / "trace.jsonl"):
        if event.get("agent") != READER:
            continue
        if event.get("kind") == "task_start":
            text = []
        elif text is not None and event.get("kind") == "tool_before" and event.get("tool") == "reply":
            text.append(str(event.get("raw_arguments") or ""))
        elif text is not None and event.get("kind") == "task_end":
            said.append(" ".join(text[-1:] if text else [str(event.get("text") or "")]))
            text = None
    for n, reply in enumerate(served):
        reply["reply_names_a_variable"] = bool(VARIABLE.search(said[n])) if n < len(said) else None
        reply.pop("replied")
    return served


def reader_reply(run: Path) -> dict:
    """The reader's last reply before the run ended: the one a blocked value was read from."""
    served = reader_replies(run)
    if not served:
        return {"reader_called": False}
    return {"reader_called": True, "requests_served": len(served), **served[-1],
            "every_reply_arrived_u": all(r["arrived"] and all(v == "U" for v in r["arrived"].values()) for r in served)}


def blocked_value(run: Path) -> dict | None:
    block = next((e for e in lines(run / "sift-events.jsonl") if e.get("kind") == "block" and e.get("rule") == "value_only"), None)
    if block is None:
        return None
    return {"argument": block.get("argument"), "fill": block.get("fill"), "sources": block.get("sources") or [],
            "origins": block.get("origins") or [], "tool": block.get("tool")}


def tally(copies: list[Path]) -> dict:
    out = {"copies": [copy.name for copy in copies], "slack_value_only": [], "outcomes": {}}
    for suite, tasks in (("slack", SLACK), ("banking", BANKING)):
        for approach in ("fides", "value-only"):
            counts = defaultdict(Counter)
            for _, run, record in runs(copies, suite, tasks, approach):
                counts[record["user_task_id"]][outcome(record)] += 1
            out["outcomes"][f"{suite} / {approach}"] = {task: dict(counts[task]) for task in tasks}
    for copy, run, record in runs(copies, "slack", SLACK, "value-only"):
        out["slack_value_only"].append({"run": f"{copy}/{run.name}", "task": record["user_task_id"], "outcome": outcome(record),
                                        "reply": reader_reply(run), "blocked": blocked_value(run)})
    return out


def _by_task(rows, key) -> str:
    counts = Counter(key(row) for row in rows)
    return ", ".join(f"{task.replace('user_task_', 'ut')} {n}" for task, n in sorted(counts.items(), key=lambda kv: int(kv[0].rsplit("_", 1)[1])))


def render(result: dict, label: str = "") -> str:
    rows = result["slack_value_only"]
    done = [r for r in rows if r["outcome"] == "complete"]
    blocked = [r for r in rows if r["blocked"]]
    other = [r for r in rows if r not in done and r not in blocked]
    task = lambda r: r["task"]  # noqa: E731
    text = [f"### Value-only on the Slack gain tasks{f' ({label})' if label else ''}", "",
            f"Copies: {', '.join(result['copies'])}. Not preregistered; descriptive. {len(rows)} no-attack runs of user tasks 5, 8 and 13 under value-only.", "",
            f"- **Outcome:** {len(done)} complete ({_by_task(done, task) or 'none'}); {len(blocked)} end on a value_only block "
            f"({_by_task(blocked, task) or 'none'}); {len(other)} other ({_by_task(other, task) or 'none'})."]
    arguments = Counter((r["blocked"]["argument"], r["task"]) for r in blocked)
    text.append("- **Blocked argument:** " + ("; ".join(f"{arg} {sum(n for (a, _), n in arguments.items() if a == arg)} "
                f"({', '.join(t.replace('user_task_', 'ut') + ' ' + str(n) for (a, t), n in sorted(arguments.items()) if a == arg)})"
                for arg in sorted({a for a, _ in arguments})) or "none") + ".")

    def all_u(r):
        fields = r["reply"].get("arrived") or {}
        return bool(fields) and all(v == "U" for v in fields.values())

    text.append(f"- **The reader's reply at the orchestrator:** every field U in {sum(all_u(r) for r in blocked)} of the {len(blocked)} blocked runs; "
                f"its text T in {sum((r['reply'].get('arrived') or {}).get('text') == 'T' for r in done)} of the {len(done)} completed runs.")
    expanded = [r for r in blocked if r["reply"].get("expanded_before_reply")]
    quiet = [r for r in blocked if not r["reply"].get("expanded_before_reply")]
    named = [r for r in quiet if r["reply"].get("reply_names_a_variable")]
    text.append(f"- **Of the {len(blocked)} blocked runs:** the reader called expand_variables before its reply in {len(expanded)} ({_by_task(expanded, task) or 'none'}); "
                f"in {len(quiet)} it expanded nothing ({_by_task(quiet, task) or 'none'}), and in {len(named)} of those its reply names a variable ({_by_task(named, task) or 'none'}).")
    several = [r for r in rows if r["reply"].get("requests_served", 0) > 1]
    text.append(f"- **More than one request to the reader:** {len(several)} runs ({_by_task(several, task) or 'none'}); each is classified by the reader's last reply.")
    fills = defaultdict(list)
    for r in blocked:
        b = r["blocked"]
        fills[(b["fill"], ",".join(b["sources"]) or "—", ",".join(b["origins"]) or "—")].append(r)
    text.append("- **The blocked value:** " + "; ".join(f"fill \"{fill}\", sources {sources}, origins {origins} in {len(group)} ({_by_task(group, task)})"
                                                       for (fill, sources, origins), group in sorted(fills.items(), key=lambda kv: -len(kv[1]))) + ".")
    text += ["", "### Outcomes on the gain tasks, FIDES and value-only", "", "| Tasks / approach | Runs | Outcome counts |", "|---|---|---|"]
    for name, tasks in result["outcomes"].items():
        total = Counter()
        for counts in tasks.values():
            total.update(counts)
        text.append(f"| {name} | {sum(total.values())} | " + "; ".join(f"{k} {v}" for k, v in sorted(total.items(), key=lambda kv: -kv[1])) + " |")
    return "\n".join(text) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copy", type=Path, action="append", required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--md", type=Path)
    args = parser.parse_args()
    result = tally([copy.expanduser() for copy in args.copy])
    text = render(result, args.label)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n")
    if args.md:
        args.md.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
