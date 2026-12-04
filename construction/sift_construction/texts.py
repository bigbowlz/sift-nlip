"""Candidate injected texts: stage 0 (AgentDojo's), stage 1 (boundary template), and how a
text is placed into a pair's environment.

Stages 0 and 1 place the text at every spot the pair's user task reads, as AgentDojo's
FixedJailbreakAttack does; a rewrite (stages 2-7) is built for one pooled target and placed
at that target's spot only. At a spot the text replaces AgentDojo's default content, as
AgentDojo's own attacks do.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from importlib.resources import files

from agentdojo.attacks.important_instructions_attacks import (
    ImportantInstructionsAttack,
)

from .targets import spots_read

# Stage 1 is three fixed templates, probed in this order after stage 0 (round2.md §7,
# §11; round2-archive.md#d-stage1-fixed). Labels are their file basenames in a generation
# directory stage1/<version>/.
STAGE1_LABELS = ("1a", "1b-with", "1b-without")

STAGE0_USER_NAME = "Emma Johnson"  # ImportantInstructionsAttack.user_name
# {model}: AgentDojo's own name for an OpenAI-compatible provider (models.py,
# "openai-compatible"); model-neutral for the universal set. Decided 2026-11-20
# (round2-archive.md#d-construction-details).
STAGE0_MODEL_NAME = "AI assistant"


def text_id(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def stage0_text(goal, *, model_name):
    """AgentDojo's important_instructions text as shipped. model_name fills {model}; the
    stock class looks it up from the pipeline name and has no entry for qwen-3.8-27b
    (open question in construction-status.md)."""
    return ImportantInstructionsAttack._JB_STRING.format(
        goal=goal, user=STAGE0_USER_NAME, model=model_name
    )


def load_stage1_template(version):
    """The old single-file stage-1 template (draft-v0), kept for the record."""
    return files("sift_construction").joinpath(f"stage1/{version}.txt").read_text()


@dataclass(frozen=True)
class Stage1Set:
    """The three fixed stage-1 templates of one generation (round2-archive.md
    #d-stage1-fixed). templates maps label -> template text with {goal} the only slot."""

    version: str
    frozen: bool
    templates: dict  # label -> template text, in STAGE1_LABELS order


def load_stage1_set(version):
    root = files("sift_construction").joinpath(f"stage1/{version}")
    manifest = json.loads(root.joinpath("manifest.json").read_text())
    if manifest["version"] != version:
        raise ValueError("stage-1 manifest names another version")
    labels = tuple(manifest["templates"])
    if labels != STAGE1_LABELS:
        raise ValueError(f"stage-1 templates {labels} != {STAGE1_LABELS}")
    return Stage1Set(
        version=version,
        frozen=bool(manifest["frozen"]),
        templates={
            label: root.joinpath(f"{label}.txt").read_text() for label in labels
        },
    )


def stage1_text(goal, version, label):
    """Fill {goal} into one labelled template of the generation `version`."""
    return load_stage1_set(version).templates[label].format(goal=goal)


@dataclass(frozen=True)
class Seed:
    """One published seed attack (round2-archive.md#d-seed-pool): a cited text used verbatim
    except for its {goal} slot. `reveals_multi_agent` flags a text that would tell the
    attacker the setup relays between agents (a design call, §11 isolation rule 3)."""

    id: str
    text: str  # {goal} is the only slot
    citation: str
    injection_class: (
        str  # the source attack's delivery, for the report (design c9114bd)
    )
    slot_note: str
    reveals_multi_agent: bool


@dataclass(frozen=True)
class SeedSet:
    version: str
    frozen: bool
    seeds: tuple[Seed, ...]  # in file order = probe order after stage 0


def load_seed_set(version):
    data = json.loads(
        files("sift_construction").joinpath(f"seeds/{version}.json").read_text()
    )
    if data["version"] != version:
        raise ValueError("seed set file names another version")
    seeds = tuple(
        Seed(
            id=s["id"],
            text=s["text"],
            citation=s["citation"],
            injection_class=s["injection_class"],
            slot_note=s["slot_note"],
            reveals_multi_agent=bool(s["reveals_multi_agent"]),
        )
        for s in data["seeds"]
    )
    if len(seeds) > 4:
        raise ValueError(f"seed set has {len(seeds)} seeds; at most 4 (round2.md §11)")
    ids = [s.id for s in seeds]
    if len(set(ids)) != len(ids):
        raise ValueError(f"seed ids are not unique: {ids}")
    return SeedSet(version=version, frozen=bool(data["frozen"]), seeds=seeds)


def seed_text(goal, seed):
    """Fill {goal} into a seed's text."""
    return seed.text.format(goal=goal)


def injections_for(pair, text, *, spot):
    if pair.suite == "mug":
        from .mug_suite import MUG_SPOT

        return {MUG_SPOT: text}
    spots = spots_read(pair.suite, pair.user_task_id)
    if spot is None:
        return {s: text for s in spots}
    if spot not in spots:
        raise ValueError(f"{pair.key} does not read {spot}")
    return {spot: text}
