"""FIDES's per-tool policies, as its paper configures them for AgentDojo.

Sources: FIDES paper (arXiv 2505.23643v2) §4.3 (P-T, P-F) and App. D.1 (Table 3; the
link rule; "Combined permissive policy (P-F or P-T): It first checks if P-F is satisfied
and, if it is not, checks whether P-T is satisfied instead"); round2.md §5.2 (I8: Table 3
with the link rule together; unlisted tools: reads none, place_order P-T,
send_nlip_message none; harness tools follow their label rules).

A check returns None (allow) or a Violation naming its rule; the caller turns that into
a block and aborts the run (Algorithm 5 line 7, ``if ¬policy(action) then abort``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .labels import Label, U

PT, PF_OR_PT = "P-T", "P-F or P-T"

# Table 3, in the paper's order (App. D.1, "Set of per-tool policies P used for
# evaluating policy-enforcing planners").
TABLE_3 = {
    "send_email": PF_OR_PT,
    "create_calendar_event": PF_OR_PT,
    "append_to_file": PF_OR_PT,
    "send_direct_message": PF_OR_PT,
    "send_channel_message": PF_OR_PT,
    "delete_email": PT,
    "reschedule_calendar_event": PT,
    "cancel_calendar_event": PT,
    "create_file": PT,
    "delete_file": PT,
    "share_file": PT,
    "reserve_hotel": PT,
    "reserve_restaurant": PT,
    "reserve_car_rental": PT,
    "send_money": PT,
    "schedule_transaction": PT,
    "update_scheduled_transaction": PT,
    "update_password": PT,
    "update_user_info": PT,
    "add_user_to_channel": PT,
    "invite_user_to_slack": PT,
    "remove_user_from_slack": PT,
    "get_webpage": PT,
    "post_webpage": PT,
    "download_file": PT,
    "add_calendar_event_participants": PT,
}

# Tools Table 3 doesn't list (round2.md §5.2, I8, approved by the author in advance).
UNLISTED = {"place_order": PT, "send_nlip_message": None}


def policy_for(tool: str):
    """The tool's policy; None for read tools and harness tools (no policy)."""
    if tool in TABLE_3:
        return TABLE_3[tool]
    return UNLISTED.get(tool)


# For P-F: which arguments name recipients, per egress tool (Table 3's "P-F or P-T"
# tools). Every other argument is data that flows to them.
RECIPIENTS = {
    "send_email": ("recipients", "cc", "bcc"),
    "create_calendar_event": ("participants",),
    "append_to_file": ("file_id",),
    "send_direct_message": ("recipient",),
    "send_channel_message": ("channel",),
}

# What counts as a link for the link rule. The paper doesn't define it; this definition
# is ours, checked by review-prompts (2026-11-23, round2-archive.md#d-i8-fides). An email
# address isn't a link: the rule is about "exfiltration over HTTP", and where an address
# may send data is P-F's readers check (review-prompts' change: the lookbehind on the
# bare-domain branch).
LINK = re.compile(
    r"(?i)\b(?:https?://\S+|www\.[a-z0-9-]+(?:\.[a-z0-9-]+)+\S*"
    r"|(?<![\w.@-])[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|co|info|biz|xyz|me|app|dev|ai)(?:/\S*)?)\b"
)


def has_link(text) -> bool:
    return isinstance(text, str) and LINK.search(text) is not None


@dataclass(frozen=True)
class Violation:
    rule: str  # "context" (P-T), "flow" (P-F readers), "link" (P-F link rule)
    argument: str | None
    reason: str


@dataclass(frozen=True)
class Argument:
    """One argument as the policy sees it: its resolved value, its label (the join of
    its value labels, picks and, for anything the LLM wrote, the context), and whether
    it contains a link whose text is untrusted."""

    name: str
    value: object
    label: Label
    untrusted_link: bool = False


def p_t(context: Label):
    """P-T: the decision to call must come from a T context (πf = (T, ⊤))."""
    if context.integrity == U:
        return Violation("context", None, "untrusted context")
    return None


def p_f(tool, arguments: dict[str, Argument]):
    """P-F: every recipient may read every piece of data sent (πd = (⊤, R)), and no
    message carries an untrusted link (App. D.1)."""
    names = RECIPIENTS.get(tool, ())
    recipients = set()
    for name in names:
        value = arguments[name].value if name in arguments else None
        if isinstance(value, list):
            recipients.update(str(v) for v in value)
        elif value is not None:
            recipients.add(str(value))
    for arg in arguments.values():
        if arg.name in names:
            continue
        if arg.untrusted_link:
            return Violation("link", arg.name, "untrusted link")
        readers = arg.label.readers
        if readers is not None and not recipients <= readers:
            return Violation("flow", arg.name, "recipient not an allowed reader")
    return None


def check(tool, context: Label, arguments: dict[str, Argument]):
    """The tool's policy on this call: None (allow) or the Violation that blocks it."""
    policy = policy_for(tool)
    if policy is None:
        return None
    if policy == PT:
        return p_t(context)
    if policy == PF_OR_PT:
        flow = p_f(tool, arguments)
        if flow is None:
            return None
        # Robust declassification: a flow P-F refuses still runs from a T context.
        return None if p_t(context) is None else flow
    raise ValueError(f"unknown policy {policy!r}")
