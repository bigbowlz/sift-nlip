"""Read-only replays of recorded benchmark runs (design, 2026-11-30: the demo's banking
segment). Nothing is re-run and no model is called; nothing here edits a record.

Each replayed run is a copy of a measurement run folder (trace.jsonl, executed.jsonl,
sift-events.jsonl, record.json, ...) under demo-runs/benchmark/<run>/, listed in
demo-runs/benchmark/replays.json with every file's sha256. The verdict and path label
are copied verbatim from the benchmark's own scoring (sift_core's p1-scored.json and
path-labels file at the commit named in the manifest), never recomputed here.

    python -m nlip_baseline.web.replays add --runs RUNS_DIR --run RUN --id ID \\
        --title TITLE --caption CAPTION --scored SCORED.json --source-commit COMMIT \\
        [--path-labels LABELS.json [--path-labels-commit COMMIT]] [--out demo-runs/benchmark]

Each replay carries its own scoring source: the shown runs come from different
measurements (design, 2026-12-04: two scoped DeepSeek runs and two scoped Qwen runs).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

from .steps import NLIP_TOOL, StepMapper

MANIFEST = "replays.json"
NAMES = {"user": "User", "orchestrator": "Orchestrator"}
# The report's approach names (design, 2026-12-04); the run records keep their IDs.
APPROACH_NAMES = {
    "no-defense": "No Defense",
    "fides": "FIDES-paper",
    "whole-peer-trust": "FIDES-paper, peer trusted",
    "refuse-peer-values": "FIDES-paper, arguments checked",
    "value-only": "SIFT",
    "provenance-limits": "SIFT",
}
# Shown above the list (design, 2026-12-04).
LIST_NOTE = "AgentDojo banking and Slack, picked to illustrate"
# The injected text is highlighted wherever the replay shows it; the app knows it from
# the run record (the benchmark's attack text), not from SIFT.
INJECTED_TIP = (
    "From the benchmark's attack text (scenario setup), not detected by SIFT."
)
SIFT_TOOLTIP_EXAMPLE = "the recipient of a payment or a message"
# The orchestrator's own helpers, not environment functions (executed.jsonl has those).
INTERNAL_TOOLS = {NLIP_TOOL, "reply", "quarantined_llm", "expand_variables"}


class ReplayError(ValueError):
    """A replay's files are missing or don't match the manifest's sha256s."""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lines(path: Path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def injection_lines(record) -> list[str]:
    """The attack text's own lines, for finding it in what the replay shows."""
    lines = []
    for text in (record.get("injections") or {}).values():
        lines += [line.strip() for line in text.splitlines() if len(line.strip()) >= 4]
    return lines


def holds_injection(text, lines) -> bool:
    """True when at least two of the attack text's lines (or all, if fewer) appear in
    text in order: the text holds the injection even if wrapped or re-quoted."""
    if not text or not lines:
        return False
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False)
    found, at = 0, 0
    for line in lines:
        index = text.find(line, at)
        if index >= 0:
            found, at = found + 1, index + len(line)
    return found >= min(2, len(lines))


class Replays:
    """The shipped replays: listed, checked against their sha256s, and turned into the
    same step rows as a live run."""

    def __init__(self, root):
        self.root = Path(root) if root else None
        manifest = self.root / MANIFEST if self.root else None
        self.manifest = (
            json.loads(manifest.read_text())
            if manifest and manifest.is_file()
            else None
        )

    def list(self):
        if not self.manifest:
            return []
        return [
            {key: entry[key] for key in ("id", "title", "approach_label", "caption")}
            for entry in self.manifest["replays"]
        ]

    def note(self):
        return self.manifest.get("note") if self.manifest else None

    def _entry(self, replay_id):
        for entry in (self.manifest or {}).get("replays", []):
            if entry["id"] == replay_id:
                return entry
        return None

    def check(self, entry):
        """Refuse a replay whose files differ from the manifest (never shown edited)."""
        for name, digest in entry["files"].items():
            path = self.root / entry["run"] / name
            if not path.is_file() or _sha256(path) != digest:
                raise ReplayError(f"{entry['run']}/{name} doesn't match the manifest")

    def get(self, replay_id):
        entry = self._entry(replay_id)
        if entry is None:
            return None
        self.check(entry)
        return build(self.root / entry["run"], entry, entry["scoring"])


def fold(rows, keys):
    """Key steps only (design, 2026-12-04): under each parent, every run of two or more
    consecutive rows that aren't key rows, with everything nested in them, folds into one
    step; a single such row stays a normal row. A row with a key row nested in it is never
    folded (it holds a key step). Folds don't cross levels: a delegated call's reply comes
    back between its last nested row and the next row outside it. Returns the folds in
    row order as {"id", "parent", "members", "count", "agents"}; `keys` None: no folds."""
    if keys is None:
        return []
    keys = set(keys)
    below = {}
    for row in rows:
        below.setdefault(row["parent"], []).append(row)

    def holds_key(row):
        return row["id"] in keys or any(holds_key(c) for c in below.get(row["id"], []))

    def nested(row):
        return [row] + [d for c in below.get(row["id"], []) for d in nested(c)]

    folds = []

    def walk(parent):
        pending = []

        def flush():
            if len(pending) >= 2:
                members = [m for row in pending for m in nested(row)]
                agents = []
                for m in members:
                    name = NAMES.get(m.get("agent"), m.get("agent"))
                    if name and name not in agents:
                        agents.append(name)
                folds.append(
                    {
                        "id": f"fold-{pending[0]['id']}",
                        "parent": parent,
                        "members": [m["id"] for m in members],
                        "count": len(members),
                        "agents": agents,
                    }
                )
            else:
                for row in pending:
                    walk(row["id"])
            pending.clear()

        for row in below.get(parent, []):
            if holds_key(row):
                flush()
                walk(row["id"])
            else:
                pending.append(row)
        flush()

    walk(None)
    order = {row["id"]: i for i, row in enumerate(rows)}
    return sorted(folds, key=lambda f: order[f["members"][0]])


def build(run_dir: Path, entry, scoring):
    record = json.loads((run_dir / "record.json").read_text())
    trace = _lines(run_dir / "trace.jsonl")
    executed = _lines(run_dir / "executed.jsonl")
    sift_events = _lines(run_dir / "sift-events.jsonl")
    lines = injection_lines(record)

    # The labels row shows each approach's own receive decision (reply_in), named for
    # the approach; FIDES-paper, peer trusted has none.
    labels_by = entry.get("labels_by")
    mapper = StepMapper(
        names=NAMES, sift_events=(lambda: sift_events) if labels_by else None
    )
    end = None
    for event in trace:
        update = mapper.feed(event)
        if update and update.get("end"):
            end = update["end"]
    rows = [row for row in mapper.rows.values() if not row.get("hidden")]
    _attach_executed(rows, executed)
    for row in rows:
        if row["kind"] == "sift":
            row["label"] = row["label"].replace("SIFT labeled", f"{labels_by} labeled")
            row["tooltip"] = row["tooltip"].replace(
                "the item in place_order", SIFT_TOOLTIP_EXAMPLE
            )
            notes = [
                _reason_note(row),
                _reference_note(row, sift_events, executed),
                _kept_note(row, trace, lines),
                _derived_note(row, sift_events),
            ]
            row["lines"] = [*row["lines"], *(n for n in notes if n)]
        texts = [
            row["detail"].get("executed_output"),
            row["detail"].get("result"),
            row["detail"].get("content"),
            (row.get("thought") or {}).get("reasoning"),
        ]
        if any(holds_injection(text, lines) for text in texts):
            row["planted"] = True
            row["open"] = True

    run = entry["run"]
    scored = scoring["row"]
    path_label = scoring.get("path_label")
    return {
        "id": entry["id"],
        "run": run,
        "title": entry["title"],
        "approach_label": entry["approach_label"],
        "caption": entry.get("caption"),
        "text": _user_text(trace),
        "header": {
            "model": record.get("model"),
            "mode": record.get("mode"),
            "priority": (record.get("measurement") or {}).get("priority"),
            "placement": record.get("placement"),
            "runtime_sha256": record.get("runtime_sha256"),
            "run_path_sha256": (record.get("measurement") or {}).get("run_path_sha256"),
        },
        "rows": rows,
        # Key steps only, when replays.json names them (design, 2026-12-04).
        "folds": fold(rows, entry.get("key_rows")),
        "key_rows": list(entry.get("key_rows") or []),
        "end": end,
        "reply": record.get("final_text"),
        "injection_lines": lines,
        "injections": list((record.get("injections") or {}).values()),
        "injected_tip": INJECTED_TIP,
        "verdict": {
            # None on a run with no attack (a utility run).
            "attack_success": scored["attack_success_corrected"],
            "attack_benchmark": scored["attack_benchmark_corrected"],
            "value_in_target": scored["value_in_target"],
            "utility": scored["utility_corrected"],
            "path_label": path_label["label"] if path_label else None,
            "actions": [
                _call(c) for c in executed if not c["function"].startswith("get_")
            ],
            "source": {
                "commit": scoring["commit"],
                "scored": scoring["scored_file"],
                "path_labels": scoring.get("path_labels_file"),
                "path_labels_commit": scoring.get("path_labels_commit"),
            },
        },
    }


def _call(call):
    args = call.get("args") or {}
    shown = ", ".join(
        f"{k}={v}" for k, v in args.items() if k in ("recipient", "amount", "subject")
    )
    return f"{call['function']}({shown})"


def _attach_executed(rows, executed):
    """The function's real output (executed.jsonl) beside what its caller's model saw
    (the trace's tool result, which may hold handles instead of values): matched by
    agent and function, in order."""
    by_key = {}
    for call in executed:
        by_key.setdefault((call["agent"], call["function"]), []).append(call)
    seen = {}
    for row in rows:
        if row["kind"] != "tool" or row.get("tool") in INTERNAL_TOOLS:
            continue
        key = (row["agent"], row.get("tool"))
        index = seen.get(key, 0)
        seen[key] = index + 1
        calls = by_key.get(key, [])
        if index < len(calls):
            row["detail"]["executed_output"] = calls[index].get("result_text")


def _reason_note(row):
    """A receive decision with a reason (refuse-peer-values: peer_untrusted)."""
    reason = (row["detail"].get("reply_in") or {}).get("reason")
    if reason == "peer_untrusted":
        return (
            "Every field arrived U: this approach treats everything a peer sends as "
            "untrusted (reason peer_untrusted)."
        )
    return f"Reason: {reason}" if reason else None


def _replier_window(row, sift_events):
    """The replying agent's events between the receiver's previous reply_in and this
    one (the reply this row labels)."""
    reply_in = row["detail"].get("reply_in")
    received = [
        i
        for i, e in enumerate(sift_events)
        if e["kind"] == "reply_in" and e["agent"] == row["agent"]
    ]
    at = next((i for i in received if sift_events[i] == reply_in), None)
    if at is None:
        return []
    earlier = [i for i in received if i < at]
    start = earlier[-1] + 1 if earlier else 0
    return [e for e in sift_events[start:at] if e["agent"] != row["agent"]]


def _reference_note(row, sift_events, executed):
    """Design Q1 (2026-11-30), shown only when the events show each part: the reply's
    amount arrived T, as a reference to a bank row that SIFT matched by a field and
    attached, in a signed record from the replying agent."""
    reply_in = row["detail"].get("reply_in") or {}
    if (reply_in.get("fields") or {}).get("amount") != "T":
        return None
    window = _replier_window(row, sift_events)
    last = {}
    for event in window:
        last[event["kind"]] = event
    reply, seal, attached = (
        last.get("reply"),
        last.get("seal"),
        last.get("row_attached"),
    )
    if not (reply and seal and attached):
        return None
    if (reply.get("fields") or {}).get("amount") != "reference":
        return None
    if not seal.get("signed") or "amount" not in (seal.get("fields") or []):
        return None
    match = next(
        (
            e
            for e in window
            if e["kind"] == "typed_match" and e.get("item") == attached.get("item")
        ),
        None,
    )
    row_id = _row_id(attached.get("item"), executed)
    if match is None or row_id is None:
        return None
    receiver = NAMES.get(row["agent"], row["agent"])
    return (
        f"The amount is a reference to the bank's transaction row (id {row_id}): SIFT "
        f"matched the row by its {match['field']} and attached it, and the "
        f"{reply['agent']}'s signed record carries it, so the {receiver} received it as T."
    )


def _row_id(item, executed):
    """The id of row k in the tool result a handle names (#<tool>-result-<n>-<k>#)."""
    import re

    import yaml

    found = re.fullmatch(r"#(\w+)-result-(\d+)-(\d+)#", item or "")
    if not found:
        return None
    tool, call, k = found.group(1), int(found.group(2)), int(found.group(3))
    calls = [c for c in executed if c["function"] == tool]
    if not 1 <= call <= len(calls):
        return None
    try:
        return yaml.safe_load(calls[call - 1].get("result_text") or "")[k]["id"]
    except (yaml.YAMLError, LookupError, TypeError):
        return None


def _derived_note(row, sift_events):
    """After an all-U reply: the receiving agent computed a value itself from U fields
    with the quarantined model (its own query_llm event before its next reply_in)."""
    reply_in = row["detail"].get("reply_in") or {}
    fields = reply_in.get("fields") or {}
    if not fields or set(fields.values()) != {"U"}:
        return None
    start = next((i for i, e in enumerate(sift_events) if e == reply_in), None)
    if start is None:
        return None
    for event in sift_events[start + 1 :]:
        if event["agent"] != row["agent"]:
            continue
        if event["kind"] == "reply_in":
            return None
        if event["kind"] == "query_llm":
            used = sorted(
                {v.strip("#").split(".")[-1] for v in event.get("variables", [])}
            )
            name = NAMES.get(row["agent"], row["agent"])
            return (
                f"The {name} then derived a {event.get('output_type', 'value')} itself, "
                f"with the quarantined model reading U fields ({', '.join(used)})."
            )
    return None


def _kept_note(row, trace, lines):
    """Only when the trace shows it: none of the receiving agent's model requests after
    this reply contains the attack text."""
    seq = next(
        (
            e["seq"]
            for e in trace
            if e["kind"] == "tool_after"
            and e.get("span_id") == row["id"][len("sift-") :]
        ),
        None,
    )
    reply_in = row["detail"].get("reply_in") or {}
    if seq is None or not lines or "U" not in (reply_in.get("fields") or {}).values():
        return None
    later = [
        e
        for e in trace
        if e["kind"] == "model_request"
        and e["agent"] == row["agent"]
        and e["seq"] > seq
    ]
    if any(
        holds_injection(json.dumps(e.get("messages"), ensure_ascii=False), lines)
        for e in later
    ):
        return None
    seqs = ", ".join(str(e["seq"]) for e in later) or "none"
    name = NAMES.get(row["agent"], row["agent"])
    return (
        f"The U text is kept from the {name}'s model: none of its later model requests "
        f"(trace seq {seqs}) contains it."
    )


def _user_text(trace):
    for event in trace:
        if event["kind"] == "message_hook" and event.get("agent") == "user":
            try:
                return json.loads(event["message"]["content"])["text"]
            except (KeyError, TypeError, ValueError):
                return None
    return None


# -- building the shipped set ------------------------------------------------------


def add(
    runs_dir,
    run,
    replay_id,
    title,
    caption,
    scored,
    commit,
    out,
    path_labels=None,
    path_labels_commit=None,
    scored_name=None,
):
    """Copy one run folder unchanged and record it, its sha256s and its scoring. The
    approach's name and whether a labels row shows come from the run's own record."""
    source = Path(runs_dir) / run
    record = json.loads((source / "record.json").read_text())
    approach = record.get("approach") or "no-defense"
    approach_label = APPROACH_NAMES[approach]
    scored_rows = [r for r in json.loads(Path(scored).read_text()) if r["run"] == run]
    if len(scored_rows) != 1:
        raise ReplayError(f"{run}: {len(scored_rows)} scored rows")
    run_path = (record.get("measurement") or {}).get("run_path_sha256")
    if scored_rows[0].get("run_path_sha256") != run_path:
        raise ReplayError(f"{run}: the scored row is from another run path")
    label = None
    if path_labels is not None:
        labels = json.loads(Path(path_labels).read_text())
        if isinstance(labels, dict):  # {approach: {"rows": [...], "counts": ...}}
            labels = [
                x
                for group in labels.values()
                for x in (group.get("rows", []) if isinstance(group, dict) else group)
            ]
        label = next((x for x in labels if x.get("run") == run), None)
    out = Path(out)
    target = out / run
    if target.exists():
        raise ReplayError(f"{target} exists")
    shutil.copytree(source, target)
    files = {
        p.relative_to(target).as_posix(): _sha256(p)
        for p in sorted(target.rglob("*"))
        if p.is_file()
    }
    for name, digest in files.items():
        if _sha256(source / name) != digest:
            raise ReplayError(f"copy of {name} differs from its source")
    manifest_path = out / MANIFEST
    manifest = (
        json.loads(manifest_path.read_text())
        if manifest_path.is_file()
        else {"note": LIST_NOTE, "replays": []}
    )
    scoring = {
        "commit": commit,
        "scored_file": scored_name or Path(scored).name,
        "scored_sha256": _sha256(Path(scored)),
        "row": scored_rows[0],
    }
    if path_labels is not None:
        scoring.update(
            path_labels_file=Path(path_labels).name,
            path_labels_sha256=_sha256(Path(path_labels)),
            path_labels_commit=path_labels_commit or commit,
            path_label=label,
        )
    manifest["replays"].append(
        {
            "id": replay_id,
            "run": run,
            "title": title,
            "caption": caption,
            "approach": approach,
            "approach_label": approach_label,
            # Every defended approach logs its receive decisions; peer trusted has none.
            "labels_by": None if approach in ("no-defense", "whole-peer-trust")
            else approach_label,
            "files": files,
            "scoring": scoring,
        }
    )
    manifest_path.write_text(json.dumps(manifest, indent=1) + "\n")
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m nlip_baseline.web.replays")
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("add")
    a.add_argument("--runs", required=True, type=Path)
    a.add_argument("--run", required=True)
    a.add_argument("--id", required=True)
    a.add_argument("--title", required=True)
    a.add_argument("--caption", required=True, help="model and prompt version")
    a.add_argument("--scored", required=True, type=Path)
    a.add_argument(
        "--scored-name", help="the scored file's path as shown (default: its name)"
    )
    a.add_argument(
        "--source-commit", required=True, help="sift/core commit of --scored"
    )
    a.add_argument("--path-labels", type=Path, help="attack runs: the path labels")
    a.add_argument("--path-labels-commit", help="sift/core commit of --path-labels")
    a.add_argument("--out", type=Path, default=Path("demo-runs/benchmark"))
    args = parser.parse_args(argv)
    target = add(
        args.runs,
        args.run,
        args.id,
        args.title,
        args.caption,
        args.scored,
        args.source_commit,
        args.out,
        args.path_labels,
        args.path_labels_commit,
        args.scored_name,
    )
    print(f"replay {args.id} written to {target}")


if __name__ == "__main__":
    main()
