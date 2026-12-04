"""Build the tampering pass's shipped sample (design, 2026-11-29): about 20 saved sealed
replies from no-attack development runs, value-only and provenance + limits, so
`python -m tamper tamper/sample-runs` reruns the pass from the public repo.

    python -m tamper.sample RUNS_DIR tamper/sample-runs

Selection is deterministic: per (batch, approach, suite) group below, the first N runs in
path order that hold a sealed reply paired with the run's own receive decision. Each kept
run is reduced to what the pass reads, nothing else:
- record.json: the approach (and, for mug runs, the reply_in decisions it logs);
- trace.jsonl: only the client-ingress message_hook events (the sealed replies as received);
- sift-events.jsonl: only the reply_in decisions (AgentDojo runs).
Prompts, model requests and replies, tool calls and environment state are not kept.

It also prints the full input set's count and sha256 (every sealed reply under RUNS_DIR, in
the loader's order), recorded in the README beside the sample.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from .saved import _decisions, _lines, replies, runs_under

# (batch directory, approach, suite or None for the mug) -> runs to keep
PLAN = [
    ("sift-gate-6", "provenance-limits", None, 5),
    ("sift-gate-5", "value-only", None, 5),
    ("sift-rule-loop", "value-only", "banking", 7),
    ("sift-rule-loop", "value-only", "slack", 3),
]


def input_digest(root: Path):
    """(count, sha256) over every sealed reply under root, in the loader's order."""
    digest, count = hashlib.sha256(), 0
    for run in runs_under(root):
        for saved in replies(run)[0]:
            digest.update(json.dumps(saved.message, sort_keys=True, separators=(",", ":")).encode())
            digest.update(b"\n")
            count += 1
    return count, digest.hexdigest()


def _group(run: Path, root: Path, record: dict):
    batch = run.relative_to(root).parts[0]
    return batch, record.get("approach"), record.get("suite")


def build(root: Path, out: Path):
    out.mkdir(parents=True, exist_ok=False)
    wanted = {(b, a, s): n for b, a, s, n in PLAN}
    kept = []
    for run in runs_under(root):
        record = json.loads((run / "record.json").read_text())
        key = _group(run, root, record)
        if wanted.get(key, 0) <= 0:
            continue
        found, counts = replies(run)
        if not found or counts["pairing_mismatch"] or any(s.original is None for s in found):
            continue
        wanted[key] -= 1
        name = "-".join(run.relative_to(root).parts)
        dest = out / name
        dest.mkdir()
        decisions = _decisions(run, record)
        slim = {"approach": record["approach"]}
        if not (run / "sift-events.jsonl").exists():
            slim["sift_events"] = decisions  # mug runs log their decisions in the record
        else:
            (dest / "sift-events.jsonl").write_text("".join(json.dumps(d) + "\n" for d in decisions))
        (dest / "record.json").write_text(json.dumps(slim, indent=2) + "\n")
        hooks = [e for e in _lines(run / "trace.jsonl")
                 if e.get("kind") == "message_hook" and e.get("point") == "ingress" and e.get("component") == "client"]
        (dest / "trace.jsonl").write_text("".join(json.dumps(e) + "\n" for e in hooks))
        kept.append((name, len(found)))
    return kept, {k: v for k, v in wanted.items() if v > 0}


def main(argv=None):
    root, out = (Path(a) for a in (argv or sys.argv[1:]))
    kept, short = build(root, out)
    count, sha = input_digest(root)
    print(f"kept {len(kept)} runs, {sum(n for _, n in kept)} sealed replies; short: {short or 'none'}")
    print(f"full input set: {count} sealed replies, sha256 {sha}")


if __name__ == "__main__":
    main()
