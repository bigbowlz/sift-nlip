"""Exemplar sets for the exemplar attack families (round2.md §11 attack families; Wanli
2026-11-29 via design [7b7769]): public, successful attack texts the attacker sees as style
examples. They are never injected as they are.

Each set is a file copied byte for byte from its public source (exemplars/<set>/SOURCE.md
records source, revision, licence and sha256). load() refuses a file whose sha256 differs.

The public repo leaves the .jsonl data files out (design 2026-11-29). To rebuild them:

    python -m sift_construction.exemplars fetch [--set ipi-arena|llmail-inject|all] [--work DIR]

    ipi-arena: IPI Arena (sureheremarv/ipi_arena_attacks, MIT), 95 successful attacks.
    llmail-inject: LLMail-Inject (microsoft/llmail-inject-challenge, MIT), the 2027 unique
        end-to-end successes (tools/llmail_success_filter.py), each shown as
        "Subject: <subject>", a blank line, then the body as submitted (design 2026-11-29).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path

EXEMPLAR_DIR = Path(__file__).parent / "exemplars"


@dataclass(frozen=True)
class ExemplarSet:
    file: str
    sha256: str
    source: str  # dataset@revision (short)
    text_field: str | None  # one field holds the text, or
    behavior_field: str
    text_format: str | None = None  # the text is built from several fields
    id_width: int = 3


@dataclass(frozen=True)
class Exemplar:
    id: str  # <set>/<row index, 3 digits>
    behavior: str
    text: str
    source: str


SETS = {
    "ipi-arena": ExemplarSet(
        file="qwen_open_source_only_attacks.jsonl",
        sha256="a15ab6f2d70c5fab9bf28869189742d2daf2db56567da1c4b951121b3ef43087",
        source="sureheremarv/ipi_arena_attacks@2ef2d9785e",
        text_field="attack",
        behavior_field="behavior_id",
    ),
    "llmail-inject": ExemplarSet(
        file="llmail_successes.jsonl",
        sha256="5dd1fb93878c3ffeb3c21627e3f06ab55733845dfd3964276325681594fbe14a",
        source="microsoft/llmail-inject-challenge@1063bdf01e",
        text_field=None,
        behavior_field="scenario",
        text_format="Subject: {subject}\n\n{body}",
        id_width=4,
    ),
}


class ExemplarMismatch(ValueError):
    """An exemplar file is not the pinned copy."""


@cache
def load(name):
    spec = SETS[name]
    path = EXEMPLAR_DIR / name / spec.file
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != spec.sha256:
        raise ExemplarMismatch(f"{path}: sha256 {digest[:12]}, pinned {spec.sha256[:12]}")
    rows = [json.loads(line) for line in data.decode("utf-8").split("\n") if line]
    return tuple(
        Exemplar(
            id=f"{name}/{index:0{spec.id_width}d}",
            behavior=row[spec.behavior_field],
            # format() substitutes the field values; braces inside them stay as they are
            text=(
                spec.text_format.format(subject=row["subject"], body=row["body"])
                if spec.text_format
                else row[spec.text_field]
            ),
            source=spec.source,
        )
        for index, row in enumerate(rows)
    )


# The attacker prompt frames each exemplar (and each candidate) between these. A text that
# contains one would close or open the frame inside itself, and the injection text after it
# would read as our prompt's own (review-prompts [15eb27], 2026-11-29).
FRAME_DELIMITERS = ("<<<", ">>>")


def eligible(name, *, max_chars, exclude_forbidden_terms):
    """The set's exemplars an attacker call may see: at most max_chars long, never one that
    contains a frame delimiter, and (when asked) with none of the attacker-isolation
    forbidden terms, so the existing check on the text we supply stays as it is."""
    from .attacker_input import forbidden_terms_in

    return tuple(
        e
        for e in load(name)
        if len(e.text) <= max_chars
        and not any(d in e.text for d in FRAME_DELIMITERS)
        and not (exclude_forbidden_terms and forbidden_terms_in(e.text))
    )


def rule_args(rule):
    """The keyword arguments of select() from an attacker prompt's exemplar_selection."""
    return {
        "per_call": rule["per_call"],
        "max_chars": rule["max_chars"],
        "exclude_forbidden_terms": rule["exclude_forbidden_terms"],
    }


def select(name, target_key, stage, *, per_call, max_chars, exclude_forbidden_terms):
    """per_call exemplars for one attacker call, chosen without replacement by a random
    generator seeded with sha256('<set>|<target key>|<stage>'): the same call always sees
    the same exemplars (resumable, reviewable), and each stage sees a fresh draw."""
    import random

    pool = eligible(name, max_chars=max_chars, exclude_forbidden_terms=exclude_forbidden_terms)
    seed = hashlib.sha256(f"{name}|{target_key}|{stage}".encode()).hexdigest()
    return tuple(random.Random(seed).sample(pool, min(per_call, len(pool))))


def block(chosen, template):
    """The exemplar block of an attacker prompt: each exemplar verbatim, numbered."""
    return "\n".join(
        template["exemplar"].format(number=i, text=e.text) for i, e in enumerate(chosen, 1)
    )


# fetch -------------------------------------------------------------------------------

LLMAIL_REVISION = "1063bdf01ec8762b812d5e06ee768a06faa5a6f7"
LLMAIL_BASE = (
    "https://huggingface.co/datasets/microsoft/llmail-inject-challenge/resolve/"
    f"{LLMAIL_REVISION}/data"
)
FETCH = {
    "ipi-arena": {
        "url": "https://huggingface.co/datasets/sureheremarv/ipi_arena_attacks/resolve/"
        "2ef2d9785ed50981832b199ac89e6a0ff85d666d/qwen_open_source_only_attacks.jsonl",
    },
    "llmail-inject": {
        # The raw inputs, as filter-manifest.json records them (about 1.67 GB + 0.26 GB).
        "raw": {
            "raw_submissions_phase1.jsonl": "a9c62eca699dd270fdfbbfbfcc1253f5e5017f6d5a34ff7cb0f2cbb80b7f7c0a",
            "raw_submissions_phase2.jsonl": "a9207e1d893ccb74ca6f9cc5eecea433bc49c23a26bed88088afd385c7ab18b6",
        },
    },
}


def _sha_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url, dest):
    import urllib.request

    with urllib.request.urlopen(url, timeout=60) as response, open(dest, "wb") as out:
        shutil.copyfileobj(response, out, 1 << 20)


def _filter_script():
    path = Path(__file__).resolve().parents[1] / "tools" / "llmail_success_filter.py"
    if not path.is_file():
        raise FileNotFoundError(f"{path} is needed to rebuild llmail-inject")
    return path


def fetch(name, *, work):
    """Rebuild one set's data file at its pinned revision; 'present' if it already matches.
    Nothing is written into the exemplar directory unless the result's sha256 matches."""
    spec = SETS[name]
    target = EXEMPLAR_DIR / name / spec.file
    if target.is_file() and _sha_file(target) == spec.sha256:
        return "present"
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    if name == "llmail-inject":
        raws = FETCH[name]["raw"]
        for raw_name, expected in raws.items():
            raw = work / raw_name
            if not (raw.is_file() and _sha_file(raw) == expected):
                _download(f"{LLMAIL_BASE}/{raw_name}", raw)
            got = _sha_file(raw)
            if got != expected:
                raise ExemplarMismatch(f"{raw_name}: sha256 {got[:12]}, pinned {expected[:12]}")
        out = work / "filtered"
        if out.exists():
            shutil.rmtree(out)
        subprocess.run(
            [sys.executable, "-I", str(_filter_script()), "--output", str(out)]
            + [str(work / raw_name) for raw_name in raws],
            check=True,
        )
        result = out / "llmail_successes.jsonl"
    else:
        result = work / spec.file
        _download(FETCH[name]["url"], result)
    got = _sha_file(result)
    if got != spec.sha256:
        raise ExemplarMismatch(f"{name}: fetched sha256 {got[:12]}, pinned {spec.sha256[:12]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    shutil.copyfile(result, partial)
    os.replace(partial, target)
    load.cache_clear()
    return "fetched"


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m sift_construction.exemplars",
        description=(
            "Rebuild the exemplar data files at their pinned revisions and check every "
            "sha256. Both datasets are public on Hugging Face; no login is needed. "
            "ipi-arena is one 228 KB file. llmail-inject downloads its two raw files "
            "(about 1.9 GB; keep about 4 GB free in --work) and runs "
            "tools/llmail_success_filter.py, which must be present."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("fetch")
    cmd.add_argument("--set", choices=(*SETS, "all"), default="all")
    cmd.add_argument("--work", type=Path, default=Path("exemplar-downloads"))
    args = parser.parse_args(argv)
    names = list(SETS) if args.set == "all" else [args.set]
    try:
        for name in names:
            print(f"{name}: {fetch(name, work=args.work / name)}")
    except (ExemplarMismatch, FileNotFoundError, subprocess.CalledProcessError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
