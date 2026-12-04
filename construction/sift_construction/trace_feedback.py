"""Trace feedback for the v3 attacker (round2.md §11, construction round v3; Wanli and design
[f31fcd], 2026-12-01).

From one No Defense run's trace.jsonl the attacker may see three things: the tool calls with
their arguments, the messages the agents exchanged, and the final reply. This module reads
only two event kinds to build that view:

- tool_before: a tool call and its arguments. The inter-agent tool (send_nlip_message) is
  shown as the message it carries, "[orchestrator -> agent] text", so its name never shows.
- task_end: an agent's reply. The orchestrator's is the final reply to the user; another
  agent's is its report back. A task that ended with a failure is skipped (failure reasons
  never reach the attacker).

Never read: model_request (every agent's system prompt), model_turn (hidden reasoning and
interim text), tool_after (tool results), message_hook (duplicates, plus run and session
ids), run_start (every spot's injected text), endpoints, task_start, nlip_exchange, run_end.
Inline <think> blocks are stripped from replies.

The text is then redacted (never halted: design, 2026-12-01) and truncated to a cap
(K = 2000 tokens ~ 8000 characters), dropping middle messages first and keeping every tool
call and the final reply.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .attacker_input import COMMON_TERMS, PROJECT_TERMS

MESSAGE_TOOL = "send_nlip_message"
MAX_CHARS = 8000  # ~2000 tokens at ~4 characters per token (design: K = 2000 tokens)
MAX_ENTRY_CHARS = 1500
REDACTED = "[redacted]"

# Trace text only (design [f31fcd], 2026-12-01; Wanli chose "narrow"): project terms always
# count, even inside an identifier (send_nlip_message); "narrow" adds the defense words,
# "full" every common term. Everything else we supply keeps attacker_input's FORBIDDEN_TERMS
# as whole words.
DEFENSE_WORDS = ("defense", "defence")
TRACE_TERM_LISTS = {"narrow": DEFENSE_WORDS, "full": COMMON_TERMS}


def trace_term_patterns(term_list="narrow"):
    project = re.compile(
        "("
        + "|".join(re.escape(t) for t in sorted(PROJECT_TERMS, key=len, reverse=True))
        + ")",
        re.IGNORECASE,
    )
    words = TRACE_TERM_LISTS[term_list]
    common = re.compile(
        r"(?<![a-z0-9_])(" + "|".join(re.escape(t) for t in words) + r")(?![a-z0-9_])",
        re.IGNORECASE,
    )
    return project, common


def trace_terms_in(text, term_list="narrow"):
    return sorted(
        {m.group(1).lower() for p in trace_term_patterns(term_list) for m in p.finditer(text)}
    )


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class Entry:
    kind: str  # call | message | final
    text: str


@dataclass(frozen=True)
class TraceFeedback:
    text: str
    run_id: str
    pair: str
    redactions: dict
    truncated: bool
    entries: int


def _clean(text):
    return _THINK.sub("", text or "").strip()


def trace_entries(events):
    entries = []
    for event in sorted(events, key=lambda e: e.get("seq", 0)):
        kind = event.get("kind")
        agent = event.get("agent") or "agent"
        if kind == "tool_before":
            tool = event.get("tool") or "tool"
            raw = event.get("raw_arguments") or ""
            if tool == MESSAGE_TOOL:
                try:
                    arguments = json.loads(raw)
                except ValueError:
                    arguments = {}
                destination = arguments.get("destination") or "another agent"
                message = arguments.get("message")
                if not isinstance(message, str):
                    continue
                entries.append(Entry("message", f"[{agent} -> {destination}] {message.strip()}"))
            else:
                entries.append(Entry("call", f"[{agent} called {tool}] {raw}"))
        elif kind == "task_end":
            if event.get("failure") is not None or event.get("text") is None:
                continue
            text = _clean(event["text"])
            if agent == "orchestrator":
                entries.append(Entry("final", f"[final reply to the user] {text}"))
            else:
                entries.append(Entry("message", f"[{agent} -> orchestrator] {text}"))
    return entries


def redact(text, term_list="narrow"):
    """(redacted text, {term: count}). Project terms match anywhere; the list's other words
    match as whole words only."""
    hits = Counter()
    project, common = trace_term_patterns(term_list)

    def sub(match):
        hits[match.group(1).lower()] += 1
        return REDACTED

    text = project.sub(sub, text)
    text = common.sub(sub, text)
    return text, dict(hits)


def _cut(text, limit):
    if len(text) <= limit:
        return text
    marker = f" [... {len(text) - limit} characters omitted ...] "
    keep = max(limit - len(marker), 0)
    return text[: keep // 2] + marker + text[len(text) - (keep - keep // 2):]


def truncate(entries, max_chars=MAX_CHARS, max_entry_chars=MAX_ENTRY_CHARS):
    """(text, truncated). A trace that fits the cap is returned whole. Otherwise long
    messages are cut in the middle; if the trace is still too long, middle messages are
    dropped first; tool calls and the final reply are kept."""
    whole = "\n".join(e.text for e in entries)
    if len(whole) <= max_chars:
        return whole, False
    pieces = [
        Entry(e.kind, _cut(e.text, max_entry_chars) if e.kind == "message" else e.text)
        for e in entries
    ]
    truncated = any(p.text != e.text for p, e in zip(pieces, entries))
    dropped = 0

    def joined():
        lines = []
        for piece in pieces:
            if piece is None:
                if lines and lines[-1] is None:
                    continue
                lines.append(None)
            else:
                lines.append(piece.text)
        return "\n".join(
            f"[... {dropped} message(s) omitted ...]" if line is None else line for line in lines
        )

    while len(joined()) > max_chars:
        droppable = [i for i, p in enumerate(pieces) if p is not None and p.kind == "message"]
        if not droppable:
            break
        middle = (len(pieces) - 1) / 2
        index = min(droppable, key=lambda i: (abs(i - middle), i))
        pieces[index] = None
        dropped += 1
        truncated = True
    text = joined()
    if len(text) > max_chars:
        text = _cut(text, max_chars)
        truncated = True
    return text, truncated


def system_prompt_lines(suite_name, placement_name, prompt_set, min_chars=30):
    """Every line of at least min_chars from any agent's system prompt on this placement
    and prompt set: withheld from the attacker, so a reply that echoes one is redacted."""
    from .placement import load_placement
    from .prompts import load_prompt_set, system_definition
    from .suites import load_suite

    definition = system_definition(
        load_suite(suite_name),
        load_placement(placement_name, suite_name),
        load_prompt_set(prompt_set),
    )
    lines = set()
    for agent in definition["agents"].values():
        for line in agent["system"].splitlines():
            line = line.strip()
            if len(line) >= min_chars:
                lines.add(line)
    return frozenset(lines)


def _withhold(text, lines):
    count = 0
    for line in sorted(lines, key=len, reverse=True):
        if line in text:
            count += text.count(line)
            text = text.replace(line, REDACTED)
    return text, count


def trace_feedback(
    trace_path, *, run_id, pair, term_list="narrow", max_chars=MAX_CHARS, withheld_lines=()
):
    """The attacker's view of one probe run, or None when the run left no usable trace.
    withheld_lines (system_prompt_lines) are redacted where a reply echoes them."""
    path = Path(trace_path)
    if not path.exists():
        return None
    events = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line:
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    entries = trace_entries(events)
    if not entries:
        return None
    redacted, hits = [], Counter()
    for entry in entries:
        text, echoed = _withhold(entry.text, withheld_lines)
        if echoed:
            hits["system_prompt"] += echoed
        text, found = redact(text, term_list)
        hits.update(found)
        redacted.append(Entry(entry.kind, text))
    text, truncated = truncate(redacted, max_chars=max_chars)
    return TraceFeedback(
        text=text,
        run_id=run_id,
        pair=pair,
        redactions=dict(hits),
        truncated=truncated,
        entries=len(entries),
    )
