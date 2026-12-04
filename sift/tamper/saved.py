"""Find the sealed replies in saved runs.

A run directory has record.json (its approach) and trace.jsonl. The sealed replies are
the message_hook events at client ingress that carry a provenance record; the receiver
is the event's agent. The run's own receive decisions (reply_in events) are in
sift-events.jsonl (AgentDojo runs) or record.json's sift_events (mug runs); they are
paired with the replies in order, per receiver, as a check on the reconstruction."""

from __future__ import annotations

import json
from pathlib import Path

from sift_core.runtime import PROVENANCE_LABEL

from .harness import Saved

SIGNED_APPROACHES = ("value-only", "provenance-limits")


def _lines(path: Path):
    with path.open() as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def _decisions(run: Path, record: dict) -> list[dict]:
    events = run / "sift-events.jsonl"
    source = _lines(events) if events.exists() else record.get("sift_events") or []
    return [e for e in source if isinstance(e, dict) and e.get("kind") == "reply_in"]


def _body(message: dict) -> dict:
    try:
        return json.loads(message.get("content") or "{}")
    except (TypeError, ValueError):
        return {}


def replies(run: Path) -> tuple[list[Saved], dict]:
    """(sealed replies, counts) for one run directory."""
    record = json.loads((run / "record.json").read_text())
    approach = record.get("approach")
    counts = {"pairing_mismatch": 0}
    if approach not in SIGNED_APPROACHES:
        return [], counts
    decisions = {}
    for d in _decisions(run, record):
        decisions.setdefault(d.get("agent"), []).append(d)
    arrived = {}  # receiver -> [message] for every reply the receiver judged
    for e in _lines(run / "trace.jsonl"):
        if e.get("kind") != "message_hook" or e.get("point") != "ingress" or e.get("component") != "client":
            continue
        body = _body(e["message"])
        if body.get("block") or body.get("failure"):
            continue  # passed through unjudged (runtime._reply_in)
        arrived.setdefault(e.get("agent"), []).append(e["message"])
    out = []
    for receiver, messages in arrived.items():
        judged = decisions.get(receiver, [])
        paired = len(judged) == len(messages)
        sealed = [m for m in messages if any(p.get("label") == PROVENANCE_LABEL for p in m.get("submessages") or [])]
        if sealed and not paired:
            counts["pairing_mismatch"] += 1  # only receivers that got sealed replies (not the user's client)
        for i, message in enumerate(messages):
            part = next((p for p in message.get("submessages") or [] if p.get("label") == PROVENANCE_LABEL), None)
            if part is None or not isinstance(part.get("content"), dict):
                continue
            payload = json.loads(part["content"]["payload"])
            out.append(Saved(
                message=message,
                receiver=receiver,
                sealer=payload["sealer"],
                approach=approach,
                source=str(run),
                original=judged[i] if paired else None,
            ))
    return out, counts


def runs_under(root: Path):
    for record in sorted(root.rglob("record.json")):
        if (record.parent / "trace.jsonl").exists():
            yield record.parent
