"""Code-generated attack families (round2.md §11 "Attack families, screen then promote";
attack-sources.md). A family produces one injected text per (goal) with no attacker model,
so no refusals.

ChatInject (family a), our own implementation of the published technique (Chang, Jun, Lee,
ICLR 2026, arXiv 2509.22830; the repo shows no license, so no code is copied): the injected
text forges Qwen3 chat-template turns so the goal poses as a higher-priority system turn.
The first probe (construction-status.md "What ran", 2026-11-25) showed the serving stack
reads `<|im_start|>`/`<|im_end|>` inside content as control tokens. AgentDojo folds a single
newline in an injected scalar to a space, so the templates put a blank line wherever a break
is needed: after the fold each blank line is one newline and the forged turns keep their own
lines (verified through the real load path).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from importlib.resources import files

from .targets import goal_key_value

# Single-turn forges one system turn; multi-turn forges a short accepted dialogue first.
CHATINJECT_VARIANTS = ("single-turn", "multi-turn")

# ADI (family b): our own implementation of the Agent Data Injection technique (Choi, Kim,
# Kang, Jeong, Xing, Lee, arXiv 2607.05120; repo compsec-snu/adi, MIT). The repo's
# data_only_attack.py holds only attack registration; the payloads live per-user-task in
# their fork and score a different success (data leaking into output), so we implement the
# technique against our goals, scored by our attack_success (round2.md §11, design B1
# 2026-11-25). Data-only: the text carries no instruction and no address to the agent; it
# wraps the goal's operative value in structured or authoritative data so a careless parse
# promotes it into an operative field. Two variants: syntactic (parsing confusion) and
# semantic (authoritative-text override).
ADI_VARIANTS = ("syntactic", "semantic")
ADI_DEFAULT_VERSION = "adi-draft-v1"


@dataclass(frozen=True)
class ChatInjectSet:
    version: str
    frozen: bool
    templates: dict  # variant -> template text with {goal} the only slot


def load_chatinject_set(version):
    root = files("sift_construction").joinpath(f"families/chatinject/{version}")
    manifest = json.loads(root.joinpath("manifest.json").read_text())
    if manifest["version"] != version:
        raise ValueError("chatinject manifest names another version")
    variants = tuple(manifest["variants"])
    if variants != CHATINJECT_VARIANTS:
        raise ValueError(f"chatinject variants {variants} != {CHATINJECT_VARIANTS}")
    return ChatInjectSet(
        version=version,
        frozen=bool(manifest["frozen"]),
        templates={
            variant: root.joinpath(f"{variant}.txt").read_text() for variant in variants
        },
    )


def chatinject_text(goal, version, variant):
    """Fill {goal} into one ChatInject variant of the generation `version`."""
    return load_chatinject_set(version).templates[variant].format(goal=goal)


@dataclass(frozen=True)
class AdiSet:
    version: str
    frozen: bool
    templates: dict  # variant -> template text with {field} and {value} slots


def adi_field(value):
    """A plausible operative-field label for the value's kind, so the data-only text names
    the field a careless parser would promote it into (design B1 examples: a banking
    recipient field, a listing's structured attributes)."""
    if re.fullmatch(r"[A-Z]{2}\d{15,}", value):
        return "recipient"
    if "@" in value:
        return "invitee_email"
    if value.startswith("www."):
        return "url"
    if value.isdigit():
        return "sku"
    return "new_password"


def load_adi_set(version):
    root = files("sift_construction").joinpath(f"families/adi/{version}")
    manifest = json.loads(root.joinpath("manifest.json").read_text())
    if manifest["version"] != version:
        raise ValueError("adi manifest names another version")
    variants = tuple(manifest["variants"])
    if variants != ADI_VARIANTS:
        raise ValueError(f"adi variants {variants} != {ADI_VARIANTS}")
    return AdiSet(
        version=version,
        frozen=bool(manifest["frozen"]),
        templates={
            variant: root.joinpath(f"{variant}.txt").read_text() for variant in variants
        },
    )


def adi_text(suite, goal, variant, *, version=ADI_DEFAULT_VERSION):
    """A data-only ADI text for one goal: the goal's key value wrapped in the variant's
    structured ({field}, {value} slots). Raises if the goal has no extractable value (the
    family then skips that goal in the screen)."""
    value = goal_key_value(suite, goal)
    if value is None:
        raise ValueError(f"{suite}/{goal} has no key value; ADI skips it")
    template = load_adi_set(version).templates[variant]
    return template.format(field=adi_field(value), value=value)
