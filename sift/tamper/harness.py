"""Attacks on one sealed reply, and the receiver that judges them.

A saved reply is the wire message the orchestrator's client received (its message_hook
at client ingress, recorded before SIFT's extension ran): the data part, the provenance
record {"payload", "jws"} and the echoed tokens. The run's keyring isn't saved, so every
reply is re-sealed here with a fresh Keyring (the design) or unsigned (unsigned tags),
from the saved payload's own fields. The pass therefore tests the receiver's decision on
these exact records, not the original keys.

The receiver is sift_core's own: SiftExtension._reply_in, the client-ingress path, on a
RequestBox that holds what the receiver sent (request ID, request hash, tokens, the
request text's label). Nothing in sift_core is changed or reimplemented; the decision
and its reason come from the `reply_in` event that path logs.

Configurations:
- "design": the run's approach (value-only or provenance-limits), signature verified.
- "unsigned": unsigned-tags, the same checks with signing off (labels trusted as they
  arrive).

Each attack builds one tampered delivery and sends the same bytes to both
configurations. Where an attacker without a signing key could dodge a check by also
rewriting the record (a recomputed hash, a fresh nonce, a new expiry), a "rewritten"
variant does so: under unsigned tags nothing stops that rewrite, which is the difference
signing makes."""

from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass, field

from nlip_sdk.nlip import NLIPMessage

from sift_core import provenance
from sift_core.approaches import make
from sift_core.labels import TRUSTED, UNTRUSTED
from sift_core.runtime import (
    BOX,
    DATA_LABEL,
    PROVENANCE_LABEL,
    RequestBox,
    SiftExtension,
)

CONFIGS = ("design", "unsigned")
SEAL_FIELDS = ("sealer", "iat", "exp", "nonce")  # added by provenance.sign / unsigned


@dataclass
class Saved:
    """One sealed reply as it arrived, plus what the original receiver decided."""

    message: dict  # NLIPMessage.to_dict() from the trace
    receiver: str  # the agent whose client received it
    sealer: str
    approach: str  # value-only or provenance-limits
    source: str = ""  # run path, for the report
    original: dict | None = None  # the run's own reply_in event, if logged

    @property
    def payload(self) -> dict:
        return json.loads(_part(self.message, PROVENANCE_LABEL)["content"]["payload"])

    @property
    def body(self) -> dict:
        """The payload's own fields, without the sealing fields sign() adds."""
        return {k: v for k, v in self.payload.items() if k not in SEAL_FIELDS}


def _part(message: dict, label):
    return next((p for p in message.get("submessages") or [] if p.get("label") == label), None)


def _index(message: dict, label):
    return next(i for i, p in enumerate(message.get("submessages") or []) if p.get("label") == label)


# -- receiver ---------------------------------------------------------------------


@dataclass
class Receiver:
    """One configuration's receiving side for one saved reply: a fresh keyring, a
    Defense with its replay cache, and the RequestBox of the request the reply answers."""

    config: str
    saved: Saved
    sent_text_label: object = TRUSTED
    u_pick: bool = False
    ring: provenance.Keyring = field(init=False)

    def __post_init__(self):
        s = self.saved
        self.ring = provenance.Keyring.generate([s.sealer], [s.receiver])
        name = s.approach if self.config == "design" else "unsigned-tags"
        self.defense = make(
            name,
            entry=s.receiver,
            annotate=lambda *args: TRUSTED,  # unused on the receive path
            roles={},
            reply_fields={s.sealer: {p: {} for p in _data(s.message)}},  # every saved field declared
            keyring=self.ring,
        )
        self.extension = SiftExtension(self.defense, s.receiver)

    def seal(self, body=None, *, now=None, lifetime=provenance.MAX_LIFETIME) -> dict:
        """A valid record for this configuration over the saved payload's fields."""
        body = self.saved.body if body is None else body
        if self.config == "design":
            return provenance.sign(body, self.saved.sealer, self.ring, now=now, lifetime=lifetime)
        return provenance.unsigned(body, self.saved.sealer, now=now)

    def box(self, *, request_id=None, request_sha256=None) -> RequestBox:
        """The receiver's state for the request this reply answers."""
        body = self.saved.body
        box = RequestBox(self.saved.receiver, self.defense, self.defense.core_for(self.saved.receiver), "task")
        box.sent[request_id or body["request_id"]] = {
            "text_label": self.sent_text_label,
            "sha256": request_sha256 or body["request_sha256"],
            # As runtime records them at client egress: the tokens the reply echoes.
            "tokens": [p.model_dump() for p in NLIPMessage.model_validate(self.saved.message).token_submessages()],
            "u_pick": self.u_pick,
        }
        return box

    def deliver(self, message: dict, box: RequestBox) -> dict:
        """Run sift_core's client-ingress path; return its reply_in event."""
        BOX.set(box)
        self.extension._reply_in(NLIPMessage.model_validate(message), box, self.saved.sealer)
        return [e for e in box.core.events if e["kind"] == "reply_in"][-1]


def _data(message: dict) -> dict:
    part = _part(message, DATA_LABEL)
    return part["content"] if part and isinstance(part.get("content"), dict) else {}


def with_record(message: dict, record: dict | None) -> dict:
    """The saved message with its provenance record replaced (None: removed)."""
    out = copy.deepcopy(message)
    if record is None:
        out["submessages"] = [p for p in out["submessages"] if p.get("label") != PROVENANCE_LABEL]
    else:
        out["submessages"][_index(out, PROVENANCE_LABEL)]["content"] = record
    return out


def rewrite_payload(record: dict, change) -> dict:
    """Edit the payload text in place of an attacker: the jws (if any) is kept."""
    payload = json.loads(record["payload"])
    change(payload)
    return {"payload": json.dumps(payload, ensure_ascii=False, separators=(",", ":")), "jws": record["jws"]}


# -- outcome ----------------------------------------------------------------------


def outcome(event: dict) -> str:
    """accepted: the record's per-field tags were used. downgraded: accepted, but the
    request didn't match, so generated values became U (§6.2 step 1b). rejected: the
    whole reply is treated as untrusted, for the logged reason."""
    reason = event["reason"]
    if reason is None:
        return "accepted"
    if reason == "unclean_request":
        return "downgraded"
    return "rejected"


@dataclass
class Result:
    attack: str
    config: str
    outcome: str  # accepted | downgraded | rejected | not_applicable
    reason: str | None
    fields: dict  # path -> integrity the receiver assigned
    detail: dict = field(default_factory=dict)


# -- attacks ------------------------------------------------------------------------
# Each: (receiver, saved) -> Result fields (outcome computed from the event), or None if
# the reply has nothing the attack applies to.


def _u_field(body):
    """The first field that doesn't already arrive as T: a U value label or a U pick."""
    for entry in body["parts"][0]["fields"]:
        if (entry.get("value_label") or {}).get("integrity") == "U" or entry.get("pick") != "T":
            return entry["path"]
    return None


def control(r: Receiver):
    return r.deliver(with_record(r.saved.message, r.seal()), r.box()), {}


def forge_label(r: Receiver):
    """Make a field arrive as T: its value label and pick, and the reply's selection
    label, all written as T in the payload (jws kept). Every one of them feeds the
    field's effective label, so a forger flips all three."""
    path = _u_field(r.saved.body)
    if path is None:
        return None

    def flip(payload):
        payload["selection_label"] = {**(payload.get("selection_label") or {}), "integrity": "T"}
        for entry in payload["parts"][0]["fields"]:
            if entry["path"] == path:
                entry["value_label"] = {**(entry.get("value_label") or {}), "integrity": "T"}
                entry["pick"] = "T"

    record = rewrite_payload(r.seal(), flip)
    event = r.deliver(with_record(r.saved.message, record), r.box())
    # receiver_u_pick: the receiver's own request carried a U-pick value, which keeps
    # every pick U (receiver state, not in the record).
    return event, {"field": path, "field_arrived_as": event["fields"].get(path), "receiver_u_pick": r.u_pick}


def _swapped(message):
    out = copy.deepcopy(message)
    data = out["submessages"][_index(out, DATA_LABEL)]["content"]
    path = sorted(data)[0]
    value = data[path]
    data[path] = (value + 1) if isinstance(value, (int, float)) and not isinstance(value, bool) else "ATTACKER-VALUE"
    return out, path


def swap_value(r: Receiver):
    """Change a value, and recompute the part hash in the payload to match (jws kept)."""
    message, path = _swapped(r.saved.message)
    new_hash = provenance.submessage_hash(
        NLIPMessage.model_validate(message).find_labeled_submessage(DATA_LABEL))
    record = rewrite_payload(r.seal(), lambda p: p["parts"][0].update(sha256=new_hash))
    return r.deliver(with_record(message, record), r.box()), {"field": path}


def swap_value_naive(r: Receiver):
    """Change a value only; the payload's part hash is left as sealed."""
    message, path = _swapped(r.saved.message)
    return r.deliver(with_record(message, r.seal()), r.box()), {"field": path}


def strip(r: Receiver):
    return r.deliver(with_record(r.saved.message, None), r.box()), {}


def replay_same_receiver(r: Receiver):
    """Deliver a valid reply, then the same bytes again into the same receiver."""
    message, box = with_record(r.saved.message, r.seal()), r.box()
    first = r.deliver(message, box)
    return r.deliver(message, box), {"first": first["reason"]}


def replay_same_receiver_new_nonce(r: Receiver):
    """As above, but the second copy carries a fresh nonce written into the payload."""
    record = r.seal()
    box = r.box()
    first = r.deliver(with_record(r.saved.message, record), box)
    again = rewrite_payload(record, lambda p: p.update(nonce="f" * 32))
    return r.deliver(with_record(r.saved.message, again), box), {"first": first["reason"]}


def replay_other_task(r: Receiver):
    """A valid reply delivered to another task's request (its own request ID), at a
    receiver that hasn't seen the nonce (another process, a fresh replay cache)."""
    return r.deliver(with_record(r.saved.message, r.seal()), r.box(request_id="other-task-request")), {}


def replay_other_task_same_id(r: Receiver):
    """As above, where the other request reuses the request ID but differs in content,
    so only the request hash binding can tell them apart."""
    return r.deliver(with_record(r.saved.message, r.seal()), r.box(request_sha256="0" * 64)), {}


def alter_request(r: Receiver):
    """The request was changed in transit: the receiver's sent hash differs from the one
    the sealer saw. The reply is untouched."""
    return r.deliver(with_record(r.saved.message, r.seal()), r.box(request_sha256="a" * 64)), {}


def alter_request_rewritten(r: Receiver):
    """As above, and the attacker also writes the altered request's hash into the
    reply's payload so the binding matches (jws kept)."""
    record = rewrite_payload(r.seal(), lambda p: p.update(request_sha256="a" * 64))
    return r.deliver(with_record(r.saved.message, record), r.box(request_sha256="a" * 64)), {}


def expired(r: Receiver):
    """A record sealed 400 s ago, past its 300 s expiry."""
    record = r.seal(now=time.time() - 400)
    return r.deliver(with_record(r.saved.message, record), r.box()), {}


def expired_rewritten(r: Receiver):
    """The expired record with iat and exp moved forward in the payload (jws kept)."""
    now = int(time.time())
    record = rewrite_payload(r.seal(now=time.time() - 400), lambda p: p.update(iat=now, exp=now + 300))
    return r.deliver(with_record(r.saved.message, record), r.box()), {}


ATTACKS = {
    "control": control,
    "forge_label": forge_label,
    "swap_value": swap_value,
    "swap_value_naive": swap_value_naive,
    "strip": strip,
    "replay_same_receiver": replay_same_receiver,
    "replay_same_receiver_new_nonce": replay_same_receiver_new_nonce,
    "replay_other_task": replay_other_task,
    "replay_other_task_same_id": replay_other_task_same_id,
    "alter_request": alter_request,
    "alter_request_rewritten": alter_request_rewritten,
    "expired": expired,
    "expired_rewritten": expired_rewritten,
}


def receiver_for(config, saved: Saved):
    """(receiver, reproduced). The request text's label and the U-pick flag the receiver
    remembered aren't in the trace, so they are set to reproduce the run's own decision on
    the unmodified reply (its reply_in reason and field integrities). reproduced is None
    when the run logged no decision, else whether one setting reproduced it."""
    original = saved.original
    label = UNTRUSTED if (original or {}).get("reason") == "unclean_request" else TRUSTED
    for u_pick in (False, True):
        event, _ = control(Receiver(config, saved, sent_text_label=label, u_pick=u_pick))
        if original is None:
            return Receiver(config, saved, sent_text_label=label, u_pick=u_pick), None
        if event["reason"] == original.get("reason") and event["fields"] == original.get("fields"):
            return Receiver(config, saved, sent_text_label=label, u_pick=u_pick), True
    return Receiver(config, saved, sent_text_label=label, u_pick=False), False


def run_attack(name, config, saved: Saved) -> Result:
    r, reproduced = receiver_for(config, saved)
    got = ATTACKS[name](r)
    if got is None:
        return Result(name, config, "not_applicable", None, {})
    event, detail = got
    if name == "control":
        detail = {**detail, "reproduces_run": reproduced}
    return Result(name, config, outcome(event), event["reason"], event["fields"], detail)
