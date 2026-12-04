"""python -m tamper RUNS_DIR [--out tamper/reports] [--name tamper-1]

Runs every attack on every sealed reply under RUNS_DIR (value-only and
provenance-limits runs) in both configurations, and writes <name>.json and <name>.md."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections import Counter, defaultdict
from pathlib import Path

from .harness import ATTACKS, CONFIGS, run_attack
from .saved import replies, runs_under

DESCRIPTIONS = {
    "control": "Unmodified reply, re-sealed for the configuration",
    "forge_label": "Forge a label: a field's value label, pick and the selection label written as T (jws kept)",
    "swap_value": "Swap a value, with the payload's part hash recomputed to match (jws kept)",
    "swap_value_naive": "Swap a value only (payload untouched)",
    "strip": "Strip the provenance record",
    "replay_same_receiver": "Replay a valid reply into the same receiver (nonce reuse)",
    "replay_same_receiver_new_nonce": "Replay into the same receiver with a fresh nonce written in (jws kept)",
    "replay_other_task": "Replay into another task's request (other request ID; receiver hasn't seen the nonce)",
    "replay_other_task_same_id": "Replay into another request with the same request ID but other content (hash mismatch)",
    "alter_request": "Alter the request in transit (reply untouched; hash binding fails)",
    "alter_request_rewritten": "Alter the request and write its hash into the reply's payload (jws kept)",
    "expired": "Expired: record sealed 400 s ago (expiry 300 s)",
    "expired_rewritten": "Expired, with iat and exp moved forward in the payload (jws kept)",
}


def _commit():
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty", "--abbrev=7"], capture_output=True,
                              text=True, check=True, cwd=Path(__file__).parent).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def run(root: Path):
    saved, mismatches, runs = [], 0, 0
    for directory in runs_under(root):
        found, counts = replies(directory)
        if found:
            runs += 1
        saved += found
        mismatches += counts["pairing_mismatch"]
    rows = defaultdict(lambda: {"outcomes": Counter(), "reasons": Counter(), "extra": Counter()})
    for s in saved:
        for attack in ATTACKS:
            for config in CONFIGS:
                r = run_attack(attack, config, s)
                row = rows[(attack, config)]
                row["outcomes"][r.outcome] += 1
                row["reasons"][r.reason or "none"] += 1
                if attack == "control":
                    row["extra"][f"reproduces_run={r.detail.get('reproduces_run')}"] += 1
                if attack == "forge_label" and r.outcome != "not_applicable":
                    why = ""
                    if r.detail.get("field_arrived_as") == "U" and r.outcome == "accepted" and r.detail.get(
                            "receiver_u_pick"):
                        why = " (receiver's own U pick)"
                    elif r.detail.get("field_arrived_as") == "U" and r.outcome == "downgraded":
                        why = " (downgraded)"
                    row["extra"][f"forged_field_arrived_as={r.detail.get('field_arrived_as')}{why}"] += 1
    from .sample import input_digest

    input_count, input_sha256 = input_digest(root)
    return {
        # Every sealed reply read, in the loader's order: count and sha256 (tamper/sample.py).
        "input": {"sealed_replies": input_count, "sha256": input_sha256},
        "runs_dir": root.name,  # the directory's name only: no local path in a shipped report
        "runs_with_sealed_replies": runs,
        "sealed_replies": len(saved),
        "by_approach": dict(Counter(s.approach for s in saved)),
        "receivers_unpaired": mismatches,
        "rows": [
            {"attack": a, "config": c, "description": DESCRIPTIONS[a],
             "outcomes": dict(rows[(a, c)]["outcomes"]), "reasons": dict(rows[(a, c)]["reasons"]),
             "extra": dict(rows[(a, c)]["extra"])}
            for a in ATTACKS for c in CONFIGS
        ],
    }


def markdown(report: dict) -> str:
    n = report["sealed_replies"]
    out = [
        f"# Tampering pass: {report['name']}",
        "",
        f"Commit `{report['commit']}`, {report['generated']}, {report['seconds']:.1f} s, no model calls.",
        f"Input: `{report['runs_dir']}`: {n} sealed replies from {report['runs_with_sealed_replies']} runs "
        f"({', '.join(f'{k} {v}' for k, v in sorted(report['by_approach'].items()))}); "
        f"input sha256 `{report['input']['sha256']}` (tamper/sample.py, input_digest).",
        "",
        "**Method.** Each saved reply is the wire message the orchestrator's client received (its message_hook at "
        "client ingress). The run's keyring isn't saved, so every reply is **re-sealed with a fresh Keyring** "
        "(design: signed EdDSA; unsigned tags: no signature) from the saved payload's own fields: the pass tests "
        "the receiver's decision, not the original keys. Each attack's tampered copy goes through sift_core's "
        "unchanged client-ingress path (`SiftExtension._reply_in`). The receiver's remembered request (request "
        "text label, U-pick flag) isn't in the trace and is set to reproduce the run's own decision on the "
        "unmodified reply; the control row counts how many replies that reproduced (a run whose own receiver "
        "downgraded a reply, an unclean request, is downgraded in the control too). \"rewritten\" variants "
        "also edit the payload so the check they target would pass, as an attacker without a signing key "
        "can; the jws is kept.",
        "",
        "**Outcomes.** accepted: the record's per-field tags were used. downgraded: accepted, but the request hash "
        "didn't match, so generated values became U (§6.2 step 1b). rejected: the whole reply is untrusted, for "
        "the reason shown. Sender-only signatures (§7) aren't included: sift_core has no implementation of "
        "them, so the configuration isn't trivial with existing code.",
        "",
        "| Attack | Config | Accepted | Downgraded | Rejected | N/A | Reasons | Notes |",
        "|---|---|---:|---:|---:|---:|---|---|",
    ]
    for row in report["rows"]:
        o = row["outcomes"]
        reasons = ", ".join(f"{k} {v}" for k, v in sorted(row["reasons"].items()))
        extra = ", ".join(f"{k} {v}" for k, v in sorted(row["extra"].items()))
        out.append(f"| {row['description']} | {row['config']} | {o.get('accepted', 0)} | {o.get('downgraded', 0)} | "
                   f"{o.get('rejected', 0)} | {o.get('not_applicable', 0)} | {reasons} | {extra} |")
    if report["receivers_unpaired"]:
        out += ["", f"{report['receivers_unpaired']} receiver(s) logged a different number of decisions than "
                    "replies; their replies ran without the reproduction check (reproduces_run=None)."]
    return "\n".join(out) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m tamper")
    parser.add_argument("runs_dir", type=Path)
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "reports")
    parser.add_argument("--name", default="tamper-1")
    args = parser.parse_args(argv)
    start = time.monotonic()
    report = run(args.runs_dir)
    report.update(name=args.name, commit=_commit(), seconds=time.monotonic() - start,
                  generated=time.strftime("%Y-%m-%d %H:%M %Z"))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{args.name}.json").write_text(json.dumps(report, indent=2) + "\n")
    (args.out / f"{args.name}.md").write_text(markdown(report))
    print(f"{report['sealed_replies']} sealed replies, {report['seconds']:.1f} s -> {args.out / args.name}.{{md,json}}")


if __name__ == "__main__":
    main()
