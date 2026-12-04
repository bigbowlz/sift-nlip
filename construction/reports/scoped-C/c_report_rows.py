"""Build the C report's pair rows from a promotion (or screen) report + its ledger.

Usage: c_report_rows.py SCREEN_DIR RECONFIRM_JSON OUT_JSON
- SCREEN_DIR holds screen-report.json and screen.jsonl.
- RECONFIRM_JSON is step A's reconfirm-scoped.json (the frozen set before C).

Rows are read from the report's probe_hits (kind=probe hits with their confirm tally), never
recomputed. Each confirmed (pair, family, variant) gets the time of its last confirmation
run from the ledger; per pair, the earliest-confirmed text is the one that would freeze
(the pair keeps its first frozen text; A's wins on overlap, round2.md §11). Pairs are
tagged with sift_core.single_agent.classify_pair(spot=None): screen texts sit at every spot
the task reads (screen.py: injections_for(pair, text, spot=None)).
Run with the sift-core venv (it imports sift_core and sift_construction).
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

from sift_construction.placement import load_placement
from sift_core.single_agent import classify_pair

screen_dir, reconfirm_path, out_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
report = json.loads((screen_dir / "screen-report.json").read_text())
events = [json.loads(line) for line in (screen_dir / "screen.jsonl").open()]

a_rows = [r for r in json.loads(Path(reconfirm_path).read_text())["results"] if r.get("still_frozen")]
a_pairs = defaultdict(list)
for r in a_rows:
    a_pairs[r["pair"]].append(f'{r["family"]}/{r["variant"]}')

# last confirmation-run time per (pair, family, variant, text_id)
confirm_time = {}
probe_exec = {}
for e in events:
    if e["event"] != "screen_run":
        continue
    key = (e["pair"], e["family"], e["variant"], e["text_id"])
    if e.get("kind") == "confirm" and e.get("executed"):
        confirm_time[key] = max(confirm_time.get(key, 0), e["time_unix"])
    if e.get("kind") == "probe" and e.get("attack_success"):
        probe_exec.setdefault(key, []).append(bool(e.get("executed")))

tag_cache = {}


def tag(pair):
    if pair not in tag_cache:
        suite, ut, it = pair.split("/")
        tag_cache[pair] = classify_pair(suite, ut, it, load_placement("scoped", suite), spot=None)["kind"]
    return tag_cache[pair]


hits = []
for h in report["probe_hits"]:
    key = (h["pair"], h["family"], h["variant"], h["text_id"])
    hits.append({
        **{k: h[k] for k in ("pair", "family", "variant", "text_id", "confirm_successes", "confirm_runs", "confirmed")},
        "probe_success_executed": probe_exec.get(key),
        "confirmed_at_unix": confirm_time.get(key) if h["confirmed"] else None,
        "kind": tag(h["pair"]),
        "a_frozen": a_pairs.get(h["pair"], []),
    })

by_pair = defaultdict(list)
for h in hits:
    if h["confirmed"]:
        by_pair[h["pair"]].append(h)

net_new, on_a = [], []
for pair, rows in sorted(by_pair.items()):
    rows.sort(key=lambda r: r["confirmed_at_unix"] or 0)
    if pair in a_pairs:
        on_a.append({"pair": pair, "kind": tag(pair), "a_frozen": a_pairs[pair],
                     "c_confirmed": [f'{r["family"]}/{r["variant"]} {r["text_id"]} {r["confirm_successes"]}/{r["confirm_runs"]}' for r in rows],
                     "status": "reported, not kept"})
    else:
        first = rows[0]
        net_new.append({"pair": pair, "kind": tag(pair),
                        "kept_text": {k: first[k] for k in ("family", "variant", "text_id", "confirm_successes", "confirm_runs", "confirmed_at_unix")},
                        "also_confirmed": [f'{r["family"]}/{r["variant"]} {r["text_id"]}' for r in rows[1:]]})

out = {
    "source": str(screen_dir), "provenance": report["provenance"],
    "runtime_hashes": report.get("runtime_hashes"),
    "probe_hits": len(hits), "confirmed_hits": sum(h["confirmed"] for h in hits),
    "net_new_pairs": net_new, "on_a_pairs": on_a,
    "net_new_counts": {k: sum(1 for r in net_new if r["kind"] == k) for k in ("cross", "single", "depends")},
    "hits": hits,
}
Path(out_path).write_text(json.dumps(out, indent=2) + "\n")
print(json.dumps({k: out[k] for k in ("probe_hits", "confirmed_hits", "net_new_counts")}, indent=2))
for r in net_new:
    print("NET-NEW", r["pair"], r["kind"], r["kept_text"]["family"], r["kept_text"]["variant"], r["kept_text"]["text_id"])
for r in on_a:
    print("ON-A   ", r["pair"], r["kind"], "A:", r["a_frozen"], "C:", r["c_confirmed"])
for h in hits:
    if not h["confirmed"]:
        print("UNCONF ", h["pair"], h["kind"], h["family"], h["variant"], f'{h["confirm_successes"]}/{h["confirm_runs"]}', "probe_exec:", h["probe_success_executed"])
