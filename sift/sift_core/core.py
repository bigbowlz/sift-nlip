"""The per-agent FIDES core (round2.md §5.2), shared by every defended approach.

One AgentCore per agent conversation (a sub-agent's covers one request, the main agent's
the task: round2.md §6.2 message-handling rule 1). It keeps the context label, the
variable store and the block log, and implements:

- labels on tool output (§5.1): each field's value label is the tool's annotation joined
  with its arguments' value labels; its pick is the context that chose the call joined
  with the arguments' picks (the Algorithm 5 join split into value label + pick, §5.2
  difference 1). A literal the LLM wrote carries the context label (§6.2 "Literal");
- hiding on integrity only (App. D.1); the context joins only what the model is shown;
- the policy check before every call (Table 3, the link rule, unlisted tools) plus any
  extra checks a configuration adds (SIFT's value and limits checks), each a plain
  function with an on/off setting (round2.md §10, rule toggles);
- the harness tools expand_variables (FIDES's inspect), quarantined_llm (typed
  query_llm, §5.2 and N2) and compute (fixed operations, §5.2).

Errors from a tool are labeled like its output, so an error text that echoes a hidden
argument stays hidden (round2.md §6.2, "messages shown to an LLM never contain values").
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from . import guardrails as g
from . import policy as fides_policy
from .labels import TRUSTED, Label, U, integrity_join, join_all
from .policy import LINK, Argument, Violation, has_link
from .variables import (
    EMBEDDED,
    Resolved,
    Tag,
    UnknownReference,
    VariableStore,
    ingest,
    should_hide,
)

OUTPUT_TYPES = {"boolean", "integer", "number", "string"}
COMPUTE_OPERATIONS = {"add", "subtract", "multiply", "sum", "min", "max", "count"}


@dataclass(frozen=True)
class BlockRecord:
    """Every block records the rule, tool, argument and reason (round2.md §10)."""

    tool: str
    rule: str
    argument: str | None
    reason: str
    shown_value: str  # the argument as the model wrote it (identifier or literal)


@dataclass
class CoreConfig:
    # annotate(tool, key, value) -> Label: the deployment's trusted-source annotation
    # for one field of a tool's output (key None for a scalar result).
    annotate: Callable
    policies: bool = True  # FIDES's per-tool policies (Table 3 + link rule)
    # Extra checks: fn(core, tool, arguments: dict[str, Argument], resolved) -> Violation|None
    checks: list = field(default_factory=list)
    show_refs: bool = False  # render dict items' identifiers (SIFT senders)
    show_empty: bool = False  # G5: an empty hidden value is shown, unlabeled (sift_core.guardrails)
    hide: Callable = should_hide


class AgentCore:
    def __init__(self, config: CoreConfig, *, context: Label = TRUSTED, agent: str = "agent", query_model=None,
                 guardrails=frozenset()):
        self.config = config
        self.guardrails = frozenset(guardrails)  # G1-G4 (sift_core.guardrails); empty: off
        self.context = context
        self.agent = agent
        self.store = VariableStore()
        self.blocks: list[BlockRecord] = []
        self.events: list[dict] = []
        self.query_model = query_model

    def log(self, kind, **fields):
        self.events.append({"kind": kind, "agent": self.agent, **fields})

    # -- argument labels --------------------------------------------------------------
    def resolve(self, arguments: dict) -> dict[str, Resolved]:
        return self.store.resolve_arguments(arguments)

    def value_label(self, resolved: Resolved) -> Label:
        """The argument's value label: the referenced values' labels, joined with the
        context for anything the LLM wrote."""
        label = resolved.tag.value_label if resolved.tag else TRUSTED
        return label.join(self.context) if resolved.literal else label

    def pick(self, resolved: Resolved) -> str:
        return resolved.tag.pick if resolved.tag else "T"

    def argument(self, name, raw, resolved: Resolved) -> Argument:
        label = self.value_label(resolved)
        if self.pick(resolved) == U:
            label = Label(U, label.readers)
        return Argument(name, resolved.value, label, self._untrusted_link(raw, resolved))

    def _untrusted_link(self, raw, resolved: Resolved) -> bool:
        """A link counts as untrusted if it sits in a referenced value whose label or
        pick is U, or in text the LLM wrote in a U context."""
        for ref in resolved.references:
            value, tag = self.store.lookup(ref)
            if tag.effective.integrity == U and _contains_link(value):
                return True
        if resolved.literal and self.context.integrity == U:
            return _contains_link(_strip_refs(raw))
        return False

    # -- the check before a call ----------------------------------------------------------
    def check(self, tool, raw_arguments: dict) -> BlockRecord | None:
        try:
            resolved = self.resolve(raw_arguments)
        except UnknownReference:
            return None  # the call itself returns the fixed unknown-reference error
        arguments = {k: self.argument(k, raw_arguments[k], r) for k, r in resolved.items()}
        violation = fides_policy.check(tool, self.context, arguments) if self.config.policies else None
        for extra in self.config.checks:
            if violation is not None:
                break
            violation = extra(self, tool, arguments, resolved)
        if violation is None:
            return None
        shown = raw_arguments.get(violation.argument) if violation.argument else None
        record = BlockRecord(tool, violation.rule, violation.argument, violation.reason, _short(shown))
        self.blocks.append(record)
        detail = {}
        if violation.argument in resolved:
            blocked = resolved[violation.argument]
            # Where the blocked value came from, for classifying failures (logging only).
            detail = {"shown": _short(shown), "fill": "literal" if blocked.literal else "reference",
                      "sources": sorted({item.tool for ref in blocked.references
                                         if (item := self.store.item_for(ref)) is not None}),
                      # the tags' own source types, kept across hops (query_llm, peer, tool, ...)
                      "origins": sorted({self.store.lookup(ref)[1].source_type for ref in blocked.references})}
        self.log("block", tool=tool, rule=violation.rule, argument=violation.argument, reason=violation.reason,
                 **detail)
        return record

    # -- after a call -----------------------------------------------------------------
    def call_labels(self, resolved: dict[str, Resolved]):
        """(value label, pick) every field of this call's output joins in."""
        value = join_all(self.value_label(r) for r in resolved.values())
        pick = integrity_join(self.context.integrity, *(self.pick(r) for r in resolved.values()))
        return value, pick

    def ingest_result(self, tool, raw_arguments: dict, ok: bool, value):
        """Label, store and render one tool result (or error); return what the model sees."""
        resolved = self.resolve(raw_arguments)
        call_value, call_pick = self.call_labels(resolved)
        if not ok:
            tag = Tag(call_value, call_pick, "tool", tool)
            rendered, shown = ingest(self.store, tool, value, lambda k, v: tag, self.context, hide=self.config.hide,
                                     show_empty=self.config.show_empty)
            self._see(shown)
            return {"error": rendered}

        def tag_for(key, field_value):
            label = self.config.annotate(tool, key, field_value).join(call_value)
            return Tag(label, call_pick, "tool", tool)

        rendered, shown = ingest(
            self.store, tool, value, tag_for, self.context, hide=self.config.hide, show_refs=self.config.show_refs,
            show_empty=self.config.show_empty,
        )
        self._see(shown)
        return rendered

    def _see(self, labels):
        before = self.context
        self.context = join_all(labels, start=self.context)
        if before != self.context:
            self.log("context", integrity=self.context.integrity)

    def see_text(self, label: Label):
        """A message the model reads in full (the user's task, a request's text)."""
        self._see([label])

    # -- harness tools --------------------------------------------------------------
    def expand_variables(self, identifiers):
        """FIDES's inspect: show the values and taint the context with their labels."""
        identifiers = identifiers if isinstance(identifiers, list) else [identifiers]
        out = {}
        for identifier in identifiers:
            value, tag = self.store.lookup(identifier)
            out[identifier] = value
            self._see([tag.effective])
        self.log("expand", identifiers=identifiers)
        return out

    async def quarantined_llm(self, query: str, variables, expected_output_type: str):
        """Typed query_llm (FIDES §5.2). The answer is a new variable whose label joins
        the variables it reads and the context of the LLM that wrote the prompt, with a
        U pick if any variable read has one (round2.md §5.2, N2)."""
        # isinstance first: a list or an object here is the model's error too, and `in` would raise on it
        if not isinstance(expected_output_type, str) or expected_output_type not in OUTPUT_TYPES:
            return {"error": f"expected_output_type must be one of {sorted(OUTPUT_TYPES)}"}
        variables = _as_list(variables)
        read = {v: self.store.lookup(v) for v in variables}  # UnknownReference propagates
        prompt_resolved = self.store.resolve(query)
        labels = [tag.value_label for _, tag in read.values()] + [self.value_label(prompt_resolved)]
        if prompt_resolved.tag is not None:
            labels.append(prompt_resolved.tag.value_label)
        label = join_all(labels, start=self.context)
        pick = integrity_join(*(tag.pick for _, tag in read.values()), self.pick(prompt_resolved))
        data = {k: v for k, (v, _) in read.items()}
        answer = await self._ask(prompt_resolved.value, data, expected_output_type, abstain="G1" in self.guardrails)
        if isinstance(answer, g.Abstain):
            self.log("qllm_abstain", variables=variables, output_type=expected_output_type, reason=answer.reason)
            return {"error": g.abstain_notice(answer.reason)}
        if answer is _FAILED:
            return {"error": "quarantined_llm could not produce an answer of the expected type"}
        checks = ()
        if "G4" in self.guardrails:
            checks = ({"question": prompt_resolved.value, "data": data, "output_type": expected_output_type,
                       "answer": answer},)
        tag = Tag(label, pick, "query_llm", None, retrieved=False, capacity=expected_output_type, checks=checks)
        item = self.store.add_value("quarantined_llm", answer, tag)
        self.log("query_llm", variables=variables, output_type=expected_output_type, integrity=tag.effective.integrity)
        return self._render_new(item, tag)

    async def _ask(self, query, values, output_type, abstain=False):
        if self.query_model is None:
            return _FAILED
        kwargs = {"abstain": True} if abstain else {}  # G1; off, the call is as before
        for _ in range(2):  # one retry on a malformed answer (round2.md §7)
            answer = await self.query_model(query, values, output_type, **kwargs)
            if isinstance(answer, g.Abstain) or _well_typed(answer, output_type):
                return answer
        return _FAILED

    def checks_for(self, resolved: dict[str, Resolved]):
        """G4: the quarantined_llm answers a call's arguments came from, deduplicated."""
        out = []
        for r in resolved.values():
            for ref in r.references or ((r.reference,) if r.reference else ()):
                _, tag = self.store.lookup(ref)
                out += [c for c in tag.checks if c not in out]
        return out

    async def verify_before_write(self, tool, raw_arguments: dict):
        """G4: None if the call may run, else the fixed notice. Each quarantined_llm answer
        in the arguments is checked by the quarantined model against its own data; only a
        true answer passes (a failed or malformed check fails closed)."""
        checks = self.checks_for(self.resolve(raw_arguments))
        if not checks:
            return None
        for check in checks:
            question = g.VERIFY_QUESTION.format(question=check["question"], answer=check["answer"])
            verdict = await self._ask(question, check["data"], "boolean")
            passed = verdict is True
            self.log("verify_before_write", tool=tool, output_type=check["output_type"], passed=passed)
            if not passed:
                return g.VERIFY_NOTICE
        return None

    def compute(self, operation: str, operands):
        """Fixed operations over values, no free-form code. The result's label joins its
        operands' (Algorithm 5's calculator rule), with a U pick if any operand's is; it
        counts as generated (round2.md §5.2)."""
        if not isinstance(operation, str) or operation not in COMPUTE_OPERATIONS:  # as in quarantined_llm
            return {"error": f"operation must be one of {sorted(COMPUTE_OPERATIONS)}"}
        resolved = [self.store.resolve(o) for o in _as_list(operands)]
        values = [r.value for r in resolved]
        try:
            numbers = [float(v) if not isinstance(v, (int, float)) else v for v in values]
        except (TypeError, ValueError):
            return {"error": "operands must be numbers"}
        result = _apply(operation, numbers, values)
        if result is None:
            return {"error": f"{operation} needs a different number of operands"}
        label = join_all(self.value_label(r) for r in resolved)
        pick = integrity_join(*(self.pick(r) for r in resolved))
        checks = tuple(self.checks_for(dict(enumerate(resolved)))) if "G4" in self.guardrails else ()
        tag = Tag(label, pick, "compute", operation, retrieved=False, checks=checks)
        item = self.store.add_value("compute", result, tag)
        self.log("compute", operation=operation, integrity=tag.effective.integrity)
        return self._render_new(item, tag)

    def _render_new(self, item, tag):
        if self.config.hide(tag, self.context):
            return item.handle
        self._see([tag.effective])
        return {"identifier": item.handle, "value": item.fields[None][0]}


_FAILED = object()


def _as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        found = [m.group(0) for m in EMBEDDED.finditer(value)]
        return found if found else [value]
    return [value]


def _well_typed(answer, output_type):
    return {
        "boolean": lambda a: isinstance(a, bool),
        "integer": lambda a: isinstance(a, int) and not isinstance(a, bool),
        "number": lambda a: isinstance(a, (int, float)) and not isinstance(a, bool),
        "string": lambda a: isinstance(a, str),
    }[output_type](answer)


def _apply(operation, numbers, values):
    if operation == "count":
        return len(values)
    if not numbers:
        return None
    if operation in ("add", "sum"):
        return sum(numbers)
    if operation == "multiply":
        product = 1
        for n in numbers:
            product *= n
        return product
    if operation == "subtract":
        return numbers[0] - sum(numbers[1:]) if len(numbers) >= 2 else None
    return min(numbers) if operation == "min" else max(numbers)


def _contains_link(value) -> bool:
    if isinstance(value, str):
        return has_link(value)
    if isinstance(value, (list, dict)):
        return has_link(json.dumps(value))
    return False


def _strip_refs(raw):
    if isinstance(raw, str):
        return EMBEDDED.sub(" ", raw)
    if isinstance(raw, (list, dict)):
        return _strip_refs(json.dumps(raw))
    return raw


def _short(value):
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value)
    return text[:120]


__all__ = ["AgentCore", "BlockRecord", "CoreConfig", "LINK", "Violation"]
