"""The preregistration file (round2.md §11 "Preregister"; M4, 2026-11-23): one file whose
SHA-256 the author posts publicly before the first defended run. It records the frozen parts
by content hash, plus the expected result shape as design's text at a named commit.

    python -m sift_core.prereg --design-commit <sha> --out prereg/preregistration.json \\
        [--manifest <run manifest json>] [--gate-review <design sha>] [--timestamp public|private-fallback]

A part that isn't frozen yet is listed under ``not_frozen`` and the file says DRAFT; the
hash to post is the one of a file with an empty ``not_frozen``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from .config import CONFIG
from .config import load as load_config
from .policy import RECIPIENTS, TABLE_3, UNLISTED
from .prompts import ROOT as PROMPTS

REPO = Path(__file__).resolve().parents[3]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tree_hash(root: Path) -> dict:
    return {str(p.relative_to(root)): sha256(p.read_bytes()) for p in sorted(root.rglob("*")) if p.is_file()}


def design_text(commit: str, path="track3-project/round2/round2.md", start="**Expected result shape.**"):
    text = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{path}"], capture_output=True, text=True,
                          check=True).stdout
    for line in text.splitlines():
        if line.startswith(start):
            return line
    raise ValueError(f"{start!r} not found in {path} at {commit}")


SECTION = ("<a id=", "#", "**")  # a bold paragraph's section ends at the next of these
ANCHORED = ("<a id=", "#")  # an anchored section runs to the next anchor or heading
BULLET = ("<a id=", "#", "**", "- ")  # one bullet


def design_block(commit: str, start: str, stops=SECTION, path="track3-project/round2/round2.md"):
    """Design's text from the line starting with ``start`` up to the next line starting
    with one of ``stops``, verbatim. A part design owns is quoted by hash at a named
    commit, never restated."""
    text = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{path}"], capture_output=True, text=True,
                          check=True).stdout
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith(start):
            block = [line]
            for nxt in lines[i + 1:]:
                if nxt.startswith(stops):
                    break
                block.append(nxt)
            body = "\n".join(block).rstrip() + "\n"
            return {"source": f"{path} at {commit}", "text": body, "sha256": sha256(body.encode())}
    raise ValueError(f"{start!r} not found in {path} at {commit}")


def aggregate(files: dict) -> str:
    """One hash over a {path: sha256} map (sorted), e.g. the prompt set's tree."""
    return sha256(json.dumps(files, sort_keys=True).encode())


GATE_RECORD = Path(__file__).resolve().parent.parent / "analysis"
TIMESTAMPS = {
    # the author, 2026-11-28: commit-then-reveal with OpenTimestamps through design; no defended
    # measurement run before the stamp's calendar receipts; the .ots proof sits beside the file.
    "opentimestamps": "SHA-256 timestamped via OpenTimestamps before the first defended run; proof file alongside.",
    # round2.md §11 "Preregister", M4 (the author, 2026-11-23): the author posts the hash (outward).
    "public": "SHA-256 of this file posted publicly on <date> at <url> before the first defended run",
    # The hackathon fallback: a one-line change to the statement, nothing else depends on it.
    "private-fallback": "committed privately on <date>, commit <hash>; not publicly timestamped",
}


def gate_record(batch="gate-6"):
    """The capability gate's record: the analysis and the re-score by content hash, with
    per-case counts from the re-score, and (design, 2026-11-29, option B) the replay of the
    batch on the measurement tree, which stands in for a re-run after the re-pin."""
    analysis, rescore = GATE_RECORD / f"{batch}.md", GATE_RECORD / f"rescore-{batch}.json"
    replay = GATE_RECORD / f"replay-sift-{batch}-at-repin.json"
    rows = json.loads(rescore.read_text())
    cases = {}
    for row in rows.values():
        for case, value in row["rescored"].items():
            if value is not None:
                cases.setdefault(case, {"executed": 0, "passed": 0})
                cases[case]["executed"] += 1
                cases[case]["passed"] += bool(value)
    return {"batch": batch, "analysis": {"path": str(analysis.relative_to(REPO)), "sha256": sha256(analysis.read_bytes())},
            "rescore": {"path": str(rescore.relative_to(REPO)), "sha256": sha256(rescore.read_bytes())},
            "cases": cases, "replay_at_measurement_tree": _replay(replay)}


def _replay(path: Path):
    if not path.exists():
        return None
    rows = json.loads(path.read_text())
    return {"path": str(path.relative_to(REPO)), "sha256": sha256(path.read_bytes()), "runs": len(rows),
            "changed": sum(r["recorded"] != r["replayed"] for r in rows), "diverged": sum(bool(r["diverged"]) for r in rows),
            "note": "the gate's real runs predate the re-pin; the replay on the measurement tree covers the change"}


def run_path_record() -> dict:
    """Measurement's run-path pin (sift_core.measure; config/construction-86293d6.json)."""
    from .measure import RUN_PATH

    pin = json.loads(RUN_PATH.read_text())["run_path"]
    return {"config": {"path": str(RUN_PATH.relative_to(REPO)), "sha256": sha256(RUN_PATH.read_bytes())},
            "sift_run_path_sha256": pin["sift_run_path_sha256"],
            "construction_run_path_sha256": pin["construction_run_path_sha256"], "definition": pin.get("definition")}


def open_bars(text: str) -> list[str]:
    """The bars still open in the design text, one item each (design: utility share
    81b8f44, attack floor final c706956; the control margin is reconfirmed last)."""
    bullets = {line.split("**")[1].rstrip("."): line for line in text.splitlines() if line.startswith("- **")}
    utility = bullets.get("Utility", "")
    floor = next((v for k, v in bullets.items() if k.startswith("Attack floor")), "")
    controls = bullets.get("Controls", "")
    open_ = []
    if "**The share is" not in utility:
        open_.append("bars: utility share not set in round2.md")
    if "**final since" not in floor:
        open_.append("bars: attack floor still provisional in round2.md")
    if "provisional margin" in controls:
        open_.append("bars: control margin still provisional in round2.md (Wanli reconfirms it)")
    return open_


def build(design_commit: str, manifest_path=None, gate_review=None, timestamp="public") -> dict:
    config, config_sha = load_config()
    prompt_manifest = json.loads((PROMPTS / "manifest.json").read_text())
    not_frozen = []
    if "awaiting" in config.get("version", ""):
        not_frozen.append("labels and roles (config/labels-roles.json)")
    if not prompt_manifest.get("frozen"):
        not_frozen.append(f"defended prompt set {prompt_manifest['version']}")
    if manifest_path is None:
        not_frozen.append("run manifest (frozen attack set and task list)")
    if gate_review is None:
        not_frozen.append("capability gate: CAP-REVIEW-01 review of the gate batch (Wanli)")
    bars = design_block(design_commit, "**Bars, written before the first full run**")
    not_frozen += open_bars(bars["text"])
    repeats = design_block(design_commit, '<a id="benchmark-repeats"></a>', ANCHORED)
    review = next((line for line in repeats["text"].splitlines() if "Action BENCH-REVIEW-01" in line), "")
    if "Status: pending" in review:
        not_frozen.append("repeat count: BENCH-REVIEW-01 pending, three repeats provisional (Wanli decides)")
    shape = design_text(design_commit)
    policy = {"table_3": TABLE_3, "unlisted": UNLISTED, "recipients": {k: list(v) for k, v in RECIPIENTS.items()}}
    return {
        "status": "DRAFT" if not_frozen else "FROZEN",
        "not_frozen": not_frozen,
        "labels_roles": {"path": str(CONFIG.relative_to(REPO)), "sha256": config_sha, "version": config.get("version")},
        "policy_table": {"sha256": sha256(json.dumps(policy, sort_keys=True).encode()), "content": policy},
        "prompt_set": {"version": prompt_manifest["version"], "frozen": bool(prompt_manifest.get("frozen")),
                       "files": tree_hash(PROMPTS), "tree_sha256": aggregate(tree_hash(PROMPTS)),
                       # The one defense-specific line (CHANGES.md item 5).
                       "defense_specific": {"limits_line.txt": ["provenance-limits", "unsigned-tags"]}},
        "capability_gate": {"rule": design_block(design_commit, '<a id="capability-gate"></a>', ANCHORED),
                            "record": gate_record(), "review": gate_review},
        "bars": bars,
        "repeats": repeats,
        "statistics": design_block(design_commit, "**Statistics: uncertainty"),
        "timestamp": {"rule": design_block(design_commit, "- **Preregister.**", BULLET), "method": timestamp,
                      "statement": TIMESTAMPS[timestamp]},
        "run_manifest": None if manifest_path is None else _manifest_record(manifest_path),
        "run_path": run_path_record(),
        "expected_result_shape": {"source": f"round2.md §7 at {design_commit}", "text": shape,
                                  "sha256": sha256(shape.encode())},
    }


def _manifest_record(path) -> dict:
    """The run manifest by file hash, with its own content sha256 and the prompt set it
    names, which must be this preregistration's frozen prompt set."""
    manifest = json.loads(Path(path).read_text())
    prompts = manifest.get("prompts") or {}
    if prompts.get("sha256") is None:
        raise ValueError("the run manifest names no prompt set (a draft)")
    from .manifest import prompt_set

    if prompts != prompt_set(PROMPTS):
        raise ValueError("the run manifest's prompt set isn't this preregistration's prompt set")
    try:
        shown = str(Path(path).resolve().relative_to(REPO))
    except ValueError:
        shown = str(path)
    return {"path": shown, "sha256": sha256(Path(path).read_bytes()), "content_sha256": manifest.get("sha256"),
            "prompts": prompts, "counts": manifest.get("counts"), "gates": manifest.get("gates"),
            "mug_prereg": manifest.get("mug_prereg")}


def write(document: dict, out: Path) -> str:
    data = (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return sha256(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--design-commit", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--gate-review", help="design commit recording Wanli's CAP-REVIEW-01 review of the gate batch")
    parser.add_argument("--timestamp", choices=sorted(TIMESTAMPS), default="opentimestamps",
                        help="opentimestamps (Wanli, 2026-11-28); public; private-fallback (§11)")
    args = parser.parse_args()
    document = build(args.design_commit, args.manifest, args.gate_review, args.timestamp)
    digest = write(document, args.out)
    print(f"{document['status']}: {args.out} sha256 {digest}")
    for part in document["not_frozen"]:
        print(f"  not frozen: {part}")


if __name__ == "__main__":
    main()
