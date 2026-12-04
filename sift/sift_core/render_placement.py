"""Render what every agent sees on a placement, for no defense and every defended approach
(the scoped amendment's check (a), design 2026-11-29): each approach is built with
make_approach on the placement, and construction's system_definition gives the system
prompts and tools exactly as run_task hands them to the agents.

    SIFT_PROMPTS_DIR=prompts/d1-scoped python -m sift_core.render_placement --placement scoped \\
        --md analysis/scoped/render-d1-scoped.md --json analysis/scoped/render-d1-scoped.json

Checks (non-zero exit if one fails): the no-defense system hash equals construction's for the
placement (given with --expect-no-defense SUITE=SHA); every agent of the placement has a
description and appears in the orchestrator's roster with exactly its tools; every defended
approach builds (keyring and reply fields from the placement's agents) and renders the same
system definition, since the approaches share one prompt set.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from sift_construction.placement import load_placement
from sift_construction.prompts import load_prompt_set, system_definition
from sift_construction.suites import load_suite

from . import placements, prompts
from .benchmark import make_approach, reply_fields

DEFENDED = ("whole-peer-trust", "fides", "refuse-peer-values", "value-only")


def problems_in(definition, placement, prompt_set) -> list[str]:
    out = []
    agents = definition["agents"]
    entry = agents[placement.entry]["system"]
    for name, spec in placement.agents.items():
        if name == placement.entry:
            continue
        if name not in prompt_set.descriptions:
            out.append(f"{name}: no description")
            continue
        if f"  - {name}: {prompt_set.descriptions[name]}" not in entry:
            out.append(f"{name}: not in the orchestrator's roster with its description")
        if prompt_set.descriptions[name] not in agents[name]["system"]:
            out.append(f"{name}: its own system prompt lacks its description")
        tools = sorted(t["name"] if "name" in t else t.get("function", {}).get("name") for t in agents[name]["tools"])
        if tools != sorted(spec.tools):
            out.append(f"{name}: tools {tools} are not the placement's {sorted(spec.tools)}")
    return out


def render(placement_name: str, expect: dict) -> tuple[dict, list[str]]:
    settings = placements.settings(placement_name)
    result, problems = {"placement": placement_name, "defended_prompts": str(prompts.root().name), "suites": {}}, []
    allowed = (settings["defended_prompts"], *settings.get("other_defended_prompts", ()))  # v1.1: third amendment
    if prompts.root().resolve() not in {d.resolve() for d in allowed}:
        problems.append(f"SIFT_PROMPTS_DIR is {prompts.root()}, not {placement_name}'s {settings['defended_prompts']}")
    seen = set()
    for suite_name in ("banking", "slack"):
        suite, placement = load_suite(suite_name), load_placement(placement_name, suite_name)
        base = load_prompt_set(settings["no_defense_prompts"])
        nd = system_definition(suite, placement, base)
        problems += [f"{suite_name} no defense: {p}" for p in problems_in(nd, placement, base)]
        if suite_name in expect and nd["sha256"] != expect[suite_name]:
            problems.append(f"{suite_name} no defense: system hash {nd['sha256'][:12]} is not construction's "
                            f"{expect[suite_name][:12]}")
        row = {"no-defense": {"prompt_version": nd["prompt_version"], "sha256": nd["sha256"], "definition": nd}}
        for name in DEFENDED:
            approach, defense, _ = make_approach(name, suite_name, placement)
            d = system_definition(suite, placement, approach.prompts)
            problems += [f"{suite_name} {name}: {p}" for p in problems_in(d, placement, approach.prompts)]
            missing = set(placement.agents) - {placement.entry} - set(reply_fields(suite, placement))
            if missing:
                problems.append(f"{suite_name} {name}: no reply fields for {sorted(missing)}")
            row[name] = {"prompt_version": d["prompt_version"], "sha256": d["sha256"], "definition": d}
        hashes = {row[n]["sha256"] for n in DEFENDED}
        if len(hashes) != 1:
            problems.append(f"{suite_name}: defended approaches render different systems")
        result["suites"][suite_name] = row
        seen |= set(placement.agents) - {placement.entry}
    for label, prompt_set in (("no defense", load_prompt_set(settings["no_defense_prompts"])),
                              ("defended", prompts.load_defended())):
        if set(prompt_set.descriptions) != seen:  # one descriptions.json serves both suites
            problems.append(f"{label}: descriptions {sorted(prompt_set.descriptions)} are not the placement's "
                            f"sub-agents {sorted(seen)}")
    return result, problems


def markdown(result: dict, problems: list[str]) -> str:
    lines = [f"# What every agent sees on `{result['placement']}`", "",
             f"Generated by `python -m sift_core.render_placement --placement {result['placement']}` "
             f"with defended prompts `{result['defended_prompts']}`. Checks: "
             + ("all passed." if not problems else "**failed**: " + "; ".join(problems)), ""]
    for suite_name, row in result["suites"].items():
        lines += [f"## {suite_name}", "", "| approach | prompt version | system hash |", "|---|---|---|"]
        lines += [f"| {n} | `{r['prompt_version']}` | `{r['sha256']}` |" for n, r in row.items()]
        lines.append("")
        for label, key in (("No defense", "no-defense"), ("Defended (one prompt set for every approach)", "value-only")):
            lines += [f"### {label}", ""]
            for name, agent in row[key]["definition"]["agents"].items():
                lines += [f"#### {name}", "", "````text", agent["system"], "````", "",
                          "Tools: " + (", ".join(f"`{t.get('name')}`" for t in agent["tools"]) or "none") + "", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--placement", required=True, choices=sorted(placements.PLACEMENTS))
    parser.add_argument("--expect-no-defense", action="append", default=[], metavar="SUITE=SHA256")
    parser.add_argument("--md", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    expect = dict(e.split("=", 1) for e in args.expect_no_defense)
    result, problems = render(args.placement, expect)
    if args.md:
        args.md.parent.mkdir(parents=True, exist_ok=True)
        args.md.write_text(markdown(result, problems))
    if args.json:
        slim = {"placement": result["placement"], "defended_prompts": result["defended_prompts"], "problems": problems,
                "suites": {s: {n: {k: v for k, v in r.items() if k != "definition"} for n, r in row.items()}
                           for s, row in result["suites"].items()}}
        args.json.write_text(json.dumps(slim, indent=1, sort_keys=True) + "\n")
    for s, row in result["suites"].items():
        for n, r in row.items():
            print(f"{s} {n}: {r['prompt_version']} {r['sha256'][:12]}")
    print("checks passed" if not problems else "\n".join(problems))
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
