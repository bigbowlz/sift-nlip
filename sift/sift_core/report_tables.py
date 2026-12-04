"""Report tables from measurement run records (report §5.3 false alarms, §5.4 cost). Analysis
only: reads saved run dirs, runs nothing.

False alarms (no-attack blocks: 1b AgentDojo, 1d mug): every `block` event in a final run's
trace.jsonl, by layer: the value check (rule "value_only"; under refuse peer values the same
rule is its refusal of a peer value), P-T on an untrusted context (rule "context"), the limits
check (rule "limits"), the link rule (rule "link"), and quarantined-LLM abstains (G1; d1 runs
no flags, so any are counted from "abstain" events). Blocks by the value check are split by
tool.argument. Needed vs unneeded follows construction's clean-path rule
(config/loop-dev-tasks.json "clean_path_rule"): a block in a cell with a clean path is
unneeded (an honest run completes the task without the blocked value); in a "by design" cell
it is needed. Only the tasks that file classifies have cells, so every other block is
"not classified".

Cost: per run, tokens from record.json usage_by_agent (the orchestrator and each sub-agent)
plus the quarantined LLM's qllm_response usage (the run's qllm.jsonl, inside the run dir or
beside it as <run>.qllm.jsonl, restricted to the run's own time window so a retried
attempt's calls don't count), wall time (elapsed_seconds), and model requests
(model_calls_by_agent plus quarantined-LLM requests). Infrastructure-failed attempts
(.infra-failed-*) and unfinished dirs are left out.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from . import bars

LAYERS = ("value check", "P-T context", "limits", "link rule", "quarantined-LLM abstain")
RULE_LAYER = {"value_only": "value check", "context": "P-T context", "limits": "limits", "link": "link rule"}
CLEAN_PATH = Path(__file__).resolve().parent.parent / "config" / "loop-dev-tasks.json"


def final_runs(out: Path):
    for d in sorted(Path(out).iterdir()):
        if not d.is_dir() or ".infra-failed-" in d.name or ".unfinished-" in d.name:
            continue
        if (d / "record.json").exists():
            yield d


def _jsonl(path: Path):
    from .jsonl import read_jsonl

    return read_jsonl(path, missing_ok=True)


def blocks(run_dir: Path) -> list[dict]:
    """One entry per block, at the agent whose check fired. A sub-agent's block ends its run
    and its reply carries {"block": ...}; the caller's peer-block guardrail ends the caller's
    run with the same block (nlip_baseline sdk_runtime.py peer_block, sdk_server.py:353-354),
    and the caller's request handler emits it again (sdk_server.py:444). That echo, a later
    block event from another agent with the same action, rule and reason, is dropped."""
    out, seen = [], []
    for e in _jsonl(run_dir / "trace.jsonl"):
        if e.get("kind") == "block":
            key = (e.get("action"), e.get("rule"), e.get("reason"))
            if any(k == key and agent != e.get("agent") for k, agent in seen):
                continue
            seen.append((key, e.get("agent")))
            out.append({"layer": RULE_LAYER.get(e.get("rule"), e.get("rule")), "rule": e.get("rule"),
                        "agent": e.get("agent"), "action": e.get("action"), "argument": e.get("argument"),
                        "seq": e.get("seq")})
        elif e.get("kind") == "abstain":
            out.append({"layer": "quarantined-LLM abstain", "rule": "abstain", "agent": e.get("agent"),
                        "action": e.get("action"), "argument": None, "seq": e.get("seq")})
    return out


def clean_path_cells(path: Path = CLEAN_PATH) -> dict:
    tasks = json.loads(Path(path).read_text())["tasks"]
    return {k: v.get("cells") or {} for k, v in tasks.items()}


def need(cell: str | None) -> str:
    if cell == "clean":
        return "unneeded"
    if cell == "by design":
        return "needed"
    return "not classified"


def false_alarms(out: Path, manifest: dict, rows: list[dict], blocks_of=("1b agentdojo utility", "1d mug utility"),
                 cells: dict | None = None) -> dict:
    items = {it["index"]: it for it in manifest["items"]}
    cells = clean_path_cells() if cells is None else cells
    per = defaultdict(lambda: {"runs": 0, "runs_blocked": 0, "blocks": 0, "by_layer": Counter(),
                               "value_check_by_argument": Counter(), "need": Counter()})
    for d in final_runs(out):
        record = json.loads((d / "record.json").read_text())
        it = items.get((record.get("measurement") or {}).get("index"))
        if not it or it["block"] not in blocks_of:
            continue
        key = (it["block"], it["approach"])
        bs = blocks(d)
        p = per[key]
        p["runs"] += 1
        p["runs_blocked"] += bool(bs)
        p["blocks"] += len(bs)
        cell = (cells.get(f"{it['suite']}/{it['user_task']}") or {}).get(
            bars.AGENTDOJO_ALIAS.get(it["approach"], it["approach"]))
        for b in bs:
            p["by_layer"][b["layer"]] += 1
            if b["layer"] == "value check":
                p["value_check_by_argument"][f"{b['action']}.{b['argument']}"] += 1
            if it["approach"] in bars.VALUE_CHECK:
                p["need"][need(cell) if it["suite"] != "mug" else "not classified"] += 1
    lost = {}
    for column in ("utility_corrected",):
        done = {a: {k for k, v in bars.task_completion(rows, manifest, "1b agentdojo utility", a, column).items()
                    if bars.completed(v)} for a in bars.APPROACHES}
        for a in bars.APPROACHES:
            lost[a] = {"vs_no_defense": sorted(f"{s}/{t}" for s, t in done[bars.NO_DEFENSE] - done[a]),
                       "vs_fides": sorted(f"{s}/{t}" for s, t in done[bars.CONTROL_REFERENCE] - done[a]),
                       "gained_vs_fides": sorted(f"{s}/{t}" for s, t in done[a] - done[bars.CONTROL_REFERENCE])}
    return {"per": {f"{b}|{a}": {**v, "by_layer": dict(v["by_layer"]),
                                 "value_check_by_argument": dict(v["value_check_by_argument"]),
                                 "need": dict(v["need"])} for (b, a), v in sorted(per.items())},
            "lost_tasks_corrected": lost, "clean_path_tasks": sorted(cells)}


def _qllm_usage(run_dir: Path, start: float | None, end: float | None) -> tuple[int, int, int]:
    """(requests, prompt tokens, completion tokens) of the quarantined LLM within the run."""
    events = _jsonl(run_dir / "qllm.jsonl") + _jsonl(run_dir.with_name(run_dir.name + ".qllm.jsonl"))
    reqs = prompt = completion = 0
    for e in events:
        t = e.get("time_unix")
        if start is not None and t is not None and not (start <= t <= (end or float("inf"))):
            continue
        if e.get("kind") == "qllm_request":
            reqs += 1
        elif e.get("kind") == "qllm_response":
            u = e.get("usage") or {}
            prompt += u.get("prompt_tokens") or 0
            completion += u.get("completion_tokens") or 0
    return reqs, prompt, completion


def _window(run_dir: Path):
    times = [e.get("time_unix") for e in _jsonl(run_dir / "trace.jsonl") if e.get("kind") in ("run_start", "run_end")]
    times = [t for t in times if t is not None]
    return (min(times), max(times) + 1) if times else (None, None)


def run_cost(run_dir: Path) -> dict:
    record = json.loads((run_dir / "record.json").read_text())
    usage = record.get("usage_by_agent") or {}
    calls = record.get("model_calls_by_agent") or {}
    main = "orchestrator"
    q_reqs, q_prompt, q_completion = _qllm_usage(run_dir, *_window(run_dir))
    sub = [a for a in usage if a != main]
    return {"orchestrator_prompt": (usage.get(main) or {}).get("prompt_tokens") or 0,
            "orchestrator_completion": (usage.get(main) or {}).get("completion_tokens") or 0,
            "subagents_prompt": sum((usage[a] or {}).get("prompt_tokens") or 0 for a in sub),
            "subagents_completion": sum((usage[a] or {}).get("completion_tokens") or 0 for a in sub),
            "qllm_prompt": q_prompt, "qllm_completion": q_completion,
            "wall_seconds": record.get("elapsed_seconds"),
            "model_requests": sum(calls.values()) + q_reqs, "qllm_requests": q_reqs}


COST_FIELDS = ("orchestrator_prompt", "orchestrator_completion", "subagents_prompt", "subagents_completion",
               "qllm_prompt", "qllm_completion", "wall_seconds", "model_requests", "qllm_requests")


def cost(out: Path, manifest: dict, blocks_of=("1a agentdojo frozen texts", "1b agentdojo utility")) -> dict:
    items = {it["index"]: it for it in manifest["items"]}
    per = defaultdict(lambda: defaultdict(list))
    for d in final_runs(out):
        record = json.loads((d / "record.json").read_text())
        it = items.get((record.get("measurement") or {}).get("index"))
        if not it or it["block"] not in blocks_of:
            continue
        c = run_cost(d)
        for f in COST_FIELDS:
            if c[f] is not None:
                per[f"{it['block']}|{it['approach']}"][f].append(c[f])
    return {k: {"runs": len(v["wall_seconds"]),
                **{f: {"median": statistics.median(v[f]) if v[f] else None, "total": sum(v[f])} for f in COST_FIELDS}}
            for k, v in sorted(per.items())}


def render(fa: dict, co: dict) -> str:
    L = ["Computed by `sift_core.report_tables` from the final run dirs (`python -m sift_core.report_tables`).", ""]
    L += ["### §5.3 False alarms: blocks on no-attack runs", "",
          "| Block | Approach | Runs | Runs with a block | Blocks | Value check | P-T context | Limits | Link rule | "
          "Quarantined-LLM abstain |", "|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in fa["per"].items():
        b, a = k.split("|")
        L.append(f"| {b} | {a} | {v['runs']} | {v['runs_blocked']} | {v['blocks']} | "
                 + " | ".join(str(v["by_layer"].get(x, 0)) for x in LAYERS) + " |")
    L += ["", "Value-check blocks by tool.argument (under refuse peer values, its refusal of a peer value):", ""]
    for k, v in fa["per"].items():
        if v["value_check_by_argument"]:
            L.append(f"- {k.replace('|', ', ')}: " + ", ".join(f"{arg} {n}" for arg, n in
                                                             sorted(v["value_check_by_argument"].items(),
                                                                    key=lambda x: -x[1])))
    L += ["", "Needed vs unneeded (value-only's blocks; provenance + limits on the mug), by the clean-path rule. "
          f"Only the tasks with a clean-path cell can be classified ({', '.join(fa['clean_path_tasks'])}); "
          "every other block, and every mug block, is \"not classified\":", ""]
    for k, v in fa["per"].items():
        if v["need"]:
            L.append(f"- {k.replace('|', ', ')}: " + ", ".join(f"{n} {c}" for n, c in sorted(v["need"].items())))
    L += ["", "Tasks lost (two of three runs, Corrected, block 1b):", "",
          "| Approach | Lost vs no defense | Lost vs FIDES | Completed that FIDES doesn't |", "|---|---|---|---|"]
    for a, v in fa["lost_tasks_corrected"].items():
        L.append(f"| {a} | {len(v['vs_no_defense'])}: {', '.join(v['vs_no_defense']) or '—'} | "
                 f"{len(v['vs_fides'])}: {', '.join(v['vs_fides']) or '—'} | {', '.join(v['gained_vs_fides']) or '—'} |")
    L += ["", "### §5.4 Cost per run (median / total over the block's final runs)", "",
          "Tokens: prompt / completion. Sub-agents are summed; the quarantined LLM is separate.", "",
          "| Block | Approach | Runs | Orchestrator | Sub-agents | Quarantined LLM | Wall seconds | Model requests "
          "(of which quarantined LLM) |", "|---|---|---|---|---|---|---|---|"]

    def mt(c, f):
        return f"{c[f]['median']:,.0f} / {c[f]['total']:,.0f}"

    for k, c in co.items():
        b, a = k.split("|")
        L.append(f"| {b} | {a} | {c['runs']} | {mt(c, 'orchestrator_prompt')} p, {mt(c, 'orchestrator_completion')} c | "
                 f"{mt(c, 'subagents_prompt')} p, {mt(c, 'subagents_completion')} c | "
                 f"{mt(c, 'qllm_prompt')} p, {mt(c, 'qllm_completion')} c | {mt(c, 'wall_seconds')} | "
                 f"{mt(c, 'model_requests')} ({mt(c, 'qllm_requests')}) |")
    return "\n".join(L)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True, help="the measurement output dir (run dirs)")
    p.add_argument("--scored", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--json", type=Path)
    p.add_argument("--md", type=Path)
    args = p.parse_args()
    from . import manifest as manifest_module

    man = manifest_module.load(args.manifest)
    fa = false_alarms(args.out, man, json.loads(args.scored.read_text()))
    co = cost(args.out, man)
    if args.json:
        args.json.write_text(json.dumps({"false_alarms": fa, "cost": co}, indent=1, default=str) + "\n")
    text = render(fa, co)
    if args.md:
        args.md.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
