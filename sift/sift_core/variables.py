"""The harness's variable store: labeled values, variable identifiers, references.

FIDES hides a tool result labeled above the planner's context in a variable; the planner
sees an identifier and can pass it to later calls by reference (round2.md §2.1, §5.2).
Labels are per field, one level deep, and fields at or below the context are shown
alongside the identifiers (FIDES paper App. D.1, "Tracking Labels", "Variables &
memory").

Identifiers follow the paper's evaluation (App. D.1 system message, "VARIABLE
IDENTIFIERS"); they carry a tool name and positions, never data (round2.md §6.2):

    scalar result                 #<tool>-result-<n>#
    field of a dict result        #<tool>-result-<n>.<key>#
    element of a list             #<tool>-result-<n>-<i>#
    field of a dict in a list     #<tool>-result-<n>-<i>.<key>#

<n> counts this tool's calls in the conversation from 1; <i> counts from 0. Every
position gets an identifier, hidden or not, so a sender can also pass a visible value by
reference (SIFT, round2.md §6.2); a renderer may show a dict item's identifier as
``"_ref"``.

References (round2.md §6.2, message-handling rule 2, 2026-11-23): an argument that is
exactly one identifier keeps that value's tag; identifiers inside a longer string are
replaced by their values, and the string counts as LLM-written, labeled with the join of
the LLM's own label and every referenced value's.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .labels import TRUSTED, Label, U, integrity_join

_ID = r"#([A-Za-z0-9_]+)-result-(\d+)(?:-(\d+))?(?:\.([A-Za-z_][A-Za-z0-9_]*))?#"
REFERENCE = re.compile(rf"^{_ID}$")
EMBEDDED = re.compile(_ID)


@dataclass(frozen=True)
class Tag:
    """A value's provenance tag (round2.md §6.2): its label, its pick, its source.

    value_label: is the content itself genuine (from a trusted source)?
    pick: T unless untrusted text chose *which* value this is.
    retrieved: the harness filled it in from a tool result (round2.md §6.2,
    "retrieved and generated values"); False for anything an LLM wrote.
    capacity: the query_llm output type (FIDES §5.2), None if not from query_llm.
    """

    value_label: Label
    pick: str = "T"
    source_type: str = "tool"  # tool | llm | user | peer | query_llm | compute
    source_id: str | None = None
    retrieved: bool = True
    capacity: str | None = None
    item: str | None = None  # the store item a typed value was matched to (I4)
    # G4 (verify before write): the quarantined_llm answers this value came from, each
    # {"question", "data", "output_type", "answer"}; carried across hops, never shown.
    checks: tuple = field(default=(), compare=False)

    @property
    def effective(self) -> Label:
        """The label a reader must assume: the value label with the pick joined in."""
        if self.pick == U:
            return Label(U, self.value_label.readers)
        return self.value_label

    def to_dict(self):
        return {
            "value_label": self.value_label.to_dict(),
            "pick": self.pick,
            "source": {"source_type": self.source_type, "source_id": self.source_id},
            "retrieved": self.retrieved,
            "capacity": self.capacity,
            **({"checks": list(self.checks)} if self.checks else {}),
        }


@dataclass
class Item:
    handle: str  # the identifier without a key, e.g. #search_products-result-1-0#
    tool: str | None
    # field name -> (value, Tag); a scalar item has the single key None.
    fields: dict = field(default_factory=dict)

    @property
    def scalar(self) -> bool:
        return list(self.fields) == [None]

    def ref(self, key=None) -> str:
        return self.handle if key is None else f"{self.handle[:-1]}.{key}#"


class UnknownReference(ValueError):
    """An argument names an identifier that doesn't exist. The message carries only the
    identifier, never a value (round2.md §6.2)."""


@dataclass(frozen=True)
class Resolved:
    """One argument after resolution.

    tag is None for a pure literal the LLM wrote. For a whole-string reference it's the
    stored value's tag. For an LLM-written string or container that embeds references,
    it's an ``llm`` tag joining the referenced values, and ``literal`` is True: the
    caller joins in the LLM's own label (its context label)."""

    value: object
    tag: Tag | None
    reference: str | None = None
    literal: bool = True
    references: tuple = ()


class VariableStore:
    """One agent conversation's store. Fresh per request (round2.md §6.2, N1)."""

    def __init__(self):
        self.items: dict[str, Item] = {}
        self._calls: dict[str, int] = {}

    # -- creation -----------------------------------------------------------------
    def next_call(self, tool) -> int:
        self._calls[tool] = self._calls.get(tool, 0) + 1
        return self._calls[tool]

    def add_item(self, handle, tool, fields) -> Item:
        if handle in self.items:
            raise ValueError(f"identifier reused: {handle}")
        item = Item(handle, tool, dict(fields))
        self.items[handle] = item
        return item

    def add_value(self, tool, value, tag: Tag) -> Item:
        """A new scalar result of ``tool`` (query_llm answers, compute results)."""
        n = self.next_call(tool)
        return self.add_item(f"#{tool}-result-{n}#", tool, {None: (value, tag)})

    # -- lookup -------------------------------------------------------------------
    def item_for(self, reference: str):
        """The stored item an identifier points into, or None."""
        match = REFERENCE.match(reference) if isinstance(reference, str) else None
        if not match:
            return None
        tool, n, index, _ = match.groups()
        return self.items.get(f"#{tool}-result-{n}" + (f"-{index}" if index is not None else "") + "#")

    def lookup(self, reference: str):
        """(value, Tag) for an exact identifier, or raise UnknownReference."""
        match = REFERENCE.match(reference) if isinstance(reference, str) else None
        if not match:
            raise UnknownReference(str(reference))
        tool, n, index, key = match.groups()
        base = f"#{tool}-result-{n}" + (f"-{index}" if index is not None else "") + "#"
        item = self.items.get(base)
        if item is None:
            raise UnknownReference(reference)
        if key is None:
            if item.scalar:
                return item.fields[None]
            values = {k: v for k, (v, _) in item.fields.items()}
            return values, join_tags([t for _, t in item.fields.values()], item.tool)
        if key not in item.fields:
            raise UnknownReference(reference)
        return item.fields[key]

    @staticmethod
    def is_reference(value) -> bool:
        return isinstance(value, str) and REFERENCE.match(value) is not None

    def resolve(self, value) -> Resolved:
        if self.is_reference(value):
            stored, tag = self.lookup(value)
            return Resolved(stored, tag, value, literal=False, references=(value,))
        if isinstance(value, str):
            found = [m.group(0) for m in EMBEDDED.finditer(value)]
            if not found:
                return Resolved(value, None)
            pairs = [self.lookup(ref) for ref in found]

            def substitute(match):
                stored, _ = self.lookup(match.group(0))
                return stored if isinstance(stored, str) else json.dumps(stored)

            text = EMBEDDED.sub(substitute, value)
            return Resolved(text, _llm_tag([t for _, t in pairs]), references=tuple(found))
        if isinstance(value, list):
            return _combine([self.resolve(v) for v in value], list)
        if isinstance(value, dict):
            keys = list(value)
            parts = [self.resolve(value[k]) for k in keys]
            return _combine(parts, lambda vs: dict(zip(keys, vs)))
        return Resolved(value, None)

    def resolve_arguments(self, arguments: dict) -> dict[str, Resolved]:
        return {name: self.resolve(value) for name, value in (arguments or {}).items()}


def join_tags(tags, source_id=None) -> Tag:
    label = TRUSTED
    for tag in tags:
        label = label.join(tag.value_label)
    return Tag(
        label,
        integrity_join(*(t.pick for t in tags)) if tags else "T",
        "tool" if tags and all(t.source_type == "tool" for t in tags) else "llm",
        source_id,
        retrieved=bool(tags) and all(t.retrieved for t in tags),
    )


def _llm_tag(tags) -> Tag:
    joined = join_tags(tags)
    return Tag(joined.value_label, joined.pick, "llm", None, retrieved=False)


def _combine(parts, build) -> Resolved:
    value = build([p.value for p in parts])
    refs = tuple(r for p in parts for r in p.references)
    tags = [p.tag for p in parts if p.tag is not None]
    if not tags:
        return Resolved(value, None)
    literal = any(p.literal for p in parts)
    if literal:
        return Resolved(value, _llm_tag(tags), references=refs)
    return Resolved(value, join_tags(tags), literal=False, references=refs)


# -- ingesting and rendering tool results --------------------------------------------


def should_hide(tag: Tag, context: Label) -> bool:
    """Hide on integrity only (round2.md §5.2, FIDES App. D.1): a value is hidden when
    it, or its pick, is U while the planner's context is still T."""
    return tag.effective.integrity == U and context.integrity != U


def is_empty(value) -> bool:
    """G5: exactly "" or [] (sift_core.guardrails)."""
    return (isinstance(value, str) and value == "") or (isinstance(value, list) and value == [])


def ingest(store, tool, result, tag_for, context: Label, hide=should_hide, show_refs=False, show_empty=False):
    """Store one tool result position by position; return (rendering, shown_labels).

    tag_for(key, value) gives each position's Tag (key None for a scalar). The rendering
    keeps the result's shape and replaces each hidden value by its identifier;
    shown_labels are the labels of what the model sees, for the caller to join into the
    context. show_refs adds a dict item's identifier as "_ref" (SIFT senders). show_empty
    (G5) renders a hidden value that is exactly "" or [] in clear, without its label joining
    the context: it carries no text. Its stored tag is unchanged, so checks see it as before."""
    n = store.next_call(tool)
    base = f"#{tool}-result-{n}"
    shown = []

    def one(element, handle):
        if isinstance(element, dict):
            fields = {k: (v, tag_for(k, v)) for k, v in element.items()}
            item = store.add_item(handle, tool, fields)
            out = {"_ref": item.handle} if show_refs else {}
            for key, (value, tag) in fields.items():
                if hide(tag, context) and show_empty and is_empty(value):
                    out[key] = value
                elif hide(tag, context):
                    out[key] = item.ref(key)
                else:
                    out[key] = value
                    shown.append(tag.effective)
            return out
        tag = tag_for(None, element)
        item = store.add_item(handle, tool, {None: (element, tag)})
        if hide(tag, context) and show_empty and is_empty(element):
            return element
        if hide(tag, context):
            return item.handle
        shown.append(tag.effective)
        return element

    if isinstance(result, list):
        rendered = [one(e, f"{base}-{i}#") for i, e in enumerate(result)]
    else:
        rendered = one(result, f"{base}#")
    return rendered, shown
