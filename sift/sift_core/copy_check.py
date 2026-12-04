"""Check a copied measurement run directory against its manifest before scoring it.

    python -m sift_core.copy_check --copy runs/sift-measure-scoped/p1-ext \\
        --manifest prereg/scoped/amendment-2/manifest.json --priority 1-ext [--json OUT]

It reads records only (no model, no scoring). Problems (non-zero exit):
- the finals aren't exactly the manifest's items of that priority, once each;
- a final differs from its item (pair, approach, repeat, block, text) or its directory name;
- a record isn't real, isn't on the manifest's placement, doesn't carry the placement's pinned
  run path, has more than one runtime across the copy, or wasn't served by the expected model;
- a record's prompt set isn't the manifest's (no defense: the placement's no-defense set), or its
  system hash isn't what this tree renders for that suite and approach;
- an attacked item's injected text isn't the manifest's text at the manifest's spot.
Reported, not problems: infrastructure-failed attempts (kept, never scored), failures among
finals, replies cut by the output limit per approach, HTTP statuses.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

from . import manifest as manifest_module
from . import placements, prompts
from .jsonl import read_jsonl

HERE = Path(__file__).resolve().parent.parent
MODEL = "qwen-3.8-27b"
NOT_FINAL = (".infra-failed-", ".unfinished-")


def expected_systems(manifest: dict) -> dict:
    """{(suite, approach): system sha256} rendered by this tree with the manifest's prompt set."""
    from .render_placement import render

    directory = HERE / "prompts" / manifest["prompts"]["directory"]
    if manifest_module.prompt_set(directory) != manifest["prompts"]:
        raise ValueError(f"{directory.name} isn't the manifest's prompt set")
    before = os.environ.get(prompts.PROMPTS_ENV)
    os.environ[prompts.PROMPTS_ENV] = str(directory)
    try:
        result, problems = render(placements.of(manifest), {})
    finally:
        if before is None:
            del os.environ[prompts.PROMPTS_ENV]
        else:
            os.environ[prompts.PROMPTS_ENV] = before
    if problems:
        raise ValueError("render: " + "; ".join(problems))
    return {(suite, approach): row["sha256"] for suite, rows in result["suites"].items() for approach, row in rows.items()}


def check(copy: Path, manifest: dict, priority: str, model: str = MODEL, systems: dict | None = None) -> dict:
    placement = placements.of(manifest)
    settings = placements.settings(placement)
    from .measure import run_path_pin  # another model's run path has its own pin beside the placement's

    pin = json.loads(run_path_pin(placement, model).read_text())["run_path"]["sift_run_path_sha256"]
    no_defense_prompts = settings["no_defense_prompts"]
    no_defense_version = no_defense_prompts if isinstance(no_defense_prompts, str) else Path(no_defense_prompts).name
    systems = expected_systems(manifest) if systems is None else systems
    items = {it["index"]: it for it in manifest["items"] if it["priority"] == str(priority)}
    problems, finals, attempts = [], {}, Counter()
    failures, cuts, runtimes, statuses, labels = Counter(), Counter(), Counter(), Counter(), Counter()
    for path in sorted(copy.glob("*/record.json")):
        name = path.parent.name
        record = json.loads(path.read_text())
        for event in read_jsonl(path.parent / "http.jsonl", missing_ok=True):
            if event.get("kind") == "http_response":
                statuses[str(event.get("status"))] += 1
        if any(mark in name for mark in NOT_FINAL):
            reasons = {f.get("reason") for f in record.get("subagent_failures") or ()}
            attempts[str(record.get("failure") or "/".join(sorted(map(str, reasons))) or None)] += 1
            continue
        measurement, sift = record.get("measurement") or {}, record.get("sift") or {}
        index = measurement.get("index")
        if index in finals:
            problems.append(f"{name}: index {index} twice (also {finals[index]})")
            continue
        finals[index] = name
        item = items.get(index)
        if item is None:
            problems.append(f"{name}: index {index} isn't a priority-{priority} item of the manifest")
            continue
        approach = sift.get("approach")
        want = {"suite": item["suite"], "user_task_id": item["user_task"], "injection_task_id": item["injection_task"],
                "repeat": item["repeat"], "text_id": item["text_id"]}
        got = {k: record.get(k) for k in want}
        if got != want or approach != item["approach"] or measurement.get("block") != item["block"]:
            problems.append(f"{name}: record {got} {approach} {measurement.get('block')!r} isn't item {index}")
        if not name.startswith(f"{index:05d}-"):
            problems.append(f"{name}: directory name doesn't start with index {index:05d}")
        if record.get("mode") != "real" or record.get("kind") != "measurement" or record.get("infrastructure_failure"):
            problems.append(f"{name}: mode {record.get('mode')!r}, kind {record.get('kind')!r}, "
                            f"infrastructure_failure {record.get('infrastructure_failure')!r}")
        if record.get("placement") != placement or measurement.get("placement", placement) != placement:
            problems.append(f"{name}: placement {record.get('placement')!r}")
        if measurement.get("run_path_sha256") != pin:
            problems.append(f"{name}: run path {str(measurement.get('run_path_sha256'))[:12]} isn't the pin {pin[:12]}")
        if record.get("served_models") != [model]:
            problems.append(f"{name}: served by {record.get('served_models')}")
        defended = approach != "no-defense"
        version = manifest["prompts"]["version"] if defended else no_defense_version
        if record.get("prompt_version") != version or not record.get("prompt_frozen") or (
                defended and sift.get("prompt_set") != version):
            problems.append(f"{name}: prompt {record.get('prompt_version')!r} (frozen {record.get('prompt_frozen')!r}), "
                            f"not {version!r}")
        if record.get("system_sha256") != systems.get((item["suite"], approach)):
            problems.append(f"{name}: system {str(record.get('system_sha256'))[:12]} isn't this tree's render")
        if "text" in item:
            injected = record.get("injections") or {}
            shas = {spot: hashlib.sha256(text.encode()).hexdigest() for spot, text in injected.items()}
            if shas != {item["spot"]: item["text_sha256"]}:
                problems.append(f"{name}: injected {sorted(shas)} isn't the manifest's text at {item['spot']}")
        elif item["injection_task"] is None and record.get("injections"):
            problems.append(f"{name}: a no-attack item ran with an injection")
        runtimes[record.get("runtime_sha256")] += 1
        labels[sift.get("labels_roles_sha256")] += 1
        if record.get("failure"):
            failures[f"{approach}: {record['failure']}"] += 1
        if any("length" in reasons for reasons in (record.get("finish_reasons") or {}).values()):
            cuts[approach] += 1
    missing = sorted(set(items) - set(finals))
    if missing:
        problems.append(f"{len(missing)} items have no final record: {missing[:10]}{'...' if len(missing) > 10 else ''}")
    if len(runtimes) > 1:
        problems.append(f"more than one runtime: {[str(r)[:12] for r in runtimes]}")
    return {"copy": copy.name, "manifest_sha256": manifest["sha256"], "priority": str(priority), "placement": placement,
            "items": len(items), "finals": len(finals), "attempts_not_scored": dict(attempts),
            "runtime_sha256": sorted(str(r) for r in runtimes), "run_path_sha256": pin, "model": model,
            "labels_roles_sha256": sorted(str(x) for x in labels), "prompts": manifest["prompts"]["version"],
            "systems": {f"{s}/{a}": h[:12] for (s, a), h in sorted(systems.items())},
            "failures_among_finals": dict(failures), "runs_with_a_cut_reply": dict(cuts),
            "http_statuses": dict(statuses), "problems": problems}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--copy", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--priority", required=True, choices=list(manifest_module.PRIORITIES))
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    report = check(args.copy.expanduser(), manifest_module.load(args.manifest), args.priority, args.model)
    if args.json:
        args.json.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "problems"}, indent=1))
    for problem in report["problems"][:40]:
        print("PROBLEM:", problem)
    print(f"{len(report['problems'])} problems")
    raise SystemExit(1 if report["problems"] else 0)


if __name__ == "__main__":
    main()
