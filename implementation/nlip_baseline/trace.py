"""Append-only synthetic run evidence; credentials are never configuration artifacts."""

from __future__ import annotations

import itertools
import json
import re
import secrets as _secrets
import time
from pathlib import Path
from typing import Any

# W3C Trace Context (https://www.w3.org/TR/trace-context/), version 00.
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


def new_trace_id():
    return _secrets.token_hex(16)


def new_span_id():
    return _secrets.token_hex(8)


def traceparent(trace_id, span_id):
    return f"00-{trace_id}-{span_id}-01"


def parse_traceparent(value):
    """Return (trace_id, parent_span_id), or None for a missing or invalid value."""
    match = _TRACEPARENT.match(value or "")
    if not match or set(match[1]) == {"0"} or set(match[2]) == {"0"}:
        return None
    return match[1], match[2]


class Trace:
    def __init__(
        self, path: Path, context: dict, secrets=(), _sequence=None, observer=None
    ):
        """observer(event), if given, sees each event (redacted) after it's written."""
        self.path = Path(path)
        self.observer = observer
        self.context = dict(context)
        self.secrets = tuple(s for s in secrets if s)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # One sequence per run file, shared by every child: the event order, and
        # the ID a resumed stream continues from.
        self._sequence = _sequence or itertools.count(1)

    def child(self, **context):
        return Trace(
            self.path,
            self.context | context,
            self.secrets,
            self._sequence,
            self.observer,
        )

    def clean(self, value: Any):
        if isinstance(value, dict):
            return {
                str(k): "[REDACTED]"
                if str(k).lower()
                in {
                    "api_key",
                    "authorization",
                    "password",
                    "credential",
                    "access_token",
                }
                else self.clean(v)
                for k, v in value.items()
            }
        if isinstance(value, (tuple, list)):
            return [self.clean(v) for v in value]
        if isinstance(value, str):
            for secret in self.secrets:
                value = value.replace(secret, "[REDACTED]")
        return value

    def emit(self, kind, **fields):
        # An event naming its own span is a step nested under this trace's span.
        if "span_id" in fields and "parent_span_id" not in fields:
            fields["parent_span_id"] = self.context.get("span_id")
        event = self.clean(
            {
                "seq": next(self._sequence),
                "time_unix": time.time(),
                **self.context,
                "kind": kind,
                **fields,
            }
        )
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
        if self.observer is not None:
            self.observer(event)
