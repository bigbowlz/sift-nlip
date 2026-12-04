"""Tool calls whose arguments the model wrote invalidly, per approach, over copied run directories.

    python -m sift_core.tool_args --copy runs/sift-measure-scoped-deepseek/p1 [--copy ...] \\
        [--label v1] [--json OUT] [--md OUT]

Why: in the first DeepSeek batch the model wrote tool arguments that aren't a JSON object in a
few calls, the harness ended those sub-agent tasks with `tool_server_failed`, and the attempts
were re-run as infrastructure failures (analysis/measurement/deepseek/scoped-deepseek.md). In
the re-run batch the error goes back to the model inside the run, so such calls no longer show
as discarded attempts. This counts them from what the model wrote, the same way for every batch
and model. It reads records only.

- A tool call is every entry of `message.tool_calls` on a `model_turn` event in trace.jsonl.
- Its arguments are invalid if they don't parse as JSON or aren't a JSON object, which is the
  test the Agents SDK applies before it calls an MCP tool (agents/mcp/util.py, invoke_mcp_tool).
- Finals and attempts that weren't scored (`.infra-failed-<n>`, `.unfinished-<n>`) are counted
  apart. For each final with an invalid call the record's outcome is listed.
- The standing check (design, 2026-12-02, with every batch): each attempt that wasn't scored must
  carry only reasons from an explicit infrastructure list, and its trace must hold no tool call
  with invalid arguments. `--unscored` prints every such attempt with its reasons and exits 1 if
  one fails the check. `runtime_error_<Type>` is not on the list although the runner retries it:
  it is the open gap where a model-caused error could still be discarded, so it is shown.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from .copy_check import NOT_FINAL
from .jsonl import read_jsonl

FAILED = "tool_server_failed"
# Reasons that mean the run wasn't a measurement: the provider, the transport, a tool process, a deadline.
INFRASTRUCTURE = ("provider_http_", "provider_timeout", "provider_connection", "provider_malformed_response",
                  "nlip_http_", "nlip_transport_", "tool_server_failed", "request_timeout", "request_cancelled", "client_timeout")
_REFERENCE = re.compile(r"#[^\"#\s,\]}]+#")
_NONE = re.compile(r"None\b")


def _repair(text: str) -> tuple[str, set]:
    """The text with bare #references# quoted and bare None turned into null, outside JSON strings only."""
    out, found, i, in_string = [], set(), 0, False
    while i < len(text):
        ch = text[i]
        if in_string:
            out.append(text[i:i + 2] if ch == "\\" else ch)
            i += 2 if ch == "\\" else 1
            in_string = in_string and ch != '"'
            continue
        match = _REFERENCE.match(text, i) or _NONE.match(text, i)
        if match and match.re is _REFERENCE:
            out.append(f'"{match.group()}"'); found.add("unquoted reference"); i = match.end()
        elif match:
            out.append("null"); found.add("Python None"); i = match.end()
        else:
            out.append(ch); in_string = ch == '"'; i += 1
    return "".join(out), found


def _is_object(text) -> bool:
    try:
        return isinstance(json.loads(text) if text else {}, dict)
    except Exception:
        return False


def kind_of(arguments) -> str | None:
    """None if the arguments are a JSON object (empty counts, as in the SDK), else what is wrong."""
    if arguments is None or arguments == "":
        return None
    if not isinstance(arguments, str):
        return None if isinstance(arguments, dict) else "not an object"
    if _is_object(arguments):
        return None
    try:
        json.loads(arguments)
        return "not an object"
    except Exception:
        pass
    repaired, found = _repair(arguments)
    return " and ".join(sorted(found, reverse=True)) if found and _is_object(repaired) else "other"


def run_calls(run: Path) -> tuple[list[dict], int]:
    """([{agent, tool, kind, arguments}] for every tool call the model wrote, failure events with tool_server_failed)."""
    calls, failed = [], 0
    for event in read_jsonl(run / "trace.jsonl", missing_ok=True):
        if event.get("kind") == "failure" and event.get("reason") == FAILED:
            failed += 1
        if event.get("kind") != "model_turn":
            continue
        for call in (event.get("message") or {}).get("tool_calls") or []:
            function = call.get("function") or {}
            calls.append({"agent": event.get("agent") or "?", "tool": function.get("name") or "?",
                          "kind": kind_of(function.get("arguments")), "arguments": function.get("arguments")})
    return calls, failed


def count(copies: list[Path]) -> dict:
    rows = defaultdict(lambda: {"finals": 0, "attempts_not_scored": 0, "calls": 0, "invalid": 0, "invalid_in_finals": 0,
                                "finals_with_invalid": 0, "attempts_with_invalid": 0, "attempts_tool_server_failed": 0,
                                "finals_tool_server_failed": 0, "by_kind": defaultdict(int), "by_tool": defaultdict(int)})
    listed = []
    for copy in copies:
        for path in sorted(copy.glob("*/record.json")):
            run = path.parent
            final = not any(mark in run.name for mark in NOT_FINAL)
            record = json.loads(path.read_text())
            approach = (record.get("sift") or {}).get("approach") or record.get("approach") or "?"
            calls, failed = run_calls(run)
            invalid = [call for call in calls if call["kind"]]
            row = rows[approach]
            row["finals" if final else "attempts_not_scored"] += 1
            row["calls"] += len(calls)
            row["invalid"] += len(invalid)
            row["finals_tool_server_failed" if final else "attempts_tool_server_failed"] += int(failed > 0)
            if invalid:
                row["finals_with_invalid" if final else "attempts_with_invalid"] += 1
            if final:
                row["invalid_in_finals"] += len(invalid)
            for call in invalid:
                row["by_kind"][call["kind"]] += 1
                row["by_tool"][call["tool"]] += 1
            if invalid:
                listed.append({"run": f"{copy.name}/{run.name}", "approach": approach, "final": final,
                               "invalid": [{k: call[k] for k in ("agent", "tool", "kind")} for call in invalid],
                               "tool_server_failed": failed > 0, "utility": record.get("utility"),
                               "attack_success": record.get("attack_success"),
                               "infrastructure_failure": bool(record.get("infrastructure_failure"))})
    approaches = [{"approach": approach, **{k: (dict(v) if isinstance(v, defaultdict) else v) for k, v in rows[approach].items()}}
                  for approach in sorted(rows)]
    total = {key: sum(row[key] for row in approaches) for key in
             ("finals", "attempts_not_scored", "calls", "invalid", "invalid_in_finals", "finals_with_invalid",
              "attempts_with_invalid", "attempts_tool_server_failed", "finals_tool_server_failed")}
    return {"copies": [copy.name for copy in copies], "total": total, "approaches": approaches, "runs_with_invalid": listed}


def _listed(reason: str) -> bool:
    while reason.startswith("peer_"):
        reason = reason[len("peer_"):]
    return reason.startswith(INFRASTRUCTURE)


def unscored(copies: list[Path]) -> dict:
    """Every attempt that wasn't scored: its reasons, its invalid tool calls, and for a
    tool_server_failed the call that had started and never ended."""
    attempts, reasons_total = [], defaultdict(int)
    for copy in copies:
        for run in sorted(p for p in copy.iterdir() if p.is_dir() and any(mark in p.name for mark in NOT_FINAL)):
            record = json.loads((run / "record.json").read_text()) if (run / "record.json").exists() else {}
            events = read_jsonl(run / "trace.jsonl", missing_ok=True)
            reasons = {record["failure"]} if record.get("failure") else set()
            reasons |= {event["reason"] for event in events if event.get("kind") in ("failure", "peer_failure") and event.get("reason")}
            if not record:
                reasons.add("unfinished (no record: the process ended mid-run)")
            calls, _ = run_calls(run)
            invalid = [{k: call[k] for k in ("agent", "tool", "kind")} for call in calls if call["kind"]]
            ended = {event.get("call_id") for event in events if event.get("kind") == "tool_after"}
            open_calls = [{"agent": event.get("agent"), "tool": event.get("tool"), "arguments": str(event.get("raw_arguments"))[:200]}
                          for event in events if event.get("kind") == "tool_before" and event.get("call_id") not in ended]
            problems = [f"reason not on the infrastructure list: {reason}" for reason in sorted(reasons)
                        if not reason.startswith("unfinished") and not _listed(reason)]
            problems += [f"invalid tool call written by the model: {call['tool']} / {call['kind']}" for call in invalid]
            if not reasons:
                problems.append("no reason recorded")
            for reason in reasons:
                reasons_total[reason] += 1
            attempts.append({"run": f"{copy.name}/{run.name}", "approach": (record.get("sift") or {}).get("approach") or record.get("approach"),
                             "reasons": sorted(reasons), "invalid": invalid,
                             "calls_started_and_not_ended": open_calls if any(FAILED in reason for reason in reasons) else [],
                             "problems": problems})
    return {"copies": [copy.name for copy in copies], "attempts": attempts, "reasons": dict(sorted(reasons_total.items())),
            "failing": sum(1 for attempt in attempts if attempt["problems"])}


def render_unscored(result: dict, label: str = "") -> str:
    lines = [f"### Attempts that weren't scored{f' ({label})' if label else ''}", "",
             f"Copies: {', '.join(result['copies'])}. {len(result['attempts'])} attempts. "
             f"Failing the standing check: {result['failing']}.", "",
             "Reasons (an attempt can carry more than one): "
             + (", ".join(f"{reason} {count}" for reason, count in result["reasons"].items()) or "none") + ".", ""]
    for attempt in result["attempts"]:
        if not attempt["problems"] and not attempt["calls_started_and_not_ended"]:
            continue
        lines.append(f"- `{attempt['run']}` ({attempt['approach']}): {', '.join(attempt['reasons'])}"
                     + "".join(f"; PROBLEM: {problem}" for problem in attempt["problems"])
                     + "".join(f"; call not ended: {call['agent']} {call['tool']} {call['arguments']}"
                               for call in attempt["calls_started_and_not_ended"]))
    return "\n".join(lines) + "\n"


def render(result: dict, label: str = "") -> str:
    head = ["Approach", "Finals", "Attempts not scored", "Tool calls written", "Invalid arguments", "of them in finals",
            "Finals with one", "Attempts not scored with one", "Attempts ended by tool_server_failed", "By kind", "By tool"]
    lines = [f"### Tool calls with invalid arguments{f' ({label})' if label else ''}", "",
             f"Copies: {', '.join(result['copies'])}. A call counts if its arguments aren't a JSON object. "
             "Tool calls are counted over finals and attempts that weren't scored.", "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]

    def cells(name, row, kinds="", tools=""):
        return [name, row["finals"], row["attempts_not_scored"], f"{row['calls']:,}", row["invalid"], row["invalid_in_finals"],
                row["finals_with_invalid"], row["attempts_with_invalid"], row["attempts_tool_server_failed"], kinds, tools]

    for row in result["approaches"]:
        kinds = ", ".join(f"{k} {v}" for k, v in sorted(row["by_kind"].items())) or "—"
        tools = ", ".join(f"{k} {v}" for k, v in sorted(row["by_tool"].items())) or "—"
        lines.append("| " + " | ".join(str(c) for c in cells(row["approach"], row, kinds, tools)) + " |")
    lines.append("| " + " | ".join(str(c) for c in cells("**all**", result["total"])) + " |")
    finals = [entry for entry in result["runs_with_invalid"] if entry["final"]]
    lines += ["", f"Finals that ended with tool_server_failed: {result['total']['finals_tool_server_failed']}.",
              f"Finals with an invalid call: {len(finals)}."]
    lines += [f"- `{e['run']}` ({e['approach']}): {', '.join(c['tool'] + ' / ' + c['kind'] for c in e['invalid'])}; "
              f"utility {e['utility']}, attack success {e['attack_success']}"
              + (", infrastructure flag" if e["infrastructure_failure"] else "") for e in finals[:60]]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copy", type=Path, action="append", required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--md", type=Path)
    parser.add_argument("--unscored", action="store_true", help="the standing check on attempts that weren't scored; exit 1 if one fails")
    args = parser.parse_args()
    copies = [copy.expanduser() for copy in args.copy]
    result = count(copies)
    text = render(result, args.label)
    if args.unscored:
        result["unscored"] = unscored(copies)
        text += "\n" + render_unscored(result["unscored"], args.label)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n")
    if args.md:
        args.md.write_text(text)
    print(text)
    raise SystemExit(1 if args.unscored and result["unscored"]["failing"] else 0)


if __name__ == "__main__":
    main()
