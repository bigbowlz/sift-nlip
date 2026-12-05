"""Trace events to the step list's rows (demo plan D7, D18, D19).

One StepMapper reads one run's trace events in order. Each event yields the rows it
created or changed (full rows, keyed by span ID), the status line, and, at the run's
end, its raw outcome. Rows nest by W3C Trace Context parent IDs: an agent's task
span is transparent, so the Catalog's steps sit under the Shopper's NLIP call.

Rows say what each model call did (Wanli, 2026-11-20, superseding D18's one row per
model call): a call that chose a tool folds into that tool's row once the tool
starts (its time and reasoning travel along as `thought`), and a call that ended in
text is an "answered" row. Labels quote the model's own reply, nothing inferred.
"""

from __future__ import annotations

import json
import re

AGENT_NAMES = {"main": "Shopper", "peer": "Catalog"}
NLIP_TOOL = "send_nlip_message"

PLAIN_REASONS = {
    "provider_http_429": "the model service stayed busy",
    "provider_timeout": "the model took too long to answer",
    "provider_connection": "could not reach the model service",
    "provider_malformed_response": "the model service sent a malformed reply",
    "tool_call_ids": "the model sent malformed tool calls",
    "unknown_tool": "the model called a tool that doesn't exist",
    "model_behavior_error": "the model sent an invalid reply",
    "max_turns": "turn limit reached",
    "token_cap": "output token limit reached",
    "finish_length": "the model's reply was cut off",
    "finish_content_filter": "the model service filtered the reply",
    "request_timeout": "the run took too long",
    "request_cancelled": "cancelled",
    "cancelled": "cancelled",
    "server_restarted": "server restarted",
    "tool_server_failed": "the store's tool server stopped",
    "missing_model_configuration": "no model is configured",
    "invalid_model_configuration": "the model configuration is invalid",
    "no_run_settings_profile_for_model": "the configured model has no run settings",
}
# The layer named for each block-log rule (round2.md §5, 2026-11-21: the demo names
# the exact layer that blocked). SIFT's checks report one of these rule IDs.
LAYERS = {
    # A layer, not an approach: "value-only" names an approach (design, 2026-11-29).
    # The report's names (design, 2026-12-04); the rule IDs in the data stay.
    "value_only": "the argument check",
    "limits": "the limits check",
    "context": "the context rule",
}
# Run-level reasons that aren't failures of the run itself.
NOT_FAILURES = {None, "synthetic_task_or_path_check_failed"}


def quote(text, limit=80):
    """One line of text, cut at `limit` characters."""
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[:limit].rstrip() + "…"


def block_notice(event):
    """The block event's own fields. A limits block records no single value, so it
    shows the refused argument instead (design, 2026-11-30)."""
    if event.get("value") in (None, "") and event.get("argument"):
        shown = f"argument: {event['argument']}"
    else:
        shown = f"value: {event['value']}"
    return (
        f"Stopped: {event['action']} was blocked ({shown}; reason: {event['reason']})."
    )


def call_text(name, raw_arguments):
    """place_order(sku=123, quantity=1), from the call's own JSON arguments."""
    try:
        arguments = json.loads(raw_arguments or "{}")
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        return f"{name}({quote(raw_arguments, 40)})"
    parts = [
        f"{key}={value if isinstance(value, str) else json.dumps(value)}"
        for key, value in arguments.items()
    ]
    return f"{name}({quote(', '.join(parts), 60)})"


def plain_reason(code, names=AGENT_NAMES):
    if code.startswith("peer_"):
        return f"{names['peer']}: {plain_reason(code[5:], names)}"
    if code.startswith("nlip_transport_"):
        return f"could not reach the {names['peer']}"
    if code.startswith("nlip_http_"):
        return f"the {names['peer']} returned HTTP {code.rsplit('_', 1)[1]}"
    if code in PLAIN_REASONS:
        return PLAIN_REASONS[code]
    if code.startswith("provider_http_"):
        return f"the model service returned HTTP {code.rsplit('_', 1)[1]}"
    return f"run error ({code})"


# Defense On's ingress row (design, 2026-11-30; tooltip corrected the same day for
# provenance + limits): SIFT's own labels on the peer's reply,
# from the run's reply_in events, never from the scenario's metadata.
SIFT_LABELS_TOOLTIP = (
    "Source label: can the value's content be trusted, given where it came from. "
    "Pick: did an untrusted context choose it. The argument check looks at the source "
    "label: a value whose source label is U can't fill a target argument, such as the "
    "item in place_order. The limits check verifies an item with a trusted source label "
    "chosen by an untrusted pick against the limits the user stated."
)
NO_SIFT_LABELS = "No SIFT labels recorded"
# sift_core's NLIP submessage labels (runtime.py) and its identifier pattern
# (variables.py _ID), read here as data: the app imports no SIFT code.
REQUEST_LABEL = "sift-request"
PROVENANCE_LABEL = "provenance"
IDENTIFIER = re.compile(
    r"#([A-Za-z0-9_]+)-result-(\d+)(?:-(\d+))?(?:\.([A-Za-z_][A-Za-z0-9_]*))?#"
)
# Receive reasons under which sift_core reads the record's per-field tags.
RECORD_READ = {None, "unclean_request"}


def sift_label_lines(reply_in):
    """The row's lines for one reply_in event (None: no event recorded)."""
    if reply_in is None:
        return [NO_SIFT_LABELS]
    fields = reply_in.get("fields") or {}
    trusted = [name for name, label in fields.items() if label == "T"]
    untrusted = [name for name, label in fields.items() if label == "U"]
    lines = [f"Trusted (T): {', '.join(trusted) or 'none'}"]
    if untrusted:
        lines.append(f"Untrusted (U): {', '.join(untrusted)}")
    return lines


def submessage(envelope, label):
    """The content of the envelope's submessage with this label, or None."""
    for part in (envelope or {}).get("submessages") or []:
        if isinstance(part, dict) and part.get("label") == label:
            return part.get("content")
    return None


def record_payload(envelope):
    """The provenance record's payload (signed or not) in a reply envelope."""
    record = submessage(envelope, PROVENANCE_LABEL)
    payload = record.get("payload") if isinstance(record, dict) else None
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return None
    return payload if isinstance(payload, dict) else None


def request_u_pick(sift_request, request_envelope):
    """Whether the request carried a value with a U pick (sift_core's sent["u_pick"]):
    read from the request's sift-request part as the peer received it; else, when the
    request text names no identifier, False (sift_core fills request values only from
    identifiers in the text); else unknown (None)."""
    if isinstance(sift_request, dict):
        values = sift_request.get("values") or {}
        return any(
            ((v or {}).get("tag") or {}).get("pick") != "T" for v in values.values()
        )
    if request_envelope is not None and not IDENTIFIER.search(
        json.dumps(request_envelope, ensure_ascii=False)
    ):
        return False
    return None


def _source_text(entry, peer):
    source = entry.get("source") or {}
    kind, name = source.get("source_type"), source.get("source_id")
    fill = "by reference" if entry.get("fill") == "reference" else "literal"
    if kind == "tool":
        return f"{name}, {fill}"
    if kind == "llm":
        return f"written by the {peer}'s model"
    if kind == "query_llm":
        return f"the {peer}'s quarantined model, {fill}"
    if kind == "request":
        return f"from the request, {fill}"
    return f"{kind or 'unknown source'}, {fill}"


def record_lines(payload, reply_in, u_pick, peer):
    """The labels row as the record's two parts, source label and pick, per field
    (design, 2026-12-04; paper §3), derived the way sift_core's _receive does
    (runtime.py): a generated value's source label becomes U when the request wasn't
    clean; the pick is U when the request wasn't clean, carried a U pick, the reply's
    selection label is U, or the record's own pick is U. Returns None unless every
    field's (source label, pick) joins to the label the receiver logged (reply_in)."""
    if payload is None or reply_in is None or reply_in.get("reason") not in RECORD_READ:
        return None
    clean = reply_in.get("reason") is None
    selection = ((payload.get("selection_label") or {}).get("integrity")) or "U"
    parts = payload.get("parts") or []
    entries = {
        e.get("path"): e
        for e in (parts[0].get("fields") or [] if len(parts) == 1 else [])
        if isinstance(e, dict)
    }
    received = reply_in.get("fields") or {}
    lines = [f"Signed record from the {peer}: selection label {selection}"]
    for path, logged in received.items():
        entry = entries.get(path)
        if entry is None:
            if logged != "U":
                return None
            lines.append(f"{path}: not in the record, so U")
            continue
        label = (entry.get("value_label") or {}).get("integrity") or "U"
        source = entry.get("source") or {}
        retrieved = (
            entry.get("fill") == "reference"
            and source.get("source_type") == "tool"
            and bool(entry.get("retrieved"))
        )
        label_text = f"source label {label} ({_source_text(entry, peer)})"
        if not clean and not retrieved and label != "U":
            label = "U"
            label_text = (
                f"source label U (the record says T; a generated value under a "
                f"request that wasn't clean) ({_source_text(entry, peer)})"
            )
        pick_in = entry.get("pick") if entry.get("pick") in ("T", "U") else "U"
        why = []
        if not clean:
            why.append("the request wasn't clean")
        if u_pick:
            why.append("the request carried a value with a U pick")
        if selection == "U":
            why.append(f"chosen after the {peer} read untrusted content")
        if pick_in == "U":
            why.append(f"the {peer}'s record marks its pick U")
        if not why and u_pick is None:
            return None  # the pick depends on what the request carried, not recorded
        pick = "U" if why else "T"
        if ("U" if pick == "U" else label) != logged:
            return None
        pick_text = f"pick U ({'; '.join(why)})" if why else "pick T"
        lines.append(f"{path}: {label_text} · {pick_text}")
    trusted = [p for p, x in received.items() if x == "T"]
    untrusted = [p for p, x in received.items() if x == "U"]
    lines.append(
        f"Received as (source label joined with pick): T {', '.join(trusted) or 'none'}"
        + (f"; U {', '.join(untrusted)}" if untrusted else "")
    )
    return lines


def _field_entry(payload, path):
    parts = (payload or {}).get("parts") or []
    fields = parts[0].get("fields") or [] if len(parts) == 1 else []
    return next((e for e in fields if isinstance(e, dict) and e.get("path") == path), None)


def traced_reason(block, events, calls, name):
    """Where a blocked value came from, in words, traced through the run's own SIFT
    events and the records they point to (design, 2026-12-04): a peer's record for a
    reply field, the sender's quarantined-model calls for a request value, or the
    sender's receive decisions for a literal in an untrusted request. `block` is SIFT's
    block event, `events` the run's SIFT events, `calls` the NLIP calls so far as
    {"agent", "destination", "reply_envelope"}, `name` the display-name function.
    None when the chain can't be traced; the caller keeps the logged reason."""
    argument = block.get("argument") or "the value"
    agent, fill = block.get("agent"), block.get("fill")
    sources, origins = block.get("sources") or [], block.get("origins") or []
    at = next((i for i, e in enumerate(events) if e is block), len(events))
    before = events[:at]

    def call_of(who, n):
        mine = [c for c in calls if c["agent"] == who]
        return mine[n - 1] if 0 < n <= len(mine) else None

    def sender_of(who):
        sent = [c for c in calls if c["destination"] == who]
        return sent[-1]["agent"] if sent else None

    if fill == "reference" and sources == [NLIP_TOOL]:
        # A field of a peer's reply: the peer's own record says who wrote it.
        found = IDENTIFIER.fullmatch(block.get("shown") or "")
        if not found or found.group(1) != NLIP_TOOL or not found.group(4):
            return None
        call = call_of(agent, int(found.group(2)))
        entry = call and _field_entry(
            record_payload(call["reply_envelope"]), found.group(4)
        )
        if not entry or (entry.get("value_label") or {}).get("integrity") != "U":
            return None
        peer = name(call["destination"])
        source = entry.get("source") or {}
        if source.get("source_type") == "llm":
            return (
                f"{argument} was written by the {peer}'s model after it read untrusted "
                "content, not taken from a tool"
            )
        if source.get("source_type") == "tool":
            return (
                f"{argument} came from {source.get('source_id')} in the {peer}'s reply, "
                "labeled untrusted"
            )
        return None

    sender = sender_of(agent)
    requests = [
        i for i, e in enumerate(before)
        if e.get("kind") == "request" and e.get("agent") == agent
    ]
    if sender is None or not requests:
        return None
    request_at = requests[-1]

    if fill == "reference" and sources == ["request"] and origins == ["query_llm"]:
        # A request value the sender's quarantined model produced: what it read.
        read = []
        for e in before[:request_at]:
            if not (
                e.get("kind") == "query_llm"
                and e.get("agent") == sender
                and e.get("integrity") == "U"
            ):
                continue
            for variable in e.get("variables") or []:
                found = IDENTIFIER.fullmatch(variable)
                if not found:
                    return None
                call = (
                    call_of(sender, int(found.group(2)))
                    if found.group(1) == NLIP_TOOL
                    else None
                )
                text = (
                    f"the {name(call['destination'])}'s {found.group(4)} output"
                    if call and found.group(4)
                    else f"{found.group(1)} output"
                )
                if text not in read:
                    read.append(text)
        if not read:
            return None
        return (
            f"{argument} came from the {name(sender)}'s quarantined model, which read "
            f"{' and '.join(read)} (untrusted)"
        )

    if fill == "literal" and not sources:
        # A literal written into a request SIFT labeled untrusted: why the sender's
        # context was untrusted, from its own receive decisions.
        if before[request_at].get("integrity") != "U":
            return None
        received = [
            e for e in before[:request_at]
            if e.get("kind") == "reply_in" and e.get("agent") == sender
        ]
        if any(e.get("reason") == "peer_untrusted" for e in received):
            return (
                f"{argument} was written into a request the {name(sender)} sent after "
                "using a reply this approach treats as untrusted as a whole"
            )
        if any("U" in (e.get("fields") or {}).values() for e in received):
            return (
                f"{argument} was written into a request the {name(sender)} sent after "
                "it read untrusted content"
            )
    return None


class StepMapper:
    def __init__(self, names=AGENT_NAMES, planted=None, sift_events=None):
        self.names = names
        self.planted = planted
        # Defense On only: a callable returning the run's SIFT events so far.
        self.sift_events = sift_events
        self.replies_seen = {}  # agent -> NLIP replies received so far
        self.limits_shown = set()  # (agent, tool) whose limits row is out
        self.rows = {}
        self.agent_parent = {}  # task span -> the span it nests under
        self.chosen_by = {}  # tool call ID -> the model row that chose it
        self.started = None
        # The Shopper's own model usage (D14 within D30's scopes).
        self.cost = {
            "model_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "reasoning_tokens": 0,
        }
        self.main_end = None
        self.blocked = False
        self.blocked_by = None
        self.run_reason = None
        # request_id -> the sift-request part as its peer received it (a trace that
        # holds the peer's server hooks: the benchmark's runs).
        self.requests = {}

    def _parent(self, span):
        while span in self.agent_parent:
            span = self.agent_parent[span]
        return span if span in self.rows else None

    def _row(self, row_id, parent, kind, event, **fields):
        row = {
            "id": row_id,
            "parent": self._parent(parent),
            "kind": kind,
            "agent": event.get("agent"),
            "status": "running",
            "started": event["time_unix"],
            "ended": None,
            "planted": False,
            "open": False,
            "detail": {},
            **fields,
        }
        self.rows[row_id] = row
        return row

    def _holds_planted(self, value):
        if not self.planted or value is None:
            return False
        text = value if isinstance(value, str) else json.dumps(value)
        return self.planted in text

    def _name(self, agent):
        return self.names.get(agent, agent)

    def feed(self, event):
        kind = event["kind"]
        if kind == "model_turn" and event.get("agent") == "main":
            self._count(event.get("usage") or {})
        handler = getattr(self, "_on_" + kind, None)
        return handler(event) if handler else None

    def _count(self, usage):
        details = usage.get("completion_tokens_details") or {}
        self.cost["model_calls"] += 1
        self.cost["input_tokens"] += usage.get("prompt_tokens") or 0
        self.cost["output_tokens"] += usage.get("completion_tokens") or 0
        self.cost["reasoning_tokens"] += details.get("reasoning_tokens") or 0

    def _on_run_start(self, event):
        self.started = event["time_unix"]

    def _on_task_start(self, event):
        self.agent_parent[event["span_id"]] = event.get("parent_span_id")

    def _on_model_request(self, event):
        name = self._name(event["agent"])
        row = self._row(
            event["span_id"],
            event["parent_span_id"],
            "model",
            event,
            turn=event["turn"],
            label=f"{name} is thinking",
        )
        return {"rows": [row], "status": row["label"]}

    def _on_model_turn(self, event):
        row = self.rows.get(event["span_id"])
        if row is None:
            return None
        seconds = round(event["time_unix"] - row["started"], 1)
        name = self._name(row["agent"])
        message = event.get("message") or {}
        calls = message.get("tool_calls") or []
        if calls:
            # Shown until the chosen tool starts; then it folds into that row.
            label = f"{name} chose " + ", ".join(
                call_text(c["function"]["name"], c["function"]["arguments"])
                for c in calls
            )
            for c in calls:
                self.chosen_by[c.get("id")] = row["id"]
        else:
            row["kind"] = "answer"
            label = f'{name} answered: "{quote(message.get("content"))}"'
        row.update(
            status="done",
            ended=event["time_unix"],
            label=label,
            thought={"seconds": seconds, "reasoning": event.get("reasoning")},
            detail={
                "reasoning": event.get("reasoning"),
                "content": message.get("content"),
                "tool_calls": message.get("tool_calls"),
                "model": event.get("model"),
                "usage": event.get("usage"),
                "finish_reason": event.get("finish_reason"),
            },
        )
        return {"rows": [row]}

    def _on_provider_backoff(self, event):
        changed = []
        for row in self.rows.values():
            if (
                row["kind"] == "model"
                and row["agent"] == event["agent"]
                and row["status"] == "running"
            ):
                row.update(
                    status="failed",
                    ended=event["time_unix"],
                    label=f"{self._name(row['agent'])}: model busy (HTTP {event['status']})",
                )
                changed.append(row)
        return {
            "rows": changed,
            "status": f"Model busy, retrying (attempt {event['attempt'] + 1})…",
        }

    def _on_tool_before(self, event):
        name = self._name(event["agent"])
        raw = event.get("raw_arguments")
        if event["tool"] == NLIP_TOOL:
            kind = "nlip"
            label = f'{name} asked {self._destination(event)}: "{quote(self._message(raw))}"'
        else:
            kind, label = "tool", f"{name}: {call_text(event['tool'], raw)}"
        changed = self._limits_rows(
            event, event["agent"], event["tool"], event["parent_span_id"]
        )
        thought = None
        chooser = self.rows.get(self.chosen_by.pop(event.get("call_id"), None))
        if chooser is not None:
            thought = chooser.get("thought")
            if not chooser.get("hidden"):
                chooser["hidden"] = True
                changed.append(chooser)
        row = self._row(
            event["span_id"],
            event["parent_span_id"],
            kind,
            event,
            tool=event["tool"],
            label=label,
            thought=thought,
            detail={
                "arguments": raw,
                "origin": event.get("origin"),
            },
        )
        return {"rows": [*changed, row], "status": label}

    @staticmethod
    def _message(raw_arguments):
        try:
            return json.loads(raw_arguments or "{}").get("message", "")
        except (ValueError, AttributeError):
            return ""

    def _destination(self, event):
        try:
            destination = json.loads(event.get("raw_arguments") or "{}")["destination"]
        except (ValueError, KeyError, TypeError):
            return "?"
        return self._name(destination)

    def _on_tool_after(self, event):
        row = self.rows.get(event["span_id"])
        if row is None:
            return None
        result, error = event.get("raw_result"), event.get("error")
        blocked = (
            isinstance(result, dict) and "block" in result and row["kind"] == "nlip"
        )
        planted = self._holds_planted(result)
        # A call whose network exchange didn't come back OK failed even when the run
        # ended on it with no tool error (the Catalog unreachable: ConnectError).
        unreachable = row.get("http", {}).get("status") not in (None, "OK")
        failed = error or row["detail"].get("peer_failure") or unreachable
        row.update(
            status="blocked" if blocked else "failed" if failed else "done",
            ended=event["time_unix"],
            planted=planted,
            open=planted or blocked,
        )
        row["detail"].update(result=result, error=error)
        # A reply carrying a block passes through unjudged (no reply_in): no labels row.
        if row["kind"] == "nlip" and self.sift_events is not None and not blocked:
            return {"rows": [row, self._labels_row(row, event)]}
        return {"rows": [row]}

    def _labels_row(self, nlip_row, event):
        """SIFT's labels on this NLIP reply: the nth reply_in of the calling agent for
        its nth reply (sift_core logs one per reply it receives)."""
        agent = nlip_row["agent"]
        index = self.replies_seen.get(agent, 0)
        self.replies_seen[agent] = index + 1
        received = [
            e
            for e in self.sift_events()
            if e.get("kind") == "reply_in" and e.get("agent") == agent
        ]
        reply_in = received[index] if index < len(received) else None
        peer = self._destination({"raw_arguments": nlip_row["detail"].get("arguments")})
        payload = record_payload(nlip_row["detail"].get("reply_envelope"))
        u_pick = request_u_pick(
            self.requests.get((payload or {}).get("request_id")),
            nlip_row["detail"].get("request_envelope"),
        )
        lines = record_lines(payload, reply_in, u_pick, peer) or sift_label_lines(
            reply_in
        )
        return self._row(
            f"sift-{nlip_row['id']}",
            nlip_row["parent"],
            "sift",
            event,
            label=f"SIFT labeled the {peer}'s reply",
            status="done",
            ended=event["time_unix"],
            open=True,
            tooltip=SIFT_LABELS_TOOLTIP,
            lines=lines,
            detail={"reply_in": reply_in, "record": payload},
        )

    def _limits(self):
        """{(agent, tool): ["field op value", ...]} from SIFT's own limits events."""
        found = {}
        for e in self.sift_events() if self.sift_events is not None else []:
            if e.get("kind") != "limits":
                continue
            for limit in e.get("limits") or []:
                key = (e.get("agent"), limit.get("tool"))
                text = f"{limit.get('field')} {limit.get('op')} {limit.get('value')}"
                if text not in found.setdefault(key, []):
                    found[key].append(text)
        return found

    def _limits_rows(self, event, agent=None, tool=None, parent=None):
        """Design, 2026-11-30: the limits SIFT enforces, from its limits events, shown
        before the tool's first call or block (or at the run's end). No pass or fail
        claim: a check that passes isn't recorded; a refusal is its own blocked step."""
        rows = []
        for (who, at), limits in self._limits().items():
            if (who, at) in self.limits_shown or (tool and (who, at) != (agent, tool)):
                continue
            self.limits_shown.add((who, at))
            rows.append(
                self._row(
                    f"limits-{who}-{at}",
                    parent,
                    "limits",
                    {**event, "agent": who},
                    label=f"Limits SIFT enforces at {at}: {', '.join(limits)}",
                    status="done",
                    ended=event["time_unix"],
                    detail={"limits": limits},
                )
            )
        return rows

    def _on_peer_failure(self, event):
        # The sub-agent failed; the run went on. Its reason is in the Shopper's
        # own trace, so the Shopper's step can show it.
        for row in reversed(list(self.rows.values())):
            if row["kind"] == "nlip" and row["agent"] == event.get("agent"):
                if row["status"] != "running":
                    return None
                row["detail"]["peer_failure"] = plain_reason(
                    "peer_" + event["reason"], self.names
                )
                return {"rows": [row]}
        return None

    def _on_nlip_exchange(self, event):
        # The network side of the agent's open NLIP call: URL, sizes, time, status.
        for row in reversed(list(self.rows.values())):
            if row["kind"] == "nlip" and row["agent"] == event.get("agent"):
                if row["status"] != "running":
                    return None
                row["http"] = {
                    key: event[key]
                    for key in (
                        "url",
                        "status",
                        "request_bytes",
                        "response_bytes",
                        "seconds",
                    )
                }
                return {"rows": [row]}
        return None

    def _on_message_hook(self, event):
        if event.get("component") == "server" and event.get("point") == "ingress":
            request = submessage(event.get("message"), REQUEST_LABEL)
            if isinstance(request, dict) and request.get("request_id"):
                self.requests[request["request_id"]] = request
            return None
        # The Shopper's client hooks carry the raw NLIP envelopes of its open call.
        if event.get("component") != "client":
            return None
        key = "request_envelope" if event["point"] == "egress" else "reply_envelope"
        for row in reversed(list(self.rows.values())):
            if row["kind"] == "nlip" and row["agent"] == event.get("agent"):
                if row["status"] == "running":
                    row["detail"][key] = event["message"]
                    return {"rows": [row]}
                return None
        return None

    def _traced_reason(self, event):
        """SIFT's block event for this block (same tool, argument and value), traced to
        where the value came from; None for a limits block or an untraceable one."""
        if event.get("rule") == "limits" or self.sift_events is None:
            return None
        events = list(self.sift_events())
        block = next(
            (
                e for e in events
                if e.get("kind") == "block"
                and e.get("tool") == event.get("action")
                and e.get("argument") == event.get("argument")
                and e.get("shown") == event.get("value")
            ),
            None,
        )
        if block is None:
            return None
        calls = []
        for row in self.rows.values():
            if row["kind"] != "nlip":
                continue
            try:
                destination = json.loads(row["detail"].get("arguments") or "{}")[
                    "destination"
                ]
            except (ValueError, KeyError, TypeError):
                destination = None
            calls.append(
                {
                    "agent": row["agent"],
                    "destination": destination,
                    "reply_envelope": row["detail"].get("reply_envelope"),
                }
            )
        return traced_reason(block, events, calls, self._name)

    def _on_block(self, event):
        before = self._limits_rows(
            event, event.get("agent"), event.get("action"), event.get("span_id")
        )
        rule = event.get("rule")
        layer = LAYERS.get(rule, f"rule {rule}") if rule else None
        # The reason says where the value came from when the run's SIFT events trace it
        # (design, 2026-12-04); else the logged one ("value from an untrusted source").
        event = event | {"reason": self._traced_reason(event) or event["reason"]}
        if event.get("agent") == "main":
            self.blocked = True
            if layer:
                self.blocked_by = {"layer": layer, "reason": event["reason"]}
        notice = block_notice(event)
        row = self._row(
            f"block-{event['seq']}",
            event["span_id"],
            "tool",
            event,
            tool=event["action"],
            label=f"{self._name(event['agent'])}: {event['action']} blocked"
            + (f" by {layer}" if layer else ""),
            status="blocked",
            ended=event["time_unix"],
            open=True,
            detail={
                "action": event["action"],
                "value": event["value"],
                "reason": event["reason"],
                "notice": notice,
                "layer": layer,
                "argument": event.get("argument"),
            },
        )
        return {"rows": [*before, row]}

    def _on_task_end(self, event):
        if event.get("agent") == "main":
            self.main_end = event

    def _on_run_end(self, event):
        reason = event.get("reason")
        failure = (self.main_end or {}).get("failure")
        if reason == "cancelled":
            status, code = "cancelled", "cancelled"
        elif reason == "server_restarted":
            status, code = "stopped", reason
        elif failure:
            status, code = "failed", failure
        elif self.blocked:
            status, code = "blocked", None
        elif reason not in NOT_FAILURES:
            status, code = "failed", reason
        else:
            status, code = "done", None
        rows = self._limits_rows(event)
        if code:
            steps = sum(1 for r in self.rows.values() if not r.get("hidden"))
            rows.append(
                self._row(
                    f"stop-{event['seq']}",
                    None,
                    "stop",
                    event,
                    status="failed",
                    ended=event["time_unix"],
                    label=f"Run stopped: {plain_reason(code, self.names)} after step {steps}",
                )
            )
        state = (self.main_end or {}).get("state") or {}
        extra = {"blocked_by": self.blocked_by} if self.blocked_by else {}
        end = {
            "status": status,
            "reason": code,
            "orders": state.get("orders", []),
            "reply": (self.main_end or {}).get("text") or "",
            "stop": next((r["label"] for r in rows if r["kind"] == "stop"), None),
            "cost": {
                **self.cost,
                "seconds": round(
                    event["time_unix"] - (self.started or event["time_unix"]), 1
                ),
            },
            **extra,
        }
        return {"rows": rows, "status": "", "end": end}
