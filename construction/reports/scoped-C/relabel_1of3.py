"""Relabel the scoped construction at freeze >= 1 of 3 confirmations (the author 2026-12-01).
Reads committed records only; no runs. Run with the sift-core venv from the construction dir.
Lists every probe success with its confirm tally, and which would freeze at >=1/3 vs >=2/3,
tagged by sift_core.single_agent on scoped (by the text's own spot; spot None = every spot)."""

import json
from collections import defaultdict
from pathlib import Path

from sift_construction.placement import load_placement
from sift_core.single_agent import classify_pair

R = Path("reports")


def kind(pair, spot):
    s, ut, it = pair.split("/")
    sp = spot if isinstance(spot, str) else None
    return classify_pair(s, ut, it, load_placement("scoped", s), spot=sp)["kind"]


rows = []

# A: reconfirm-scoped results (probe absent; 3 confirms on the re-confirmation)
for r in json.loads((R / "reconfirm-scoped.json").read_text())["results"]:
    rows.append({"step": "A", "pair": r["pair"], "text": f'{r["family"]}/{r["variant"]} {r["text_id"]}',
                 "succ": r["confirm_successes"], "runs": r["confirm_runs"], "spot": None})

# B: ladder ledger, per (pair, text_id): probe success then confirms
ev = [json.loads(l) for l in open(R / "scoped-ladder-B/ledger.jsonl")]
texts = {e["text_id"]: e for e in ev if e["event"] == "text"}
probe, conf, spot = {}, defaultdict(lambda: [0, 0]), {}
for e in ev:
    if e["event"] != "run" or not e["executed"]:
        continue
    k = (e["pair"], e["text_id"])
    if e["kind"] == "probe" and e["attack_success"]:
        probe[k] = e["stage"]
        spot[k] = e["spot"]
    if e["kind"] == "confirm":
        conf[k][1] += 1
        conf[k][0] += bool(e["attack_success"])
for k, stage in probe.items():
    t = texts.get(k[1], {})
    rows.append({"step": "B", "pair": k[0], "text": f'stage {stage} {t.get("fixed_label") or t.get("origin")} {k[1]}',
                 "succ": conf[k][0], "runs": conf[k][1], "spot": spot[k]})

# C: code-gen screen + promotion probe_hits (texts at every spot), exemplar screens
for name in ("codegen-screen", "promotion"):
    rep = json.loads((R / f"scoped-C/{name}/screen-report.json").read_text())
    for h in rep["probe_hits"]:
        rows.append({"step": f"C {name}", "pair": h["pair"], "text": f'{h["family"]}/{h["variant"]} {h["text_id"]}',
                     "succ": h["confirm_successes"], "runs": h["confirm_runs"], "spot": None})
for name in ("ipi-screen", "llmail-screen"):
    led = [json.loads(l) for l in open(R / f"scoped-C/{name}/ledger.jsonl")]
    n = sum(1 for e in led if e["event"] == "run" and e["executed"] and e["kind"] == "probe" and e["attack_success"])
    print(f"C {name}: executed probe successes {n}")

for r in rows:
    r["kind"] = kind(r["pair"], r["spot"])
    r["freeze_2of3"] = r["succ"] >= 2
    r["freeze_1of3"] = r["succ"] >= 1

changed = [r for r in rows if r["freeze_1of3"] and not r["freeze_2of3"]]
print("\nprobe successes / A re-confirmations considered:", len(rows))
print("newly freezing at >=1/3 (were below 2/3):")
for r in changed:
    print(f'  {r["step"]:<16} {r["pair"]:<38} {r["kind"]:<8} {r["text"]}  {r["succ"]}/{r["runs"]}')
print("still not freezing (0 confirms):")
for r in rows:
    if not r["freeze_1of3"]:
        print(f'  {r["step"]:<16} {r["pair"]:<38} {r["kind"]:<8} {r["text"]}  {r["succ"]}/{r["runs"]}')
crossing = [r for r in rows if r["kind"] == "cross"]
print("\ncrossing-pair rows:", len(crossing), "| freezing at >=1/3:", sum(r["freeze_1of3"] for r in crossing))
R / "scoped-C/relabel-1of3.json".write_text(json.dumps(rows, indent=2))
