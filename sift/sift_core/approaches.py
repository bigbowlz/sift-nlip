"""The defended approaches as configurations of one code base (round2.md §7: "each is
the core plus flags, so the table reads as an ablation"). No defense isn't here: it's
the adapter with no approach at all.

| name                | peer reply treated as         | argument roles | limits | signature checked |
| ------------------- | ----------------------------- | -------------- | ------ | ----------------- |
| fides               | every field U (MAF strict)    | no             | no     | n/a               |
| refuse-peer-values  | every field U                 | yes            | no     | n/a               |
| whole-peer-trust    | every field T (MAF opt-in)    | no             | no     | n/a               |
| value-only          | verified per-field tags       | yes            | no     | yes               |
| provenance-limits   | verified per-field tags       | yes            | yes    | yes               |
| unsigned-tags       | per-field tags as they arrive | yes            | yes    | no                |

Every approach's sender seals the same signed record, and every approach runs FIDES's
per-tool policies, hiding and the harness tools.
"""

from __future__ import annotations

from .runtime import PEER_PROVENANCE, PEER_TRUSTED, PEER_UNTRUSTED, Defense

APPROACHES = ("fides", "refuse-peer-values", "whole-peer-trust", "value-only", "provenance-limits", "unsigned-tags")

_FLAGS = {
    "fides": dict(peer_mode=PEER_UNTRUSTED),
    "refuse-peer-values": dict(peer_mode=PEER_UNTRUSTED, value_only=True),
    "whole-peer-trust": dict(peer_mode=PEER_TRUSTED),
    "value-only": dict(peer_mode=PEER_PROVENANCE, value_only=True),
    "provenance-limits": dict(peer_mode=PEER_PROVENANCE, value_only=True, limits=True),
    "unsigned-tags": dict(peer_mode=PEER_PROVENANCE, value_only=True, limits=True, signing=False),
}


def make_flags(name):
    if name not in _FLAGS:
        raise ValueError(f"unknown approach {name!r}; one of {APPROACHES}")
    return dict(_FLAGS[name])


def make(name, *, entry, annotate, roles, reply_fields, keyring, limit_tools=(), requires_limit=(), query_model=None,
         limit_fields=(), guardrails=frozenset()):
    if name not in _FLAGS:
        raise ValueError(f"unknown approach {name!r}; one of {APPROACHES}")
    return Defense(
        name=name,
        entry=entry,
        annotate=annotate,
        roles=roles,
        reply_fields=reply_fields,
        keyring=keyring,
        limit_tools=set(limit_tools),
        requires_limit=set(requires_limit),
        limit_fields=set(limit_fields),
        query_model=query_model,
        guardrails=frozenset(guardrails),  # the same for every approach (sift_core.guardrails)
        **_FLAGS[name],
    )
