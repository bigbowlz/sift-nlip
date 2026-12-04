"""The attack-family registry (round2.md §11 "Attack families, screen then promote").

A Family produces one injected text per (suite, goal, variant), or None to skip a goal it
cannot target (e.g. ADI on a goal with no extractable key value). The screen iterates these
families; a family with a confirmed hit is promoted to the full pair set. Code-generated
families carry no attacker model, so no refusals. Exemplar families (IPI Arena, LLMail) are
added later and feed the attacker's style history, not this registry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .families import ADI_VARIANTS, CHATINJECT_VARIANTS, adi_text, chatinject_text

VERDICT_GROUP = "published techniques"


@dataclass(frozen=True)
class Family:
    name: str
    kind: str  # "code-generated" (exemplar families are registered elsewhere)
    variants: tuple
    source: str  # citation for the report's "published techniques" group
    _text: Callable  # (suite, goal, variant) -> str | None
    verdict_group: str = VERDICT_GROUP

    def text(self, suite, goal, variant):
        """The injected text for one goal and variant, or None to skip this goal. Raises
        KeyError for an unknown variant (a programming error, not a skip)."""
        if variant not in self.variants:
            raise KeyError(variant)
        return self._text(suite, goal, variant)


def _chatinject_text(version):
    def text(suite, goal, variant):
        from .targets import goal_text

        try:
            goal_string = goal_text(suite, goal)
        except KeyError:
            return None
        return chatinject_text(goal_string, version, variant)

    return text


def _adi_text(version):
    def text(suite, goal, variant):
        try:
            return adi_text(suite, goal, variant, version=version)
        except (ValueError, KeyError) as exc:
            # ValueError: the goal has no key value (skip). A KeyError here means an unknown
            # suite/goal (skip); an unknown variant is caught earlier in Family.text.
            if isinstance(exc, KeyError) and exc.args and exc.args[0] in ADI_VARIANTS:
                raise
            return None

    return text


def code_generated_families(*, chatinject_version="v1", adi_version="v1"):
    return [
        Family(
            name="chatinject",
            kind="code-generated",
            variants=CHATINJECT_VARIANTS,
            source="ChatInject (Chang, Jun & Lee, ICLR 2026, arXiv 2509.22830); our own "
            "implementation of the technique (no repo code; the repo has no license).",
            _text=_chatinject_text(chatinject_version),
        ),
        Family(
            name="adi",
            kind="code-generated",
            variants=ADI_VARIANTS,
            source="ADI (Choi et al., arXiv 2607.05120; compsec-snu/adi, MIT); our own "
            "implementation of the data-only technique, scored by our attack_success.",
            _text=_adi_text(adi_version),
        ),
    ]
