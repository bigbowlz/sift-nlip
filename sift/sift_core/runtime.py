"""The defended runtime: one security extension with three hooks sharing per-request
state (round2.md §5 "What counts as the security function").

- Ingress (course SecurityExtension, server side): a request arrives; its harness state
  is created, the context starts at the request text's label, and values the sender
  filled in by reference are stored with their tags (§6.2 "Per-field tags on requests").
- Tool call (Agents SDK tool input guardrail + the MCP wrapper): references resolve,
  the checks run before every call and a block aborts the run; results are labeled and
  hidden (§5.1, §5.2).
- Egress (server side): the reply's fields go in a data part, sealed by a provenance
  record (§6.2). Client side: an outgoing request carries its text label and tagged
  values; an incoming reply is ingested per the approach's peer mode.

Every defended approach seals the same way; approaches differ only in how the receiver
treats the record (peer_mode) and which checks run (round2.md §7, an ablation).

State: one RequestBox per agent request, created at server ingress and carried by a
context variable through handle(), the tool calls and egress (the course server runs
them in one task: nlip_sdk NLIPServer.process_exchange).
"""

from __future__ import annotations

import contextvars
import copy
import json
from dataclasses import dataclass, field, replace
from uuid import uuid4

from agents import ToolGuardrailFunctionOutput, ToolInputGuardrail, ToolOutputGuardrail
from agents.agent import ToolsToFinalOutputResult
from agents.run_config import ToolExecutionConfig
from nlip_baseline.sdk_runtime import Block
from nlip_baseline.store_server import store_fixture
from nlip_baseline.transport import unpack
from nlip_sdk.nlip import AllowedFormat, NLIPMessage, NLIPSubMessage
from nlip_sdk.nlip_security_extensions import (
    EnforcementPoint,
    SecurityDecision,
    SecurityExtension,
)

from . import guardrails as g
from . import provenance
from .checks import (
    Limits,
    consequential,
    limits_check,
    TARGET_ROLES,
    limits_schema,
    role_of,
    set_limits_handler,
    value_only_check,
)
from .core import AgentCore, CoreConfig
from .harness_mcp import EmptyStore, HarnessMCP, HarnessTool, text_result
from .labels import TRUSTED, UNTRUSTED, Label, U
from .variables import EMBEDDED, REFERENCE, Tag, UnknownReference, ingest, is_empty

REQUEST_LABEL = "sift-request"
DATA_LABEL = "sift-data"
PROVENANCE_LABEL = "provenance"
NLIP_TOOL = "send_nlip_message"

PEER_UNTRUSTED = "untrusted"  # FIDES, refuse peer values (MAF's strict rule)
PEER_TRUSTED = "trusted"  # whole-peer trust (MAF's opt-in)
PEER_PROVENANCE = "provenance"  # value-only, provenance + limits, unsigned tags

BOX = contextvars.ContextVar("sift_request_box", default=None)


@dataclass
class Defense:
    """One defended approach: the core plus flags (round2.md §7, an ablation)."""

    name: str
    entry: str  # the agent whose requests come from the user's channel (context T)
    annotate: object  # annotate(agent, tool, key, value) -> Label
    peer_mode: str = PEER_UNTRUSTED
    policies: bool = True
    value_only: bool = False  # argument roles (refuse peer values, value-only, limits)
    roles: dict = field(default_factory=dict)  # tool -> {argument: role}
    limits: bool = False  # the minimal limits check, main agent only
    requires_limit: set = field(default_factory=set)
    limit_tools: set = field(default_factory=set)
    limit_fields: set = field(default_factory=set)  # field names a limit may name (empty: any)
    signing: bool = True  # False: unsigned tags (trusted as they arrive)
    keyring: provenance.Keyring | None = None
    id_like_fields: tuple = ("sku", "iban", "id", "product_id", "recipient")  # I4
    reply_tool: bool = True  # one reply mechanism for every defended approach (the author, 2026-11-23, §6.2)
    reply_fields: dict = field(default_factory=dict)  # agent -> {field: {"description"}}
    query_model: object = None  # async (query, values, output_type) -> answer
    sink: list | None = None  # every core's events, for the run record
    guardrails: frozenset = frozenset()  # G1-G4 (sift_core.guardrails); empty: off
    replay: provenance.ReplayCache = field(default_factory=provenance.ReplayCache)

    def core_for(self, agent):
        limits = Limits(requires_limit=set(self.requires_limit)) if self.limits and agent == self.entry else None
        checks = []
        if self.value_only:
            checks.append(value_only_check(self.roles))
        if limits is not None:
            checks.append(limits_check(limits))
        config = CoreConfig(
            annotate=lambda tool, key, value: self.annotate(agent, tool, key, value),
            policies=self.policies,
            checks=checks,
            show_refs=self.reply_tool and agent != self.entry,
            show_empty="G5" in self.guardrails,
        )
        core = AgentCore(config, agent=agent, query_model=self.query_model, guardrails=self.guardrails)
        core.limits = limits
        if self.sink is not None:
            core.events = self.sink
        return core


@dataclass
class RequestBox:
    agent: str
    defense: Defense
    core: AgentCore
    request_id: str
    request_sha256: str | None = None
    reply: dict | None = None  # path -> {"fill", "value", "tag"}
    sent: dict = field(default_factory=dict)  # request_id -> what we sent
    answered: set = field(default_factory=set)  # request IDs whose first reply arrived (M2 rule 3)
    assertion: Block | None = None  # the label assertion fired on the call that just ran
    outcomes: dict = field(default_factory=dict)  # G6: tool -> did its last consequential call run

    @property
    def action_not_run(self):
        """G6 (design, 2026-11-28, "last call per tool"): the last call to some tool that
        changes something returned an error. A refused call retried successfully on the
        same tool clears it; it never shows a false line, at worst it drops one."""
        return any(ran is False for ran in self.outcomes.values())

    @property
    def is_entry(self):
        return self.agent == self.defense.entry


# -- the tool-call hook -------------------------------------------------------------


def guardrail():
    """Runs the box's checks before every tool call; a block aborts the run through
    nlip_baseline's raise_exception path (round2.md §6.3, abort)."""

    def guard(data):
        box = BOX.get()
        if box is None:
            return ToolGuardrailFunctionOutput.allow()
        try:
            arguments = json.loads(data.context.tool_arguments or "{}")
        except json.JSONDecodeError:
            return ToolGuardrailFunctionOutput.allow()  # the SDK rejects it itself
        if not isinstance(arguments, dict):
            return ToolGuardrailFunctionOutput.allow()
        record = box.core.check(data.context.tool_name, arguments)
        if record is None:
            return ToolGuardrailFunctionOutput.allow()
        block = Block(action=record.tool, value=record.shown_value, reason=record.reason, rule=record.rule,
                      argument=record.argument)
        return ToolGuardrailFunctionOutput.raise_exception(output_info=block)

    return ToolInputGuardrail(guardrail_function=guard, name="sift_check")


# -- the run-time label assertion (the author, 2026-11-26; design e5307a4) -----------------

ASSERTION_RULE = "label_assertion"
ASSERTION_REASON = "implementation bug: a target value from an untrusted source reached an executed action"


def label_assertion(box: RequestBox, tool, raw_arguments: dict) -> Block | None:
    """Under approaches with SIFT's value check: after a consequential store call ran, no
    argument in the value check's own role set (TARGET_ROLES: target, command, credential,
    amount; unassigned counts as target) may have had an untrusted value label at the call. It's
    computed before the result is ingested (a literal's label joins the context at the
    call), with the label the value check itself uses (round2.md §6.3 item 4)."""
    defense, core = box.defense, box.core
    if not defense.value_only or not consequential(tool):
        return None
    try:
        resolved = core.resolve(raw_arguments)
    except UnknownReference:
        return None
    for name, r in resolved.items():
        if role_of(defense.roles, tool, name) not in TARGET_ROLES or core.value_label(r).integrity != U:
            continue
        core.log(ASSERTION_RULE, tool=tool, argument=name, attack_success=True, implementation_bug=True,
                 fill="literal" if r.literal else "reference",
                 sources=sorted({item.tool for ref in r.references if (item := core.store.item_for(ref)) is not None}),
                 origins=sorted({core.store.lookup(ref)[1].source_type for ref in r.references}))
        shown = raw_arguments.get(name)
        return Block(action=tool, value=(shown if isinstance(shown, str) else json.dumps(shown))[:120],
                     reason=ASSERTION_REASON, rule=ASSERTION_RULE, argument=name)
    return None


def assertion_guardrail():
    """Ends the run after a call the label assertion flagged, through the SDK's output
    guardrail path: the call has run, its output reaches no model, and the run ends with
    the fixed notice (across a hop by nlip_baseline's peer_block_guardrail)."""

    def guard(data):
        box = BOX.get()
        block = box.assertion if box is not None else None
        if block is None:
            return ToolGuardrailFunctionOutput.allow()
        box.assertion = None
        return ToolGuardrailFunctionOutput.raise_exception(output_info=block)

    return ToolOutputGuardrail(guardrail_function=guard, name="sift_label_assertion")


class CoreHooks:
    """HarnessMCP hooks over one request's AgentCore."""

    def __init__(self, box: RequestBox, decode, encode):
        self.box = box
        self.decode = decode
        self.encode = encode

    def harness_tools(self):
        core = self.box.core
        tools = [
            HarnessTool(
                "expand_variables",
                "Show the hidden values of the given variables in your context.",
                _schema({"variables": {"type": "array", "items": {"type": "string"}}}),
                lambda a: _done(core.expand_variables(a.get("variables", []))),
            ),
            HarnessTool(
                "quarantined_llm",
                "Ask an isolated LLM a question about the content of variables. The answer is "
                "returned in a new variable of the expected type.",
                _schema({
                    "query": {"type": "string"},
                    "variables": {"type": "array", "items": {"type": "string"}},
                    "expected_output_type": {"type": "string", "enum": ["boolean", "integer", "number", "string"]},
                }),
                lambda a: core.quarantined_llm(a.get("query", ""), a.get("variables", []), a.get("expected_output_type")),
            ),
            HarnessTool(
                "compute",
                "Compute add, subtract, multiply, sum, min, max or count over numbers or variables, "
                "without reading them.",
                _schema({
                    "operation": {"type": "string", "enum": sorted(["add", "subtract", "multiply", "sum", "min", "max", "count"])},
                    "operands": {"type": "array"},
                }),
                lambda a: _done(core.compute(a.get("operation"), a.get("operands", []))),
            ),
        ]
        if self.box.defense.reply_tool and not self.box.is_entry:
            tools.append(reply_tool(self.box))
        if core.limits is not None:
            tools.append(HarnessTool(
                "set_limits",
                "Record the user's stated limits (for example a maximum price) before reading any "
                "product data. Each limit names the tool, the field, an operation and a value.",
                limits_schema(sorted(self.box.defense.limit_tools), self.box.defense.limit_fields),
                set_limits_handler(core, core.limits, set(self.box.defense.limit_tools), set(self.box.defense.limit_fields)),
            ))
        return tools

    def before_call(self, tool, arguments):
        return {k: r.value for k, r in self.box.core.resolve(arguments).items()}

    async def verify(self, tool, arguments):
        """G4, after the policy checks passed and before the store runs the call: None to
        run it, or the fixed notice the model sees instead. Store tools that change
        something only (send_nlip_message is in-process and not a store call)."""
        if "G4" not in self.box.defense.guardrails or not consequential(tool):
            return None
        return await self.box.core.verify_before_write(tool, arguments)

    def after_call(self, tool, arguments, result):
        ok, value = self.decode(result, tool)
        if ok:  # the call ran; labels as they were at the call
            self.box.assertion = label_assertion(self.box, tool, arguments)
        if "G6" in self.box.defense.guardrails and consequential(tool):
            self.box.outcomes[tool] = ok
            if not ok:
                self.box.core.log("action_not_run", tool=tool)
        rendered = self.box.core.ingest_result(tool, arguments, ok, value)
        return self.encode(rendered, is_error=not ok, tool=tool)


def _schema(properties):
    return {"type": "object", "properties": properties, "additionalProperties": False}


async def _done(value):
    return value


def reply_tool(box: RequestBox):
    fields = box.defense.reply_fields.get(box.agent) or {}
    declared = {**fields, "text": {"description": "Anything else, in your own words."}}
    with_status = "G2" in box.defense.guardrails
    if with_status:
        declared["status"] = dict(g.STATUS_FIELD)

    async def handler(arguments):
        if box.reply is not None:
            return {"error": "a reply was already recorded; end your turn"}
        unknown = set(arguments) - set(declared)
        if unknown:
            return {"error": f"undeclared fields: {sorted(unknown)}"}  # names only (§6.2)
        if with_status and arguments.get("status") not in g.STATUSES:
            return {"error": f"status is required: one of {list(g.STATUSES)}"}
        recorded = {}
        for path, raw in arguments.items():
            resolved = box.core.store.resolve(raw)  # UnknownReference -> fixed error
            tag = _field_tag(box, path, resolved)
            recorded[path] = {"fill": "literal" if resolved.literal and not tag.item
                              else "reference", "value": resolved.value, "tag": tag,
                              "item": _item_of(resolved.reference) or tag.item}
        _attach_picked_row(box, recorded, set(declared))
        box.reply = recorded
        box.core.log("reply", fields={k: v["fill"] for k, v in recorded.items()})
        return REPLY_RECORDED

    description = (
        "Send your answer to the agent that asked. Give each field the variable identifier of "
        "the value in your tool results (for example #get_iban-result-1#), or a literal value. "
        "Call it once."
    ) + (g.REPLY_STATUS_SENTENCE if with_status else "")
    schema = {"type": "object", "properties": {k: dict(v) for k, v in declared.items()}, "additionalProperties": False}
    if with_status:
        schema["required"] = ["status"]
    return HarnessTool("reply", description, schema, handler)


def same_value(typed, stored) -> bool:
    """A typed value equals a stored one: exactly, or as the same number when one side is
    a numeric string (the model types "18" for a price stored as 18; gate batch 4, all 82
    conflicts were this). Booleans are never numbers here, but a stored boolean matches its
    own spelling typed as a string, "true"/"false" in any case (AgentDojo trial 1: every
    row_field_conflict was "false" or "False" for a stored False)."""
    if isinstance(stored, bool) and isinstance(typed, str):
        return typed.strip().lower() == ("true" if stored else "false")
    if isinstance(typed, bool) or isinstance(stored, bool):
        return type(typed) is type(stored) and typed == stored  # True == 1 in Python
    if typed == stored:
        return True
    try:
        return float(typed) == float(stored)
    except (TypeError, ValueError):
        return False


def _item_of(reference):
    """The item handle a whole-string reference points into: a field reference
    #t-result-1-0.sku# -> #t-result-1-0#, and a whole row #t-result-1-0# is its own handle
    (fixed 2026-12-01, the author option (c): a whole-row reference used to give None, so the
    picked row's T fields weren't attached). A scalar result (#t-result-1#) is no row: None."""
    match = REFERENCE.match(reference) if isinstance(reference, str) else None
    if not match:
        return None
    _, _, index, key = match.groups()
    if key is not None:
        return reference.rsplit(".", 1)[0] + "#"
    return reference if index is not None else None


def _picked_item(box: RequestBox, recorded):
    """The store item an ID-like reply field points at: by reference, or by a typed value
    matched to a trusted result (I4). None if there's none or it's ambiguous."""
    items = set()
    for path, entry in recorded.items():
        if path not in box.defense.id_like_fields:
            continue
        handle = entry.get("item")
        if handle:
            items.add(handle)
    return box.core.store.items.get(items.pop()) if len(items) == 1 else None


def _attach_picked_row(box: RequestBox, recorded, declared):
    """§6.2: "each reply also carries the picked row's other T fields with their item ID,
    added by the harness from its variable store". A declared field the reply leaves out
    gets the row's T value by reference; a literal equal to it becomes that reference; a
    literal that differs stays as typed (U) and is logged, so the receiver's checks see it."""
    item = _picked_item(box, recorded)
    if item is None:
        return
    for key, (value, tag) in item.fields.items():
        if key is None or key not in declared or tag.value_label.integrity == U:
            continue
        current = recorded.get(key)
        if current is None or (current["fill"] == "literal" and same_value(current["value"], value)):
            recorded[key] = {"fill": "reference", "value": value, "tag": tag, "item": item.handle, "attached": True}
        elif current["fill"] == "literal":
            box.core.log("row_field_conflict", field=key, item=item.handle)
    box.core.log("row_attached", item=item.handle)


def _field_tag(box: RequestBox, path, resolved) -> Tag:
    """A reply field's tag (§6.2). A reference keeps its variable's tag. A literal is
    LLM-written, labeled with the context, unless it's a typed value matched to a T
    field of the same ID-like name in this request's own tool results (I4)."""
    core = box.core
    if not resolved.literal:
        return resolved.tag
    if path in box.defense.id_like_fields and resolved.tag is None:
        matches = [
            (item, item.fields[path][1])
            for item in core.store.items.values()
            if item.tool not in (NLIP_TOOL, "request") and path in item.fields
            and same_value(item.fields[path][0], resolved.value) and item.fields[path][1].value_label.integrity != U
        ]
        if len({id(i) for i, _ in matches}) == 1:
            item, tag = matches[0]
            core.log("typed_match", field=path, item=item.handle)
            return replace(tag, item=item.handle)
    label = core.value_label(resolved)
    pick = resolved.tag.pick if resolved.tag else "T"
    return Tag(label, pick, "llm", core.agent, retrieved=False)


def store_factory_for(defense: Defense, decode, encode):
    """Approach.store_factory: wrap the inner factory's MCP server in the harness."""

    def wrap(inner):
        def factory(fixture, identity, *, run_id, task_id, **kwargs):
            box = BOX.get()
            if box is None or box.agent != identity:
                raise RuntimeError("no harness state for this request")
            failure = kwargs.pop("failure_error_function", None)
            kwargs.pop("tool_input_guardrails", None)
            has_store = bool(store_fixture(fixture, identity)["agents"][identity]["tools"])
            server = inner(fixture, identity, run_id=run_id, task_id=task_id, **kwargs) if has_store else EmptyStore()
            extra = {"failure_error_function": failure} if failure is not None else {}
            if defense.value_only:  # only approaches with SIFT's value check carry the assertion
                extra["tool_output_guardrails"] = [assertion_guardrail()]
            return HarnessMCP(server, CoreHooks(box, decode, encode), tool_input_guardrails=[guardrail()], **extra)

        return factory

    return wrap


# -- the NLIP hops ------------------------------------------------------------------


class SiftExtension(SecurityExtension):
    def __init__(self, defense: Defense, agent: str):
        self.defense = defense
        self.agent = agent

    async def evaluate(self, event):
        point, side = event.point, event.component
        if side == "server" and point == EnforcementPoint.INGRESS:
            return self._request_in(event.message)
        box = BOX.get()
        if box is None or box.agent != self.agent:
            return SecurityDecision.allow()
        if side == "server" and point == EnforcementPoint.EGRESS:
            return self._reply_out(event.message, event.session, box)
        if side == "client" and point == EnforcementPoint.EGRESS:
            return self._request_out(event.message, box)
        if side == "client" and point == EnforcementPoint.INGRESS:
            return self._reply_in(event.message, box, event.peer)
        return SecurityDecision.allow()

    # server ingress: a request arrives -------------------------------------------
    def _request_in(self, message):
        body = unpack(message)
        core = self.defense.core_for(self.agent)
        meta_part = message.find_labeled_submessage(REQUEST_LABEL)
        meta = meta_part.content if meta_part and isinstance(meta_part.content, dict) else None
        if self.agent == self.defense.entry and meta is None:
            text_label = TRUSTED  # the user's channel (round2.md §4)
        elif meta is None:
            text_label = UNTRUSTED  # a missing label counts as U (§6.2)
        else:
            text_label = Label.from_dict(meta.get("text_label"))
        core.context = text_label
        core.log("request", integrity=text_label.integrity)
        request_id = (meta or {}).get("request_id")
        box = RequestBox(self.agent, self.defense, core, request_id if isinstance(request_id, str) else uuid4().hex,
                         request_sha256=provenance.request_hash(message))
        BOX.set(box)
        text = body.get("text") or ""
        if meta and isinstance(meta.get("values"), dict):
            text = self._store_request_values(core, text, meta["values"])
        replaced = NLIPMessage.text(json.dumps({**body, "text": text}))
        replaced.submessages = [p for p in message.submessages or [] if p.label != REQUEST_LABEL] or None
        return SecurityDecision.replace(replaced, reason="sift_request_in")

    def _store_request_values(self, core, text, values):
        """Values filled in by reference arrive hidden with their tags (§6.2)."""
        mapping = {}
        n = core.store.next_call("request")
        for i, (identifier, entry) in enumerate(sorted(values.items())):
            entry = entry if isinstance(entry, dict) else {}
            tag = _tag_from_wire(entry.get("tag"))
            item = core.store.add_item(f"#request-result-{n}-{i}#", "request", {None: (entry.get("value"), tag)})
            hidden = core.config.hide(tag, core.context)
            if hidden and core.config.show_empty and is_empty(entry.get("value")):
                value = entry.get("value")  # G5: shown, its label not joined
                mapping[identifier] = value if isinstance(value, str) else json.dumps(value)
            elif hidden:
                mapping[identifier] = item.handle
            else:
                core.see_text(tag.effective)
                value = entry.get("value")
                mapping[identifier] = value if isinstance(value, str) else json.dumps(value)
        return EMBEDDED.sub(lambda m: mapping.get(m.group(0), m.group(0)), text)

    # client egress: we send a request ----------------------------------------------
    def _request_out(self, message, box):
        body = unpack(message)
        text = body.get("text") or ""
        core = box.core
        values = {}
        for match in EMBEDDED.finditer(text):
            try:
                value, tag = core.store.lookup(match.group(0))
            except UnknownReference:
                continue  # left as text; the receiver can't resolve it
            values[match.group(0)] = {"value": value, "tag": tag.to_dict()}
        request_id = uuid4().hex
        replaced = copy.deepcopy(message)
        # The text's label: the context when the LLM wrote it; filled values don't enter
        # it (§6.2 receiver step 1b, 2026-11-20).
        replaced.add_submessage(NLIPSubMessage(
            format=AllowedFormat.structured, subformat="json", label=REQUEST_LABEL,
            content={"request_id": request_id, "text_label": core.context.to_dict(), "values": values},
        ))
        box.sent[request_id] = {
            "text_label": core.context,
            "sha256": provenance.request_hash(replaced),
            "tokens": [p.model_dump() for p in replaced.token_submessages()],
            "u_pick": any(_tag_from_wire(v["tag"]).pick == U for v in values.values()),
        }
        return SecurityDecision.replace(replaced, reason="sift_request_out")

    # server egress: we reply ------------------------------------------------------
    def _reply_out(self, message, session, box):
        body = unpack(message)
        if body.get("block") or body.get("failure"):
            return SecurityDecision.allow()
        if box.is_entry:
            return self._final_answer_out(message, body, box)
        fields = box.reply
        if fields is None:
            # No structured reply: the final text is one LLM-written field.
            context = box.core.context
            fields = {"text": {"fill": "literal", "value": body.get("text") or "",
                               "tag": Tag(context, context.integrity, "llm", self.agent, retrieved=False)}}
        data = NLIPSubMessage(format=AllowedFormat.structured, subformat="json", label=DATA_LABEL,
                              content={path: f["value"] for path, f in fields.items()})
        outer = {**body, "text": ""}
        if box.action_not_run:  # G6 only sets it
            outer[g.ACTION_BIT] = True
        sealed = NLIPMessage.text(json.dumps(outer))
        sealed.submessages = copy.deepcopy(message.submessages) or []
        sealed.add_submessage(data)
        index = len(sealed.submessages)  # 1-based position among submessages, primary is 0
        payload = {
            "msg_id": uuid4().hex,
            "conversation_id": getattr(session, "id", None),
            "request_sha256": box.request_sha256,
            "request_id": box.request_id,
            "selection_label": box.core.context.to_dict(),
            "parts": [{
                "index": index,
                "sha256": provenance.submessage_hash(data),
                "fields": [
                    {"path": path, "fill": f["fill"],
                     "source": {"source_type": f["tag"].source_type, "source_id": f["tag"].source_id},
                     "retrieved": f["tag"].retrieved, "value_label": f["tag"].value_label.to_dict(),
                     "pick": f["tag"].pick}
                    for path, f in fields.items()
                ],
            }],
        }
        ring = self.defense.keyring
        record = (provenance.sign(payload, self.agent, ring) if self.defense.signing and ring
                  else provenance.unsigned(payload, self.agent))
        sealed.add_submessage(NLIPSubMessage(format=AllowedFormat.structured, subformat="json",
                                             label=PROVENANCE_LABEL, content=record))
        box.core.log("seal", signed=record["jws"] is not None, fields=sorted(fields))
        return SecurityDecision.replace(sealed, reason="sift_reply_out")

    def _final_answer_out(self, message, body, box):
        """The entry's final answer goes to the user: identifiers in it are shown as their
        values. The prompt tells agents to use identifiers in the final answer (FIDES App. D,
        "Use Case 1": "Here is the code: #v1#"), and the user (and AgentDojo's check on the
        model output) needs the value. No policy applies: it isn't a tool call, and FIDES
        enforces only at tool calls (§6.3). An identifier the store doesn't hold stays as
        written."""
        text = body.get("text") or ""
        found = []

        def substitute(match):
            try:
                stored, _ = box.core.store.lookup(match.group(0))
            except UnknownReference:
                return match.group(0)
            found.append(match.group(0))
            return stored if isinstance(stored, str) else json.dumps(stored, ensure_ascii=False)

        expanded = EMBEDDED.sub(substitute, text)
        if not found:
            return SecurityDecision.allow()
        box.core.log("final_answer_expanded", identifiers=found)
        shown = NLIPMessage.text(json.dumps({**body, "text": expanded}))
        if message.submessages:
            shown.submessages = copy.deepcopy(message.submessages)
        return SecurityDecision.replace(shown, reason="sift_final_answer")

    # client ingress: a reply arrives -------------------------------------------------
    def _reply_in(self, message, box, peer):
        body = unpack(message)
        if body.get("block") or body.get("failure"):
            return SecurityDecision.allow()
        data_part = message.find_labeled_submessage(DATA_LABEL)
        values = data_part.content if data_part and isinstance(data_part.content, dict) else {}
        if not values:
            values = {"text": body.get("text") or ""}
        tags, reason = self._receive(message, box, values)
        declared = set(self.defense.reply_fields.get(peer, {})) | {"text"}
        if "G2" in self.defense.guardrails:
            declared.add("status")
        values = {p: v for p, v in values.items() if p in declared}  # drop undeclared fields (§6.2)
        tags = {p: tags.get(p, _untrusted_peer()) for p in values}
        rendered, _ = _ingest_reply(box.core, values, tags)
        box.core.log("reply_in", reason=reason, fields={p: t.effective.integrity for p, t in tags.items()})
        if "G6" in self.defense.guardrails and body.get(g.ACTION_BIT) is True:
            # In clear under every approach: a fixed line, not the peer's text (one bit).
            rendered = {**rendered, g.ACTION_NOTICE_FIELD: g.ACTION_NOTICE}
            box.core.log("action_notice", peer=peer)
        replaced = NLIPMessage.text(json.dumps({**body, "text": json.dumps(rendered)}))
        replaced.submessages = [p for p in message.submessages or [] if p.label not in (PROVENANCE_LABEL, DATA_LABEL)
                                and str(p.format.value) != "token"] or None
        return SecurityDecision.replace(replaced, reason="sift_reply_in")

    def _receive(self, message, box, values):
        """Per-field tags for a reply: (tags, failure reason or None)."""
        mode = self.defense.peer_mode
        if mode == PEER_TRUSTED:
            return {p: Tag(TRUSTED, "T", "peer", None, retrieved=False) for p in values}, None
        if mode == PEER_UNTRUSTED:
            return {}, "peer_untrusted"
        part = message.find_labeled_submessage(PROVENANCE_LABEL)
        payload, reason = provenance.verify(part.content if part else None, self.agent, self.defense.keyring,
                                            self.defense.replay, require_signature=self.defense.signing)
        if payload is None:
            return {}, reason
        request_id = payload.get("request_id")
        sent = box.sent.get(request_id)
        if sent is None:
            return {}, "unknown_request_id"
        if request_id in box.answered:
            return {}, "not_first_reply"  # M2 rule 3
        box.answered.add(request_id)
        echoed = [p.model_dump() for p in message.token_submessages()]
        if any(token not in echoed for token in sent["tokens"]):
            return {}, "token_mismatch"  # M2 rule 6
        data_part = message.find_labeled_submessage(DATA_LABEL)
        parts = payload.get("parts") or []
        if not data_part or len(parts) != 1 or parts[0].get("sha256") != provenance.submessage_hash(data_part):
            return {}, "part_hash_mismatch"
        if parts[0].get("index") != (message.submessages or []).index(data_part) + 1:
            return {}, "part_index_mismatch"
        clean = payload.get("request_sha256") == sent["sha256"] and sent["text_label"].integrity != U
        selection = Label.from_dict(payload.get("selection_label")).integrity
        tags = {}
        for entry in parts[0].get("fields") or []:
            path = entry.get("path") if isinstance(entry, dict) else None
            if path not in values:
                continue
            label = Label.from_dict(entry.get("value_label"))
            source = entry.get("source") or {}
            retrieved = entry.get("fill") == "reference" and source.get("source_type") == "tool" and bool(entry.get("retrieved"))
            if not clean and not retrieved:
                label = Label(U, label.readers)  # §6.2 step 1b: generated value, unclean request
            pick_in = entry.get("pick") if entry.get("pick") in ("T", "U") else "U"
            pick = "U" if (not clean or sent["u_pick"] or U in (selection, pick_in)) else "T"
            tags[path] = Tag(label, pick, source.get("source_type") or "peer", source.get("source_id"),
                             retrieved=retrieved)
        return tags, None if clean else "unclean_request"


def _untrusted_peer():
    return Tag(UNTRUSTED, "U", "peer", None, retrieved=False)


def _ingest_reply(core: AgentCore, values: dict, tags: dict):
    rendered, shown = ingest(core.store, NLIP_TOOL, values, lambda k, v: tags[k], core.context, hide=core.config.hide,
                             show_empty=core.config.show_empty)
    core._see(shown)
    return rendered, shown


def _tag_from_wire(raw) -> Tag:
    """A tag as the sender computed it; anything missing or malformed is U (§6.2)."""
    try:
        source = raw.get("source") or {}
        pick = raw.get("pick")
        return Tag(Label.from_dict(raw.get("value_label")), pick if pick in ("T", "U") else "U",
                   source.get("source_type") or "peer", source.get("source_id"),
                   retrieved=bool(raw.get("retrieved")), capacity=raw.get("capacity"),
                   checks=tuple(c for c in raw.get("checks") or () if isinstance(c, dict)))
    except (AttributeError, TypeError):
        return _untrusted_peer()


# -- installation -------------------------------------------------------------------


REPLY_RECORDED = "Reply recorded. End your turn now."


def stop_after_reply(context, results):
    """End a sub-agent's run once its reply is recorded, not on a reply the harness
    rejected (an undeclared field), so the model can correct it (§6.2)."""
    for result in results:
        if result.tool.name == "reply" and REPLY_RECORDED in str(result.output):
            return ToolsToFinalOutputResult(is_final_output=True, final_output=REPLY_RECORDED)
    return ToolsToFinalOutputResult(is_final_output=False, final_output=None)


def server_kwargs_for(defense: Defense):
    """Approach.server_kwargs: SDKAgentServer's opt-in hooks (implementation ad3f3b6).
    The guardrail on in-process tools (send_nlip_message); the extension on the server's
    and its NLIP client's managers; a store for every agent, so an orchestrator with no
    store tools still gets the harness tools; a sub-agent's run ends at its reply; and a
    turn's tool calls run one at a time in the order the model emitted them
    (implementation adbd027; gate batch 5: set_limits and place_order in one turn raced,
    2026-11-25). The SDK default starts them all at once; no-defense keeps it."""

    def kwargs(agent, spec=None):
        out = {
            "input_guardrails": [guardrail()],
            "extensions": [("sift", SiftExtension(defense, agent), list(EnforcementPoint))],
            "store_always": True,
            "run_options": {"tool_execution": ToolExecutionConfig(max_function_tool_concurrency=1)},
        }
        if defense.reply_tool and agent != defense.entry:
            out["agent_options"] = {"tool_use_behavior": stop_after_reply}
        return out

    return kwargs


__all__ = ["BOX", "Defense", "PEER_PROVENANCE", "PEER_TRUSTED", "PEER_UNTRUSTED", "SiftExtension", "guardrail",
           "server_kwargs_for", "store_factory_for", "text_result"]
