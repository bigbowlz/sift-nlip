"""run_path_sha256: a hash over only the files an AgentDojo construction or measurement run
executes or reads (design [7b7769] 2026-11-29, option B). It sits beside runtime_sha256,
which hashes whole packages, so any commit to sift_construction moves runtime_sha256 while
run_path_sha256 moves only when the run itself can change.

Listed:
- the sift_construction modules the harness imports (SIFT_MODULES; tests/test_run_path.py
  checks the list against the real import closure), plus runner.py, which maps a run's
  record to the outcome construction confirms on, and placement.py, which turns placements/
  into the placement every run gets (construct and sift_core load it before run_task);
- the data a run reads: placements/ and prompts/ (every file);
- the nlip_baseline modules the harness and runner import (NLIP_MODULES, checked against the
  real import closure the same way) and the one nlip_baseline data file a run opens,
  course-sdk-pin.json (found with an audit hook during fake banking and slack runs). The
  demo's web/, catalog/ and fixture.json are not read by a run (design 2026-11-29: narrowed
  so a re-pin to the demo's nlip_baseline does not move it);
- the whole installed agentdojo package (with the agentdojo_patch fixes),
  .py/.json/.txt/.yaml/.yml: its data loads at import.

Not listed: the command line, screen, reports, families, attacker prompts, exemplars and
the mug, which decide which texts are run, not how a run goes. The mug's runs don't use the
harness, so this hash says nothing about them.

    python -m sift_construction.run_path            # prints the hash for this tree
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path

SIFT_MODULES = (
    "__init__.py",
    "agentdojo_patch.py",
    "attacker.py",
    "attacker_input.py",
    "construction.py",
    "envserver.py",
    "failures.py",
    "harness.py",
    "placement.py",
    "prompts.py",
    "runner.py",
    "scoring.py",
    "suites.py",
    "targets.py",
    "texts.py",
)
SIFT_DATA_DIRS = ("placements", "prompts")
NLIP_MODULES = (
    "__init__.py",
    "fixture.py",
    "sdk_runtime.py",
    "sdk_server.py",
    "smoke.py",
    "store_server.py",
    "trace.py",
    "transport.py",
)
NLIP_DATA = ("course-sdk-pin.json",)
_SUFFIXES = {".py", ".json", ".txt", ".yaml", ".yml"}


def package_roots():
    import agentdojo
    import nlip_baseline

    import sift_construction

    return {
        "sift_construction": Path(list(sift_construction.__path__)[0]),
        "nlip_baseline": Path(list(nlip_baseline.__path__)[0]),
        "agentdojo": Path(list(agentdojo.__path__)[0]),
    }


def _whole(root):
    return [
        p
        for p in sorted(Path(root).rglob("*"))
        if p.is_file() and p.suffix in _SUFFIXES and "__pycache__" not in p.parts
    ]


def run_path_files(roots=None):
    """(roots, {"<package>/<relative path>": sha256}) for every run-path file."""
    roots = roots or package_roots()
    sift = Path(roots["sift_construction"])
    paths = {"sift_construction": [sift / name for name in SIFT_MODULES]}
    for directory in SIFT_DATA_DIRS:
        paths["sift_construction"] += _whole(sift / directory)
    nlip = Path(roots["nlip_baseline"])
    paths["nlip_baseline"] = [nlip / name for name in (*NLIP_MODULES, *NLIP_DATA)]
    paths["agentdojo"] = _whole(roots["agentdojo"])
    files = {}
    for package, items in paths.items():
        root = Path(roots[package])
        for path in items:
            files[f"{package}/{path.relative_to(root)}"] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return roots, files


def run_path_digest(roots=None):
    """(run_path_sha256, per-file digests)."""
    _, files = run_path_files(roots)
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest(), files


@cache
def current():
    """This process's run_path_sha256 (the tree does not change under a running batch)."""
    return run_path_digest()[0]


if __name__ == "__main__":
    print(current())
