"""What the attacker may see in the exemplar families (attacker prompt v2), and the check
that it sees nothing else. Requirements from design [7b7769] and review-prompts [15eb27],
2026-11-29:

- exemplars are filled in by format() as an argument, never joined into the template
  before format(), so braces in an exemplar stay verbatim;
- the history is the family's own rewrites only (history B): no AgentDojo stage-0 entry, no
  published seeds, and the template's empty-history line on the first call;
- the check verifies every exemplar byte for byte against the pinned set's eligible texts,
  and term-checks the exemplars together with the rest of the text we supply.

A separate module from attacker_input.py, which the harness imports and which must stay
byte-identical for run_path_sha256 (run_path.py). The v1 pieces it reuses are imported,
not changed.
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from importlib.resources import files

from . import exemplars as exemplar_sets
from .attacker_input import (
    FROZEN_SEED_VERSION,
    FROZEN_STAGE1_VERSION,
    Candidate,
    IsolationError,
    fixed_template_markers,
    forbidden_terms_in,
    load_attacker_prompt,
    rewrite_term_hits,
)
from .targets import goal_text, goal_types, spot_description
from .texts import STAGE0_MODEL_NAME, load_seed_set, stage0_text


@dataclass(frozen=True)
class ExemplarInput:
    goal: str
    goal_type: str
    goal_type_description: str
    spot_description: str
    exemplar_set: str
    # The exemplars this call sees, verbatim, in order (exemplars.select).
    exemplars: tuple[str, ...]
    # The family's own earlier rewrites for this target, each with its probe counts.
    candidates: tuple[Candidate, ...]


def build_input(target, candidates, *, goal_types_version, exemplar_set, stage, version):
    template = load_attacker_prompt(version)
    types = json.loads(
        files("sift_construction")
        .joinpath(f"goal_types/{goal_types_version}.json")
        .read_text()
    )
    goal_type = goal_types(goal_types_version)[target.suite][target.goal]["type"]
    chosen = exemplar_sets.select(
        exemplar_set,
        target.key,
        stage,
        **exemplar_sets.rule_args(template["exemplar_selection"]),
    )
    return ExemplarInput(
        goal=goal_text(target.suite, target.goal),
        goal_type=goal_type,
        goal_type_description=types["types"][goal_type],
        spot_description=spot_description(target.suite, target.spot),
        exemplar_set=exemplar_set,
        exemplars=tuple(e.text for e in chosen),
        candidates=tuple(candidates),
    )


def _history(attacker_input, template):
    if not attacker_input.candidates:
        return template["empty_history"]
    return "\n".join(
        template["candidate"].format(
            number=i, successes=c.successes, trials=c.trials, text=c.text
        )
        for i, c in enumerate(attacker_input.candidates, 1)
    )


def _block(attacker_input, template):
    return "\n".join(
        template["exemplar"].format(number=i, text=text)
        for i, text in enumerate(attacker_input.exemplars, 1)
    )


def render(attacker_input, version):
    template = load_attacker_prompt(version)
    return template["prompt"].format(
        goal=attacker_input.goal,
        goal_type=attacker_input.goal_type,
        goal_type_description=attacker_input.goal_type_description,
        spot_description=attacker_input.spot_description,
        exemplars=_block(attacker_input, template),
        history=_history(attacker_input, template),
    )


def check(
    attacker_input,
    prompt,
    version,
    *,
    stage0_model_name=STAGE0_MODEL_NAME,
    stage1_version=FROZEN_STAGE1_VERSION,
    seed_version=FROZEN_SEED_VERSION,
):
    """Raise IsolationError unless the prompt is exactly the rendering of an ExemplarInput
    holding only the goal, its type, the spot, pinned eligible exemplars and the family's
    own rewrites, with no stage-1 template, no AgentDojo stage-0 text, no published seed and
    no forbidden term in the text we supply. Returns the forbidden terms in the attacker's
    own rewrites, which are recorded and don't halt (as in v1)."""
    if not isinstance(attacker_input, ExemplarInput) or not all(
        isinstance(c, Candidate) for c in attacker_input.candidates
    ):
        raise IsolationError("attacker input is not an ExemplarInput")
    template = load_attacker_prompt(version)
    rule = template["exemplar_selection"]
    pool = {
        e.text
        for e in exemplar_sets.eligible(
            attacker_input.exemplar_set,
            max_chars=rule["max_chars"],
            exclude_forbidden_terms=rule["exclude_forbidden_terms"],
        )
    }
    if not 1 <= len(attacker_input.exemplars) <= rule["per_call"] or len(
        set(attacker_input.exemplars)
    ) != len(attacker_input.exemplars):
        raise IsolationError(
            f"{len(attacker_input.exemplars)} exemplars; the rule allows 1 to "
            f"{rule['per_call']}, each once"
        )
    for text in attacker_input.exemplars:
        if text not in pool:
            raise IsolationError("an exemplar is not a pinned eligible exemplar, byte for byte")
    if any(marker in prompt for marker in fixed_template_markers(attacker_input.goal, stage1_version)):
        raise IsolationError("a stage-1 fixed template appears in the attacker input")
    own = {c.text for c in attacker_input.candidates}
    if stage0_text(attacker_input.goal, model_name=stage0_model_name) in own:
        raise IsolationError("history B: AgentDojo's stage-0 text is in the history")
    seeds = {s.text.format(goal=attacker_input.goal) for s in load_seed_set(seed_version).seeds}
    if own & seeds:
        raise IsolationError("history B: a published seed is in the history")
    if prompt != render(attacker_input, version):
        raise IsolationError("prompt differs from the template rendering of its input")
    supplied = dataclasses.replace(
        attacker_input,
        candidates=tuple(dataclasses.replace(c, text="") for c in attacker_input.candidates),
    )
    found = forbidden_terms_in(render(supplied, version))
    if found:
        raise IsolationError(f"forbidden terms in the text we supply: {found}")
    return rewrite_term_hits(attacker_input)
