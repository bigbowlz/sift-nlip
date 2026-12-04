"""Read a JSONL file, one JSON value per "\\n"-terminated line.

Writers here use json.dumps(..., ensure_ascii=False), which keeps U+2028, U+2029, U+0085
and similar characters raw inside strings. str.splitlines() splits on them too, so it
breaks such lines; splitting on "\\n" alone doesn't (design, promote-agentdojo-1 crash).
"""

from __future__ import annotations

import json
from pathlib import Path


def read_jsonl(path, missing_ok: bool = False) -> list:
    """A missing file raises FileNotFoundError unless missing_ok (then [])."""
    path = Path(path)
    if missing_ok and not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
