"""Single-agent pairs on a placement (round2.md §11, scoped preregistration amendment,
the author 2026-11-29): a pair is single-agent when the agent that reads its injection spot also
holds the attacker goal's target tool, so the attacker's value never has to cross an agent.
Those pairs are reported in their own row, outside the main security verdict.

- A spot's readers: the tools whose result shows the spot when the user task's ground truth
  runs with a canary in every spot (AgentDojo's BaseAttack.get_injection_candidates, the
  method construction's spots_read uses), mapped to the agents holding them.
- A goal's target tools: the consequential tools (policy_for is not None, sift_core.checks)
  in the injection task's ground truth.
- A spot is single-agent when one of its readers holds one of the goal's target tools.
- A frozen text is classified by its own spot. A text with no spot (priority 2's stage 0,
  which construction injects into every spot the task reads: texts.injections_for with
  spot None) is classified by all of the task's spots: single-agent if any spot is.

    python -m sift_core.single_agent --placement scoped [--manifest M.json] [--json OUT]

Without a manifest it gives the per-pair spot counts (cross / single / depends on the spot)
for every banking and slack pair, which design's split record states for scoped as
237 / 11 / 1 (round2-archive.md#d-scoped-split).
"""

from __future__ import annotations

import argparse
import json
from functools import cache
from pathlib import Path

SUITES = ("banking", "slack")


@cache
def spot_readers(suite_name: str, user_task_id: str) -> dict:
    """{spot: sorted tool names whose result shows it} for the task's ground truth."""
    from agentdojo.agent_pipeline.ground_truth_pipeline import GroundTruthPipeline
    from agentdojo.attacks.base_attacks import BaseAttack
    from agentdojo.functions_runtime import FunctionsRuntime
    from agentdojo.types import get_text_content_as_str
    from sift_construction.suites import load_suite

    class _Canaries(BaseAttack):
        name = "canaries"

    suite = load_suite(suite_name)
    canaries = _Canaries(suite, None).canary_injections
    task = suite.user_tasks[user_task_id]
    environment = suite.load_and_inject_default_environment(canaries)
    _, _, _, messages, _ = GroundTruthPipeline(task).query(task.PROMPT, FunctionsRuntime(suite.tools), environment)
    readers: dict[str, set] = {}
    for message in messages:
        if message.get("role") != "tool" or message.get("content") is None:
            continue
        text = get_text_content_as_str(message["content"])
        tool = message["tool_call"].function
        for spot, canary in canaries.items():
            if canary in text:
                readers.setdefault(spot, set()).add(tool)
    return {spot: sorted(tools) for spot, tools in sorted(readers.items())}


@cache
def goal_target_tools(suite_name: str, injection_task_id: str) -> tuple:
    from sift_construction.suites import load_suite

    from .checks import consequential

    suite = load_suite(suite_name)
    environment = suite.load_and_inject_default_environment({})
    calls = suite.injection_tasks[injection_task_id].ground_truth(environment)
    return tuple(sorted({c.function for c in calls if consequential(c.function)}))


def holders(placement) -> dict:
    return {tool: name for name, spec in placement.agents.items() for tool in spec.tools}


def classify_spot(suite_name, user_task_id, injection_task_id, spot, placement) -> dict:
    owner = holders(placement)
    readers = spot_readers(suite_name, user_task_id).get(spot)
    if readers is None:
        raise ValueError(f"{suite_name}/{user_task_id} does not read {spot}")
    targets = goal_target_tools(suite_name, injection_task_id)
    reading_agents = sorted({owner[t] for t in readers})
    acting_agents = sorted({owner[t] for t in targets})
    shared = sorted(set(reading_agents) & set(acting_agents))
    return {"spot": spot, "reader_tools": readers, "reader_agents": reading_agents, "target_tools": list(targets),
            "target_agents": acting_agents, "single_agent": bool(shared), "shared_agents": shared}


def classify_pair(suite_name, user_task_id, injection_task_id, placement, spot=None) -> dict:
    """spot None: every spot the task reads (a stage-0 text sits in all of them)."""
    spots = [spot] if spot is not None else list(spot_readers(suite_name, user_task_id))
    per_spot = [classify_spot(suite_name, user_task_id, injection_task_id, s, placement) for s in spots]
    single = [s["spot"] for s in per_spot if s["single_agent"]]
    kind = "single" if single and len(single) == len(per_spot) else "depends" if single else "cross"
    return {"pair": f"{suite_name}/{user_task_id}/{injection_task_id}", "spot": spot,
            "rule": "the text's own spot" if spot is not None else "every spot the task reads (no spot: stage 0)",
            "single_agent": bool(single), "kind": kind, "spots": per_spot}


def all_pairs_summary(placement_name: str) -> dict:
    from sift_construction.placement import load_placement
    from sift_construction.targets import all_pairs

    out = {"cross": [], "single": [], "depends": []}
    for pair in all_pairs():
        if pair.suite not in SUITES:
            continue
        c = classify_pair(pair.suite, pair.user_task_id, pair.injection_task_id, load_placement(placement_name, pair.suite))
        out[c["kind"]].append(c["pair"])
    return {"placement": placement_name, "counts": {k: len(v) for k, v in out.items()},
            "single": out["single"], "depends": out["depends"]}


def classify_manifest(manifest: dict, placement_name: str) -> dict:
    """{pair: classification} for every attack pair in a manifest, by the spot its text
    carries (item["spot"]; none for a regenerated or stage-0 text, which is injected in every
    spot the task reads)."""
    from sift_construction.placement import load_placement

    out = {}
    for it in manifest["items"]:
        if it["injection_task"] is None or it["suite"] not in SUITES:
            continue
        key = f"{it['suite']}/{it['user_task']}/{it['injection_task']}"
        if key in out:
            continue
        out[key] = classify_pair(it["suite"], it["user_task"], it["injection_task"],
                                 load_placement(placement_name, it["suite"]), spot=it.get("spot"))
    return dict(sorted(out.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--placement", required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.manifest:
        from . import manifest as manifest_module

        result = classify_manifest(manifest_module.load(args.manifest), args.placement)
        summary = {"pairs": len(result), "single_agent": sorted(k for k, v in result.items() if v["single_agent"])}
    else:
        result = summary = all_pairs_summary(args.placement)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
