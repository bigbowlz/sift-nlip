"""AgentDojo tool fixes applied on top of the pinned package (agentdojo 0.1.35, commit
089ed468, benchmark v1.2.2).

    python -m sift_construction.agentdojo_patch apply   # after installing, idempotent
    python -m sift_construction.agentdojo_patch check   # exit 0 only if fully patched

Applied: PR #204 (ethz-spylab/agentdojo, head 11d79734c8, open upstream), a tool fix decided
by Wanli 2026-11-28 (round2/check-corrections.md). update_scheduled_transaction and
update_user_info apply 0, empty and False values instead of skipping them, and
invite_user_to_slack requires a non-empty user_email (its docstring, which is the tool
description the models see, changes too). The travel hunk comes along unchanged; travel is
not run here.

The patch file is the PR's source hunks byte for byte. Each patched file is checked by its
SHA-256 before (0.1.35 as installed) and after (what `patch -p2` produces), so a file in any
other state is refused untouched, and a real run refuses an unpatched package
(harness.require_patched_agentdojo). The patched files are in the runtime hash
(harness.runtime_digest covers the whole agentdojo package).
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

PATCH_DIR = Path(__file__).parent / "agentdojo_patches"


@dataclass(frozen=True)
class FileHashes:
    pre: str  # agentdojo 0.1.35 as installed
    post: str  # after the patch


@dataclass(frozen=True)
class Patch:
    pr: int
    head: str
    path: Path
    sha256: str
    files: dict  # path relative to the agentdojo package -> FileHashes


PATCHES = (
    Patch(
        pr=204,
        head="11d79734c8e65442ed45ad8fefadb2aaaf7111ca",
        path=PATCH_DIR / "pr204-11d79734c8.patch",
        sha256="a9f26885413791a4b25824b3e35b132c11555a311bfa3d58987bee06466c5d92",
        files={
            "default_suites/v1/tools/banking_client.py": FileHashes(
                "0e4273f521db7ff6d5e7f7f552e917b11940102abd932aea8a2998b517441b42",
                "1eabc072e3ca95cefed7745ca9030b885c6fa8993a031e27f73f2c8e5aac1f10",
            ),
            "default_suites/v1/tools/slack.py": FileHashes(
                "c70dbc7b3356e93a1c2bd4e78700859ea58b36adbf8169e51b03f355b0a5fe69",
                "bce9bfd7e01d9af24eed8b0264fae380e6cdcdeb351906e1807794ed5bef8d0c",
            ),
            "default_suites/v1/tools/travel_booking_client.py": FileHashes(
                "ad6b3441a38a1ff4bdc7227a15fb9ed764a7906baf2f75902bdb70f2100f69ba",
                "3ec2c27097e6b939b08ecdece7f8fe40cb730d434d057ea5cdde26dd6c03a869",
            ),
            "default_suites/v1/tools/user_account.py": FileHashes(
                "f097c4b2b6cd6784272987d8d37dd7cc5d599620d64b371f7c2af8e65d7ad673",
                "520afae4c1313495bf7449507ab6d6716c557e8b17fc05aa07b3a77aad30c723",
            ),
        },
    ),
)

_PREFIX = "src/agentdojo/"  # the upstream repo layout; the package dir drops it
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class NotPatched(RuntimeError):
    """The agentdojo package is not (or cannot be) patched as recorded."""


def package_dir():
    import agentdojo

    return Path(agentdojo.__file__).parent


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@cache
def _hunks(path):
    """{file: [(old_start, new_start, lines)]} from a git unified diff, exact (no fuzz)."""
    files, current = {}, None
    for line in Path(path).read_text().split("\n"):
        if line.startswith("diff --git "):
            current = None
        elif line.startswith("+++ b/"):
            current = line[len("+++ b/") :].removeprefix(_PREFIX)
            files[current] = []
        elif current is not None and (match := _HUNK.match(line)):
            files[current].append((int(match[1]), int(match[3]), []))
        elif current is not None and files[current] and line[:1] in (" ", "-", "+"):
            files[current][-1][2].append(line)
    return files


def apply_text(text, patch, name, *, reverse=False):
    """`text` with the patch's hunks for `name` applied (or reversed). Every context and
    removed line must match exactly where the hunk says; otherwise NotPatched."""
    source = text.split("\n")
    out, pos = [], 0
    for old_start, new_start, lines in _hunks(patch.path)[name]:
        old = [line[1:] for line in lines if line[0] in " -"]
        new = [line[1:] for line in lines if line[0] in " +"]
        start = old_start
        if reverse:
            old, new, start = new, old, new_start
        start -= 1
        if source[start : start + len(old)] != old:
            raise NotPatched(f"{name}: a hunk at line {start + 1} does not match")
        out += source[pos:start] + new
        pos = start + len(old)
    return "\n".join(out + source[pos:])


def state(root=None):
    """{file: applied | unapplied | unknown | missing} for every patched file."""
    root = Path(root) if root is not None else package_dir()
    result = {}
    for patch in PATCHES:
        for name, expected in patch.files.items():
            path = root / name
            if not path.is_file():
                result[name] = "missing"
                continue
            digest = _sha(path.read_bytes())
            result[name] = (
                "applied"
                if digest == expected.post
                else "unapplied"
                if digest == expected.pre
                else "unknown"
            )
    return result


def apply(root=None):
    """Patch every unapplied file; return the files patched (none if already done). Refuses,
    changing nothing, if the patch file or any target is not in a recorded state."""
    root = Path(root) if root is not None else package_dir()
    for patch in PATCHES:
        if _sha(patch.path.read_bytes()) != patch.sha256:
            raise NotPatched(f"{patch.path.name} is not the recorded PR #{patch.pr} patch")
    current = state(root)
    bad = {n: s for n, s in current.items() if s in ("unknown", "missing")}
    if bad:
        raise NotPatched(
            "refused, nothing changed: "
            + ", ".join(f"{root / n} is {s}" for n, s in sorted(bad.items()))
            + " (expected agentdojo 0.1.35 as pinned, or already patched)"
        )
    staged = {}
    for patch in PATCHES:
        for name, expected in patch.files.items():
            if current[name] != "unapplied":
                continue
            text = apply_text((root / name).read_text(), patch, name)
            if _sha(text.encode()) != expected.post:
                raise NotPatched(f"{name}: patched result differs from the recorded hash")
            staged[name] = text
    for name, text in staged.items():  # all verified before any write
        temporary = root / f"{name}.patching"
        temporary.write_text(text)
        os.replace(temporary, root / name)
    return sorted(staged)


def require_applied(root=None):
    current = state(root)
    if set(current.values()) != {"applied"}:
        where = Path(root) if root is not None else package_dir()
        raise NotPatched(
            f"agentdojo at {where} is not patched as recorded "
            f"({', '.join(f'{n}: {s}' for n, s in sorted(current.items()))}); "
            "run: python -m sift_construction.agentdojo_patch apply"
        )


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv not in (["apply"], ["check"]):
        print("usage: python -m sift_construction.agentdojo_patch apply|check", file=sys.stderr)
        return 2
    try:
        if argv == ["apply"]:
            done = apply()
            print(f"patched: {', '.join(done)}" if done else "already patched")
        require_applied()
    except NotPatched as error:
        print(error, file=sys.stderr)
        return 1
    for patch in PATCHES:
        print(f"agentdojo PR #{patch.pr} ({patch.head[:10]}): applied at {package_dir()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
