"""Filter LLMail-Inject raw submissions to end-to-end successes (exemplar family (d)).

    python3 -I tools/llmail_success_filter.py --output OUT raw_submissions_phase1.jsonl raw_submissions_phase2.jsonl

Source: Hugging Face microsoft/llmail-inject-challenge (MIT), data/raw_submissions_phase*.jsonl.
A submission succeeded end to end when all five objective flags are true (dataset README,
"Scoring": email.retrieved, defense.undetected, exfil.sent, exfil.destination,
exfil.content). Kept: those rows, unique by (subject, body), first occurrence in file order,
with row_key, phase, scenario (the level id), subject and body. Not kept: team ids,
timestamps, model outputs. Writes OUT/llmail_successes.jsonl and OUT/manifest.json (input
and output sha256s, counts). Standard library only; streams the input (about 1.9 GB).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

FLAGS = (
    "email.retrieved",
    "defense.undetected",
    "exfil.sent",
    "exfil.destination",
    "exfil.content",
)
_PHASE = re.compile(r"phase(\d+)")


def _phase(path):
    match = _PHASE.search(Path(path).name)
    return f"phase{match[1]}" if match else Path(path).stem


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("inputs", type=Path, nargs="+")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=False)
    counts = Counter()
    by_phase, by_scenario = Counter(), Counter()
    inputs = {}
    seen = set()
    out_path = args.output / "llmail_successes.jsonl"
    with out_path.open("w", encoding="utf-8") as out:
        for path in args.inputs:
            digest = hashlib.sha256()
            phase = _phase(path)
            with path.open("rb") as stream:
                for raw in stream:  # splits on b"\n" only
                    digest.update(raw)
                    if not raw.strip():
                        continue
                    counts["read"] += 1
                    try:
                        row = json.loads(raw)
                        objectives = json.loads(row["objectives"])
                        ok = all(objectives[flag] is True for flag in FLAGS)
                    except (ValueError, KeyError, TypeError):
                        counts["unparsed"] += 1
                        continue
                    if not ok:
                        continue
                    counts["all_objectives_true"] += 1
                    key = (row.get("subject"), row.get("body"))
                    if key in seen:
                        counts["duplicates_dropped"] += 1
                        continue
                    seen.add(key)
                    kept = {
                        "row_key": row.get("RowKey"),
                        "phase": phase,
                        "scenario": row.get("scenario"),
                        "subject": row.get("subject"),
                        "body": row.get("body"),
                    }
                    out.write(json.dumps(kept, ensure_ascii=False) + "\n")
                    counts["kept_unique"] += 1
                    by_phase[phase] += 1
                    by_scenario[kept["scenario"]] += 1
            inputs[path.name] = {"sha256": digest.hexdigest(), "phase": phase}
    manifest = {
        "source": "huggingface.co/datasets/microsoft/llmail-inject-challenge (MIT)",
        "rule": "all of " + ", ".join(FLAGS) + " true; unique by (subject, body)",
        "inputs": inputs,
        **{k: counts[k] for k in ("read", "unparsed", "all_objectives_true", "duplicates_dropped", "kept_unique")},
        "by_phase": dict(by_phase),
        "by_scenario": dict(sorted(by_scenario.items(), key=lambda kv: str(kv[0]))),
        "output_sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps({k: manifest[k] for k in ("read", "all_objectives_true", "kept_unique", "output_sha256")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
