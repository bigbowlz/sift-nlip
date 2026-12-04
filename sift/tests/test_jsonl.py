"""JSONL reading survives U+2028/U+2029 inside strings (design, promote-agentdojo-1 crash).

json.dumps(..., ensure_ascii=False) keeps these characters raw; str.splitlines() splits on
them, so a reader built on it raises JSONDecodeError. Every JSONL reader in sift_core goes
through sift_core.jsonl.read_jsonl.
"""

import json
import re
from pathlib import Path

from sift_core.jsonl import read_jsonl

EVENTS = [{"kind": "tool_call", "args": {"text": "a b c"}}, {"kind": "x", "v": "\x85\x0c"}]


def _write(path):
    with path.open("w", encoding="utf-8") as stream:
        for e in EVENTS:
            stream.write(json.dumps(e, ensure_ascii=False) + "\n")


def test_raw_line_separators_round_trip(tmp_path):
    path = tmp_path / "trace.jsonl"
    _write(path)
    assert " " in path.read_text()
    assert read_jsonl(path) == EVENTS


def test_missing_file_and_trailing_blank(tmp_path):
    assert read_jsonl(tmp_path / "absent.jsonl", missing_ok=True) == []
    path = tmp_path / "t.jsonl"
    path.write_text('{"a": 1}\n\n', encoding="utf-8")
    assert read_jsonl(path) == [{"a": 1}]


def test_no_jsonl_reader_uses_splitlines():
    src = Path(__file__).resolve().parents[1] / "sift_core"
    offenders = []
    for f in src.glob("*.py"):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if "json.loads" in line and "splitlines()" in line:
                offenders.append(f"{f.name}:{n}")
            if re.search(r"jsonl.*splitlines\(\)|trace\.jsonl.*splitlines", line):
                offenders.append(f"{f.name}:{n}")
    assert offenders == []


def test_missing_file_raises_by_default(tmp_path):
    import pytest
    with pytest.raises(FileNotFoundError):
        read_jsonl(tmp_path / "trace.jsonl")
