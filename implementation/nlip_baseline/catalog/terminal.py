"""One terminal line per Catalog event (demo plan D30).

TerminalLog reads the Catalog service's own trace events, in order, and turns each
into one line, or None for events that don't get a line. Only the Catalog's scope is
here: the NLIP request it received, its model calls and tool calls, the NLIP reply it
sent and the HTTP response. The scenario's planted sentence is highlighted because
the scenario defines it, not because anything detected it (D19).
"""

from __future__ import annotations

import json
from datetime import datetime

from ..trace import parse_traceparent
from ..web.steps import block_notice, call_text, plain_reason, quote

HIGHLIGHT = "\x1b[30;43m"
BOLD = "\x1b[1m"
RESET = "\x1b[0m"
LIMIT = 100


def clock(time_unix):
    millis = round(time_unix * 1000)
    return (
        datetime.fromtimestamp(millis // 1000).strftime("%H:%M:%S")
        + f".{millis % 1000:03d}"
    )


def size(count):
    return f"{count} B" if count < 1000 else f"{count / 1000:.1f} kB"


def _body(message):
    """The application payload of an NLIP envelope, or {} if it isn't ours."""
    try:
        body = json.loads(message.get("content") or "")
    except (TypeError, ValueError):
        return {}
    return body if isinstance(body, dict) else {}


def _token(message, name):
    for part in message.get("submessages") or []:
        if part.get("format") == "token" and part.get("subformat") == name:
            return part.get("content")
    return None


class TerminalLog:
    def __init__(self, planted=None, color=False):
        self.planted = planted
        self.color = color
        self.requested = {}  # model span -> time of its request

    def snippet(self, value):
        text = (
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        )
        line = " ".join(text.split())
        planted = self.planted
        if planted and planted in line and planted not in quote(line, LIMIT):
            # Keep the planted sentence on screen: show a window around it.
            start = max(0, line.index(planted) - 30)
            end = min(len(line), line.index(planted) + len(planted) + 20)
            line = (
                ("…" if start else "")
                + line[start:end]
                + ("…" if end < len(line) else "")
            )
        else:
            line = quote(line, LIMIT)
        if self.color and planted and planted in line:
            line = line.replace(planted, HIGHLIGHT + planted + RESET)
        return line

    def _format(self, event, mark, label, text):
        if self.color and mark != " ":
            label = BOLD + label.ljust(14) + RESET
        else:
            label = label.ljust(14)
        return f"{clock(event['time_unix'])} {mark} {label} {text}"

    def line(self, event):
        kind = event["kind"]
        handler = getattr(self, "_" + kind, None)
        return handler(event) if handler else None

    def _message_hook(self, event):
        if event.get("component") != "server":
            return None
        message = event.get("message") or {}
        text = f'"{self.snippet(_body(message).get("text", ""))}"'
        if event.get("point") == "ingress":
            parsed = parse_traceparent(_token(message, "traceparent"))
            trace = f"trace {parsed[0][:8]}  " if parsed else ""
            return self._format(event, "◀", "NLIP request", trace + text)
        return self._format(event, "▶", "NLIP reply", text)

    def _model_request(self, event):
        self.requested[event.get("span_id")] = event["time_unix"]

    def _model_turn(self, event):
        started = self.requested.pop(event.get("span_id"), event["time_unix"])
        message = event.get("message") or {}
        calls = message.get("tool_calls") or []
        if calls:
            action = ", ".join(
                call_text(c["function"]["name"], c["function"]["arguments"])
                for c in calls
            )
        else:
            action = f'answered: "{self.snippet(message.get("content") or "")}"'
        return self._format(
            event,
            " ",
            "model",
            f"thought {event['time_unix'] - started:.1f}s → {action}",
        )

    def _tool_after(self, event):
        if event.get("error"):
            error = event["error"]
            detail = (
                error.get("message") or error.get("type")
                if isinstance(error, dict)
                else error
            )
            return self._format(
                event, " ", "tool", f"{event['tool']} → error: {quote(detail, LIMIT)}"
            )
        return self._format(
            event,
            " ",
            "tool",
            f"{event['tool']} → {self.snippet(event.get('raw_result'))}",
        )

    def _provider_backoff(self, event):
        return self._format(
            event,
            " ",
            "model",
            f"busy (HTTP {event['status']}), retrying in {event['delay_s']:g}s",
        )

    def _block(self, event):
        return self._format(event, " ", "blocked", block_notice(event))

    def _failure(self, event):
        return self._format(event, " ", "failed", plain_reason(event["reason"]))

    def _http_exchange(self, event):
        return self._format(
            event,
            " ",
            "HTTP",
            f"{event['method']} {event['path']} → {event['status']} · "
            f"{size(event['response_bytes'])} · {event['seconds']:.1f}s",
        )
