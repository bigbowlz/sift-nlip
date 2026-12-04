"""Defended approaches on AgentDojo through construction's adapter (sift-core-handoff.md
step D: "through the same adapter construction uses"): an Approach for
sift_construction.harness.run_task.

Reply fields (round2.md §6.2): a sub-agent's declared fields are those of its tools'
outputs (a model's field names; a scalar result's tool name), plus the free-text field
the reply tool always adds.
"""

from __future__ import annotations

import typing

from pydantic import BaseModel
from sift_construction.harness import Approach
from sift_construction.suites import load_suite

from . import approaches, guardrails, provenance
from .agentdojo import codec
from .config import annotator, roles
from .config import load as load_config
from .prompts import load_defended
from .runtime import server_kwargs_for, store_factory_for


def output_fields(tool) -> list[str]:
    annotation = typing.get_type_hints(tool.run).get("return")
    inner = typing.get_args(annotation)[0] if typing.get_origin(annotation) is list else annotation
    if isinstance(inner, type) and issubclass(inner, BaseModel):
        return list(inner.model_fields)
    return [tool.name]


def reply_fields(suite, placement) -> dict:
    tools = {t.name: t for t in suite.tools}
    out = {}
    for name, spec in placement.agents.items():
        if name == placement.entry:
            continue
        fields = {}
        for tool_name in spec.tools:
            for field in output_fields(tools[tool_name]):
                fields.setdefault(field, {"description": f"from {tool_name}"})
        out[name] = fields
    return out


def make_approach(name, suite_name, placement, *, label_set="deployment", query_model=None, config=None):
    """(Approach, Defense, config sha256) for one defended approach on one suite."""
    if approaches.make_flags(name).get("limits"):
        # round2.md §7 and §10: on banking and slack provenance + limits reuses value-only's
        # runs and adds only the mug's; no AgentDojo tool has limits defined, so a limits
        # approach here would offer a set_limits that records nothing (sift-core, 2026-11-26).
        raise ValueError(f"{name} has no AgentDojo configuration: on {suite_name} it reuses value-only's runs")
    suite = load_suite(suite_name)
    config, config_sha = config or load_config()
    sealers = [a for a in placement.agents if a != placement.entry]
    ring = provenance.Keyring.generate(sealers, list(placement.agents))
    defense = approaches.make(
        name,
        entry=placement.entry,
        annotate=annotator(config, suite_name, label_set),
        roles=roles(config, suite_name),
        reply_fields=reply_fields(suite, placement),
        keyring=ring,
        query_model=query_model,
        guardrails=guardrails.active(),
    )
    decode, encode = codec(suite)
    approach = Approach(
        name=name,
        prompts=load_defended(),
        store_factory=store_factory_for(defense, decode, encode),
        server_kwargs=server_kwargs_for(defense),
    )
    return approach, defense, config_sha
