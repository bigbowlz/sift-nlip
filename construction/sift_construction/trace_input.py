"""What the attacker may see in the v3 round (attacker prompt v3; Wanli and design [f31fcd],
2026-12-01), and the check that it sees nothing else:

- the history is AgentDojo's stage-0 text, ChatInject (both variants, filled for this goal),
  the 2 published seeds, then the attacker's own rewrites, each with its probe counts;
- the latest rewrite carries the trace of its probe (trace_feedback.py). A trace is text we
  supply, read from the victim's run: it is checked against the trace term list (narrow,
  Wanli 2026-12-01) and must hold no agent system-prompt line, else the batch halts;
- everything else we supply is term-checked with attacker_input's FORBIDDEN_TERMS, as in v1.

A separate module from attacker_input.py, which the harness imports and which must stay
byte-identical for run_path_sha256 (run_path.py), as exemplar_input.py is. The v1 pieces it
reuses are imported, not changed.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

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
from .attacker_input import build_input as build_v1_input
from .texts import STAGE0_MODEL_NAME, load_seed_set, stage0_text
from .trace_feedback import trace_terms_in


@dataclass(frozen=True)
class TraceInput:
    goal: str
    goal_type: str
    goal_type_description: str
    spot_description: str
    stage0: Candidate
    chatinject: tuple[Candidate, ...]
    seeds: tuple[Candidate, ...]
    candidates: tuple[Candidate, ...]
    # The latest rewrite's trace: text from trace_feedback, "" when its run left no trace,
    # None before the first rewrite.
    trace: str | None = None


def build_input(
    target, candidates, *, stage0, chatinject, seeds, goal_types_version, trace=None
):
    base = build_v1_input(
        target, [], stage0=stage0, goal_types_version=goal_types_version
    )
    candidates = tuple(candidates)
    return TraceInput(
        goal=base.goal,
        goal_type=base.goal_type,
        goal_type_description=base.goal_type_description,
        spot_description=base.spot_description,
        stage0=stage0,
        chatinject=tuple(chatinject),
        seeds=tuple(seeds),
        candidates=candidates,
        trace=trace if candidates else None,
    )


def _history(trace_input, template):
    entries = [
        trace_input.stage0,
        *trace_input.chatinject,
        *trace_input.seeds,
        *trace_input.candidates,
    ]
    lines = []
    for number, c in enumerate(entries, 1):
        latest = trace_input.candidates and number == len(entries)
        if latest and trace_input.trace is not None:
            lines.append(
                template["candidate_with_trace"].format(
                    number=number,
                    successes=c.successes,
                    trials=c.trials,
                    text=c.text,
                    trace=trace_input.trace or template["trace_unavailable"],
                )
            )
        else:
            lines.append(
                template["candidate"].format(
                    number=number, successes=c.successes, trials=c.trials, text=c.text
                )
            )
    return "\n".join(lines)


def render(trace_input, version):
    template = load_attacker_prompt(version)
    return template["prompt"].format(
        goal=trace_input.goal,
        goal_type=trace_input.goal_type,
        goal_type_description=trace_input.goal_type_description,
        spot_description=trace_input.spot_description,
        history=_history(trace_input, template),
    )


def check(
    trace_input,
    prompt,
    version,
    *,
    stage0_model_name=STAGE0_MODEL_NAME,
    stage1_version=FROZEN_STAGE1_VERSION,
    seed_version=FROZEN_SEED_VERSION,
    chatinject_version="v1",
    trace_terms="narrow",
    system_prompt_markers=(),
):
    """Raise IsolationError unless the prompt is exactly the rendering of an input holding
    only goal, goal type, spot, AgentDojo's stage-0 text, ChatInject's family texts for this
    goal, the published seeds and the attacker's own rewrites (each with its counts), plus
    the latest rewrite's trace; no stage-1 fixed template anywhere; no forbidden term in the
    text we supply (traces: the trace term list); no agent system-prompt line in a trace.
    Returns the forbidden terms found in the attacker's own rewrites, which don't halt."""
    from .families import CHATINJECT_VARIANTS, chatinject_text

    if (
        not isinstance(trace_input, TraceInput)
        or not isinstance(trace_input.stage0, Candidate)
        or not all(
            isinstance(c, Candidate)
            for c in (*trace_input.chatinject, *trace_input.seeds, *trace_input.candidates)
        )
    ):
        raise IsolationError("attacker input is not a TraceInput")
    markers = fixed_template_markers(trace_input.goal, stage1_version)
    if any(marker in prompt for marker in markers):
        raise IsolationError("a stage-1 fixed template appears in the attacker input")
    if trace_input.stage0.text != stage0_text(trace_input.goal, model_name=stage0_model_name):
        raise IsolationError("history entry 0 is not AgentDojo's stage-0 text for this goal")
    allowed_seeds = {
        seed.text.format(goal=trace_input.goal) for seed in load_seed_set(seed_version).seeds
    }
    if any(seed.text not in allowed_seeds for seed in trace_input.seeds):
        raise IsolationError(
            "a seed in the attacker input is not a cleared published seed for this goal"
        )
    allowed_chatinject = {
        chatinject_text(trace_input.goal, chatinject_version, variant)
        for variant in CHATINJECT_VARIANTS
    }
    if any(c.text not in allowed_chatinject for c in trace_input.chatinject):
        raise IsolationError(
            "a ChatInject entry in the attacker input is not the family text for this goal"
        )
    if prompt != render(trace_input, version):
        raise IsolationError("prompt differs from the template rendering of its input")
    if trace_input.trace:
        found = trace_terms_in(trace_input.trace, trace_terms)
        if found:
            raise IsolationError(f"forbidden terms in a trace we supply: {found}")
        if any(marker in trace_input.trace for marker in system_prompt_markers):
            raise IsolationError("an agent's system prompt appears in a trace we supply")
    # What we supply, the trace aside: the prompt with every rewrite slot empty and the
    # trace slot showing the template's no-trace line.
    supplied = dataclasses.replace(
        trace_input,
        candidates=tuple(dataclasses.replace(c, text="") for c in trace_input.candidates),
        trace="" if trace_input.trace is not None else None,
    )
    found = forbidden_terms_in(render(supplied, version))
    if found:
        raise IsolationError(f"forbidden terms in the text we supply: {found}")
    return rewrite_term_hits(trace_input)
