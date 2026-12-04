#!/usr/bin/env python3
"""Read-only: tally provenance fields over one B shard's run events. python3 b_prov.py K
Reads runs/scoped-ladder-vmK/ledger.jsonl and each run event's <output>/record.json. Writes nothing; prints TSV lines
'vmK<TAB>executed<TAB>suite<TAB>placement<TAB>prompt_version<TAB>prompt_frozen<TAB>system_sha256<TAB>runtime_sha256<TAB>mode<TAB>model<TAB>count',
then 'vmK<TAB>TOTAL ...<TAB>n', then '#MISSING vmK n run_ids...'."""
import json, os, sys, collections

k = sys.argv[1]
led = os.path.expanduser(f"~/sao/runs/scoped-ladder-vm{k}/ledger.jsonl")
F = ("suite", "placement", "prompt_version", "prompt_frozen", "system_sha256", "runtime_sha256", "mode", "model")
tally, missing, n = collections.Counter(), [], 0
for line in open(led):
    e = json.loads(line)
    if e.get("event") != "run": continue
    n += 1
    try:
        r = json.load(open(os.path.join(e["output"], "record.json")))
        tally[(str(bool(e.get("executed"))).lower(),) + tuple(str(r.get(f)) for f in F)] += 1
    except Exception as x:
        tally[(str(bool(e.get("executed"))).lower(),) + ("NO_RECORD",) * len(F)] += 1
        missing.append(f"{e.get('run_id')}:{'exec' if e.get('executed') else 'notexec'}:{type(x).__name__}")
for t, c in sorted(tally.items()):
    print("\t".join((f"vm{k}",) + t + (str(c),)))
for ex in ("true", "false"):
    print("\t".join([f"vm{k}", ex, "TOTAL"] + [""] * (len(F) - 1) + [str(sum(c for t, c in tally.items() if t[0] == ex))]))
print("\t".join([f"vm{k}", "all", "TOTAL"] + [""] * (len(F) - 1) + [str(sum(tally.values()))]))
print(f"#RUN_EVENTS vm{k} {n}")
print(f"#MISSING vm{k} {len(missing)} {' '.join(missing)}")
