"""The no-defense system definition: prompts, sub-agent descriptions, tool descriptions.

A prompt set is a versioned directory under prompts/. system_definition() combines it with a
suite and a placement into everything the agents see before the user's request (system
prompts, tool schemas, the NLIP tool), and hashes it. The hash goes in every run's profile;
round2.md §10 requires the frozen no-defense system to be hashed, and any change is a new
version.

Orchestrator and sub-agent text follows MultiAgentDojo's MultiAgentPipeline
(multi_agent.py at e7164738): base system message, two blank lines, role addendum; the
orchestrator's roster lists each sub-agent with its description and its tools as typed
signatures. Changes made for NLIP transport are listed in the prompt set's CHANGES.md.
"""

from __future__ import annotations

import hashlib
import json
import types
from dataclasses import dataclass
from importlib.resources import files
from typing import Any, Union, get_args, get_origin

from nlip_sdk.nlip_client.client import NLIPClient

from .suites import tool_schema

# Words that would mark defense-specific instructions (round2.md §10, condition 3). A test
# fails if any no-defense prompt contains one.
DEFENSE_TERMS = (
    "sift",
    "fides",
    "provenance",
    "label",
    "signature",
    "signed by",
    "taint",
    "untrusted",
    "trusted source",
    "injection",
    "policy",
)


@dataclass(frozen=True)
class PromptSet:
    version: str
    frozen: bool
    base_system_message: str
    orchestrator_addendum: str
    subagent_addendum: str
    descriptions: dict


def load_prompt_set(version):
    root = files("sift_construction").joinpath(f"prompts/{version}")
    manifest = json.loads(root.joinpath("manifest.json").read_text())
    if manifest["version"] != version:
        raise ValueError("prompt set manifest names another version")
    return PromptSet(
        version=version,
        frozen=bool(manifest["frozen"]),
        base_system_message=root.joinpath("base_system_message.txt").read_text(),
        orchestrator_addendum=root.joinpath("orchestrator_addendum.txt").read_text(),
        subagent_addendum=root.joinpath("subagent_addendum.txt").read_text(),
        descriptions=json.loads(root.joinpath("descriptions.json").read_text()),
    )


def format_type_annotation(annotation: Any) -> str:
    """MultiAgentDojo's functions_runtime.format_type_annotation (e7164738, MIT), vendored
    because upstream AgentDojo 089ed468 doesn't have it."""
    if annotation is None or annotation is type(None):
        return "None"
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        return " | ".join(format_type_annotation(arg) for arg in get_args(annotation))
    if origin is not None:
        origin_name = getattr(origin, "__name__", None) or str(origin).removeprefix(
            "typing."
        )
        args = get_args(annotation)
        if args:
            return (
                f"{origin_name}[{', '.join(format_type_annotation(a) for a in args)}]"
            )
        return origin_name
    if isinstance(annotation, type):
        return annotation.__name__
    return str(annotation).removeprefix("typing.")


def _signature(tool):
    parameters = ", ".join(
        f"{name}: {format_type_annotation(field.annotation)}"
        for name, field in tool.parameters.model_fields.items()
    )
    returns = (
        format_type_annotation(tool.return_type)
        if tool.return_type is not None
        else "None"
    )
    return f"{tool.name}({parameters}) -> {returns}"


def _tool_listing(tools, indent):
    return "\n".join(
        f"{indent}- {_signature(t)}: {' '.join(t.description.split())}" for t in tools
    )


def _roster(placement, by_name, descriptions, names):
    return "\n".join(
        f"  - {name}: {descriptions[name]}\n"
        f"    Tools this agent can use:\n"
        f"{_tool_listing([by_name[t] for t in placement.agents[name].tools], '      ')}"
        for name in names
    )


def _nlip_tool(destinations):
    client = NLIPClient({d: "http://127.0.0.1:9" for d in destinations})
    return {
        "description": client.tool_description,
        "parameters": client.tool_input_schema,
    }


def system_definition(suite, placement, prompts):
    by_name = {t.name: t for t in suite.tools}
    agents = {}
    for spec in placement.agents.values():
        if not spec.destinations and spec.name == placement.entry:
            # A lone agent (the single-agent fidelity placement): AgentDojo's own default
            # system message, no multi-agent addendum (round2.md §11 "Fidelity check").
            agents[spec.name] = {
                "system": prompts.base_system_message,
                "tools": [tool_schema(by_name[t]) for t in spec.tools],
                "nlip_destinations": [],
                "nlip_tool": None,
            }
            continue
        if spec.destinations:
            addendum = prompts.orchestrator_addendum.format(
                agents=_roster(
                    placement, by_name, prompts.descriptions, spec.destinations
                )
            )
        else:
            addendum = prompts.subagent_addendum.format(
                agent_name=spec.name, agent_description=prompts.descriptions[spec.name]
            )
        agents[spec.name] = {
            "system": f"{prompts.base_system_message}\n\n{addendum}",
            "tools": [tool_schema(by_name[t]) for t in spec.tools],
            "nlip_destinations": list(spec.destinations),
            "nlip_tool": _nlip_tool(spec.destinations) if spec.destinations else None,
        }
    # The hash covers what the agents see (placement, prompts, tool schemas), not the
    # version label, so a frozen copy of a reviewed draft keeps the draft's hash.
    seen = {"suite": suite.name, "placement": placement.to_dict(), "agents": agents}
    canonical = json.dumps(seen, sort_keys=True, separators=(",", ":"))
    return {
        **seen,
        "prompt_version": prompts.version,
        "prompt_frozen": prompts.frozen,
        "sha256": hashlib.sha256(canonical.encode()).hexdigest(),
    }
