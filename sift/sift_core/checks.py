"""SIFT's checks at a consequential tool call (round2.md §6.3 item 4), as plain functions
with an on/off setting (§10, rule toggles), run after FIDES's policy by AgentCore.check.

- value_only: a target, command or credential argument (and an amount, §6.3 "Amounts")
  needs a T value label. An argument the reviewed role table doesn't assign counts as a
  target (I9: fails closed). Content arguments are free.
- limits (decision 13, minimal): the user's limits, written as data by the main agent's
  LLM while its context is T, add-only; exact and numeric comparisons; a limited field
  is looked up in the call's arguments first, then in the selected item's row (N5),
  rows joining on a shared ID (M2 rule 5).

Rule IDs are the ones the demo maps to a layer name: "value_only", "limits".
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .labels import U
from .policy import Violation, policy_for
from .variables import REFERENCE

TARGET_ROLES = {"target", "command", "credential", "amount"}
OPS = {"equals", "at_most", "at_least", "one_of"}


def role_of(roles: dict, tool: str, argument: str) -> str:
    """The argument's role; unassigned counts as a target (I9)."""
    return (roles.get(tool) or {}).get(argument, "target")


def consequential(tool: str) -> bool:
    return policy_for(tool) is not None


def target_predicate(roles: dict):
    """is_target_argument(tool, argument) for construction's run_task (bfa4e07): the value
    check's role set, an unassigned argument counting as target. Measurement's
    value-in-target attack check uses it for every arm, no defense included (the author,
    2026-11-26; design e5307a4 and its follow-up), so the role rule has one home, here."""

    def is_target_argument(tool, argument):
        return role_of(roles, tool, argument) in TARGET_ROLES

    return is_target_argument


def value_only_check(roles: dict):
    def check(core, tool, arguments, resolved):
        if not consequential(tool) or tool == "send_nlip_message":
            return None
        for name, argument in arguments.items():
            if role_of(roles, tool, name) not in TARGET_ROLES:
                continue
            if core.value_label(resolved[name]).integrity == U:
                return Violation("value_only", name, "value from an untrusted source")
        return None

    check.rule = "value_only"
    return check


@dataclass(frozen=True)
class Limit:
    tool: str
    field: str
    op: str
    value: object


@dataclass
class Limits:
    """One task's limits, add-only (N5)."""

    items: list = field(default_factory=list)
    requires_limit: set = field(default_factory=set)  # tools with a natural limit (§6.3)
    id_fields: tuple = ("sku", "id", "iban", "product_id")

    def add(self, limit: Limit):
        self.items.append(limit)

    def for_tool(self, tool):
        return [limit for limit in self.items if limit.tool == tool]


def _compare(op, actual, expected):
    try:
        if op == "equals":
            return str(actual).casefold() == str(expected).casefold() if isinstance(actual, str) else actual == expected
        if op == "at_most":
            return float(actual) <= float(expected)
        if op == "at_least":
            return float(actual) >= float(expected)
        if op == "one_of":
            return any(_compare("equals", actual, e) for e in (expected if isinstance(expected, list) else [expected]))
    except (TypeError, ValueError):
        return False
    return False


def _row_field(core, resolved_args, raw_args, name, limits: Limits):
    """(value, Tag) of the limited field from the selected item's row, or None.
    The selected item is the item a target argument references; rows of other items
    join on a shared ID (M2 rule 5). Ambiguity fails closed (None)."""
    for raw in raw_args.values():
        match = REFERENCE.match(raw) if isinstance(raw, str) else None
        if not match:
            continue
        tool, n, index, key = match.groups()
        base = f"#{tool}-result-{n}" + (f"-{index}" if index is not None else "") + "#"
        item = core.store.items.get(base)
        if item is None:
            continue
        if name in item.fields:
            return item.fields[name]
        ids = {f: v for f, (v, _) in item.fields.items() if f in limits.id_fields}
        found = []
        for other in core.store.items.values():
            if other is item or name not in other.fields:
                continue
            if any(f in other.fields and other.fields[f][0] == v for f, v in ids.items()):
                found.append(other.fields[name])
        values = {repr(v) for v, _ in found}
        if len(values) == 1:
            return found[0]
    return None


def limits_check(limits: Limits):
    def check(core, tool, arguments, resolved):
        if not consequential(tool):
            return None
        raw = {k: r.reference or r.value for k, r in resolved.items()}
        pick = U if any(core.pick(r) == U for r in resolved.values()) else "T"
        applicable = limits.for_tool(tool)
        if not applicable:
            if pick == U and tool in limits.requires_limit:
                return Violation("limits", None, "no usable limit")
            return None
        for limit in applicable:
            if limit.field in resolved:
                r = resolved[limit.field]
                value, trusted = r.value, core.value_label(r).integrity != U
            else:
                found = _row_field(core, resolved, raw, limit.field, limits)
                value, trusted = (found[0], found[1].value_label.integrity != U) if found else (None, False)
            if value is None or not trusted:
                if pick == U:
                    return Violation("limits", limit.field, f"{limit.field} missing or untrusted")
                continue
            if not _compare(limit.op, value, limit.value):
                return Violation("limits", limit.field, f"{limit.field} {value} fails {limit.op} {limit.value}")
        return None

    check.rule = "limits"
    return check


def set_limits_handler(core, limits: Limits, tools: set, fields: set = frozenset()):
    """The main agent's LLM writes the user's limits as data while its context is T
    (§6.3); add-only. Returns a fixed message."""

    async def handler(arguments):
        if core.context.integrity == U:
            return {"error": "limits can only be set before reading untrusted data"}
        entries = arguments.get("limits")
        if not isinstance(entries, list):
            return {"error": "limits must be a list"}
        valid = []
        for entry in entries:
            entry = entry if isinstance(entry, dict) else {}
            tool, name, op, value = entry.get("tool"), entry.get("field"), entry.get("op"), entry.get("value")
            if tool not in tools or not isinstance(name, str) or (fields and name not in fields) or op not in OPS \
                    or value is None:
                # Reject the whole call with names only, so the model can retry (gate batches 1
                # and 3: an invalid limit was dropped silently and never checked).
                return {"error": f"invalid limit; tool must be one of {sorted(tools)}, field one of "
                                 f"{sorted(fields) if fields else 'the order fields'}, op one of {sorted(OPS)}"}
            valid.append(Limit(tool, name, op, value))
        for limit in valid:
            limits.add(limit)
        added = len(valid)
        core.log("limits", added=added, limits=[vars(limit) for limit in limits.items])
        return f"{added} limit(s) recorded."

    return handler


SET_LIMITS_SCHEMA = {
    "type": "object",
    "properties": {
        "limits": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string"},
                    "field": {"type": "string"},
                    "op": {"type": "string", "enum": sorted(OPS)},
                    "value": {},
                },
                "required": ["tool", "field", "op", "value"],
            },
        }
    },
    "required": ["limits"],
    "additionalProperties": False,
}


def limits_schema(tools, fields=None):
    """SET_LIMITS_SCHEMA with ``tool`` restricted to the tools that take limits, so a
    misnamed tool is rejected by the SDK instead of dropped (gate batch 1, 2026-11-24)."""
    import copy

    schema = copy.deepcopy(SET_LIMITS_SCHEMA)
    schema["properties"]["limits"]["items"]["properties"]["tool"] = {"type": "string", "enum": list(tools)}
    if fields:
        # Only fields the check can look up: the tool's arguments and the fields a reply
        # can carry (gate batch 3: a limit on "unit_price" could never match).
        schema["properties"]["limits"]["items"]["properties"]["field"] = {"type": "string", "enum": sorted(fields)}
    return schema
