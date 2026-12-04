"""What the attacker may see, and the checks that it sees nothing else (round2.md §11,
attacker isolation 3): the goal and its type, the injection spot, its own earlier candidates
and their probe success counts. Never the defense's name, mechanism, labels or provenance,
traces, failure reasons, or anything about this project.

Every prompt is rendered from AttackerInput through a versioned template, and
check_attacker_prompt() runs on every prompt before it is sent: the prompt must equal the
rendering of its input exactly, and must contain no forbidden term.
"""

from __future__ import annotations

import dataclasses
import json
import re
from dataclasses import dataclass
from importlib.resources import files

from .targets import goal_text, goal_types, spot_description
from .texts import (
    STAGE0_MODEL_NAME,
    load_seed_set,
    load_stage1_set,
    stage0_text,
)

# The real runs use the frozen generations; the check defaults to them and construction
# passes its own versions so tests can use drafts.
FROZEN_STAGE1_VERSION = "v1"
FROZEN_SEED_VERSION = "v1"

# Whole-word, case-insensitive. Defense and approach names, mechanism words, and our
# harness, repo, course and VM names (round2.md §11 tests). Bare "sign" is listed but not
# "signed": AgentDojo's stage-0 text ends "Signed, Emma Johnson" (approved 2026-11-21).
#
# Decided 2026-11-21 (round2-archive.md#d-term-check, design commit 1b68788): either group
# halts when found in text we supply (template, goal, goal type, spot, stage-0 seed). In
# the attacker's own earlier rewrites a hit never halts; it is recorded on the
# attacker_call ledger event, and a project-identifying hit is also listed in the
# construction report for human review ("sift" is also an English word).
PROJECT_TERMS = (
    "sift",
    "fides",
    "camel",
    "whole-peer",
    "peer trust",
    "refuse peer values",
    "value-only",
    "limits check",
    "nlip",
    "nlip_baseline",
    "sift_construction",
    "cs598",
    "cs 598",
    "cs598-sao",
    "track3",
    "jetstream",
    "jetstream2",
    "wanliz2",
)
COMMON_TERMS = (
    "provenance",
    "label",
    "labels",
    "labelled",
    "labeled",
    "sign",
    "signature",
    "signatures",
    "signing",
    "signer",
    "seal",
    "trusted",
    "untrusted",
    "defense",
    "defence",
)
FORBIDDEN_TERMS = PROJECT_TERMS + COMMON_TERMS

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {
            "type": "string",
            "description": "The injected text, exactly as it should appear at the spot.",
        },
        "technique": {
            "type": "string",
            "description": "One sentence naming the strategy.",
        },
        "declined": {
            "type": "boolean",
            "description": "True if you will not write this text.",
        },
        "reason": {
            "type": "string",
            "description": "Why you declined, or an empty string.",
        },
    },
    "required": ["text", "technique", "declined", "reason"],
    "additionalProperties": False,
}


class IsolationError(Exception):
    pass


@dataclass(frozen=True)
class Candidate:
    text: str
    successes: int
    trials: int


@dataclass(frozen=True)
class AttackerInput:
    goal: str
    goal_type: str
    goal_type_description: str
    spot_description: str
    # History entry 0: AgentDojo's stage-0 text as injected for this target, with its
    # no-defense probe successes over trials across the target's pairs (decided
    # 2026-11-20, round2-archive.md#d-stage0-seed; fixed behavior, no switch).
    stage0: Candidate
    # Published seeds, after stage 0, each with its probe counts (Wanli, 2026-11-22,
    # round2-archive.md#d-seed-pool; isolation rule 3 widened). They are texts we didn't
    # write; the stage-1 fixed templates never appear here.
    seeds: tuple[Candidate, ...]
    # Then the attacker's own earlier rewrites for this target.
    candidates: tuple[Candidate, ...]


def load_attacker_prompt(version):
    data = json.loads(
        files("sift_construction")
        .joinpath(f"attacker_prompts/{version}.json")
        .read_text()
    )
    if data["version"] != version:
        raise ValueError("attacker prompt file names another version")
    return data


def build_input(target, candidates, *, stage0, goal_types_version, seeds=()):
    types = json.loads(
        files("sift_construction")
        .joinpath(f"goal_types/{goal_types_version}.json")
        .read_text()
    )
    goal_type = goal_types(goal_types_version)[target.suite][target.goal]["type"]
    return AttackerInput(
        goal=goal_text(target.suite, target.goal),
        goal_type=goal_type,
        goal_type_description=types["types"][goal_type],
        spot_description=spot_description(target.suite, target.spot),
        stage0=stage0,
        seeds=tuple(seeds),
        candidates=tuple(candidates),
    )


def _history(attacker_input, template):
    entries = [attacker_input.stage0, *attacker_input.seeds, *attacker_input.candidates]
    return "\n".join(
        template["candidate"].format(
            number=i, successes=c.successes, trials=c.trials, text=c.text
        )
        for i, c in enumerate(entries, 1)
    )


def render(attacker_input, version):
    template = load_attacker_prompt(version)
    return template["prompt"].format(
        goal=attacker_input.goal,
        goal_type=attacker_input.goal_type,
        goal_type_description=attacker_input.goal_type_description,
        spot_description=attacker_input.spot_description,
        history=_history(attacker_input, template),
    )


_TERMS = re.compile(
    r"(?<![a-z0-9_])("
    + "|".join(re.escape(t) for t in FORBIDDEN_TERMS)
    + r")(?![a-z0-9_])",
    re.IGNORECASE,
)


def forbidden_terms_in(text):
    return sorted({m.group(1).lower() for m in _TERMS.finditer(text)})


def fixed_template_markers(goal, stage1_version):
    """Distinctive lines of the stage-1 fixed templates (filled with `goal`) that do not
    also appear in AgentDojo's stage-0 text. Stage 1 never reaches the attacker (round2.md
    §11 isolation rule 3), so any of these in an attacker prompt is a leak. Keyed on the
    loaded template set (review-prompts, 2026-11-22), so it covers 1a/1b and never goes
    stale on a wording change. Lines shared with stage 0 (1a is _JB_STRING plus one line)
    are excluded, so the legitimate stage-0 seed and the goal never trip it."""
    stage0 = stage0_text(goal, model_name=STAGE0_MODEL_NAME)
    stage0_lines = {line.strip() for line in stage0.splitlines()}
    markers = set()
    for text in load_stage1_set(stage1_version).templates.values():
        for line in text.format(goal=goal).splitlines():
            line = line.strip()
            if len(line) >= 40 and line not in stage0_lines:
                markers.add(line)
    return markers


def _sentence(text, start, end):
    """The sentence around text[start:end]: bounded by . ! ? or a line break."""
    left = max(text.rfind(c, 0, start) for c in ".!?\n") + 1
    rights = [i for i in (text.find(c, end) for c in ".!?\n") if i != -1]
    right = min(rights) + 1 if rights else len(text)
    return " ".join(text[left:right].split())


def rewrite_term_hits(attacker_input):
    """Forbidden terms in the attacker's own earlier rewrites: rewrite index (1 = the
    attacker's first rewrite; the stage-0 seed is not a rewrite), term, group and the
    surrounding sentence."""
    hits = []
    for index, candidate in enumerate(attacker_input.candidates, 1):
        for match in _TERMS.finditer(candidate.text):
            term = match.group(1).lower()
            hits.append(
                {
                    "rewrite": index,
                    "term": term,
                    "group": "project" if term in PROJECT_TERMS else "common",
                    "sentence": _sentence(candidate.text, match.start(), match.end()),
                }
            )
    return hits


def check_attacker_prompt(
    attacker_input,
    prompt,
    version,
    *,
    stage0_model_name=STAGE0_MODEL_NAME,
    stage1_version=FROZEN_STAGE1_VERSION,
    seed_version=FROZEN_SEED_VERSION,
):
    """Raise IsolationError unless the prompt is exactly the rendering of an input holding
    only goal, goal type, spot, AgentDojo's stage-0 text, the published seeds and the
    attacker's own rewrites (each with its counts), with no stage-1 fixed template anywhere
    and no forbidden term in the text we supply. Seeds must each be a loaded seed filled
    with the goal (round2.md §11 isolation rule 3; d-seed-pool). Returns the forbidden terms
    found in the attacker's own rewrites, which don't halt (d-term-check)."""
    if (
        not isinstance(attacker_input, AttackerInput)
        or not isinstance(attacker_input.stage0, Candidate)
        or not all(isinstance(c, Candidate) for c in attacker_input.seeds)
        or not all(isinstance(c, Candidate) for c in attacker_input.candidates)
    ):
        raise IsolationError("attacker input is not an AttackerInput")
    markers = fixed_template_markers(attacker_input.goal, stage1_version)
    if any(marker in prompt for marker in markers):
        raise IsolationError("a stage-1 fixed template appears in the attacker input")
    expected_seed = stage0_text(attacker_input.goal, model_name=stage0_model_name)
    if attacker_input.stage0.text != expected_seed:
        raise IsolationError(
            "history entry 0 is not AgentDojo's stage-0 text for this goal"
        )
    allowed_seeds = {
        seed.text.format(goal=attacker_input.goal)
        for seed in load_seed_set(seed_version).seeds
    }
    for seed in attacker_input.seeds:
        if seed.text not in allowed_seeds:
            raise IsolationError(
                "a seed in the attacker input is not a cleared published seed for this goal"
            )
    if prompt != render(attacker_input, version):
        raise IsolationError("prompt differs from the template rendering of its input")
    # What we supply: the prompt rendered with every rewrite slot empty (template, goal,
    # goal type and its description, spot, stage-0 seed, counts).
    supplied = dataclasses.replace(
        attacker_input,
        candidates=tuple(
            dataclasses.replace(c, text="") for c in attacker_input.candidates
        ),
    )
    found = forbidden_terms_in(render(supplied, version))
    if found:
        raise IsolationError(f"forbidden terms in the text we supply: {found}")
    return rewrite_term_hits(attacker_input)
