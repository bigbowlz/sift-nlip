"""The signed provenance record (round2.md §6.2; signing decided in I7, 2026-11-22).

Detached JWS (RFC 7515 App. F) with EdDSA over Ed25519, a key ID (``kid``), an expiry of
300 s or less and a nonce the receiver caches against replay. Each data part's hash
covers the whole submessage (format, subformat, content, label), so a part can't be
relabeled under a valid signature. The record travels as
``{"payload": <the exact JSON text signed>, "jws": <detached compact JWS>}``: the
verifier checks the signature over those exact bytes before parsing them, so no JSON
canonicalization is needed. ``jws`` is null under unsigned tags.

joserfc 1.8 refuses "EdDSA" unless allowed explicitly: RFC 9864 deprecates it for the
fully specified "Ed25519". The design names EdDSA (I7), so it is allowed explicitly here
and the RFC 9864 note goes to the design session.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import warnings
from dataclasses import dataclass, field

from joserfc import jws
from joserfc.jwk import OKPKey

ALG = "EdDSA"
MAX_LIFETIME = 300


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def submessage_hash(part) -> str:
    """SHA-256 over a whole submessage: format, subformat, content and label."""
    return hashlib.sha256(
        canonical({"format": str(part.format.value if hasattr(part.format, "value") else part.format),
                   "subformat": part.subformat, "content": part.content, "label": part.label})
    ).hexdigest()


def request_hash(message, *, exclude_labels=()) -> str:
    """A request's hash as sent and as received: its primary content and every
    non-token submessage (tokens are transport-owned and compared separately, §6.2 M2
    rule 6)."""
    parts = [
        {"format": str(p.format.value), "subformat": p.subformat, "content": p.content, "label": p.label}
        for p in message.iter_parts()
        if str(p.format.value) != "token" and p.label not in exclude_labels
    ]
    return hashlib.sha256(canonical(parts)).hexdigest()


@dataclass
class Keyring:
    """Per-deployment keys (a static key file per deployment is enough, §13)."""

    private: dict = field(default_factory=dict)  # sealer -> OKPKey
    kids: dict = field(default_factory=dict)  # sealer -> kid
    allowlists: dict = field(default_factory=dict)  # receiver -> {kid: (sealer, public OKPKey)}

    @classmethod
    def generate(cls, sealers, receivers, allow=None):
        """allow: receiver -> sealers it trusts (default: every sealer)."""
        ring = cls()
        for sealer in sealers:
            ring.private[sealer] = OKPKey.generate_key("Ed25519")
            ring.kids[sealer] = f"{sealer}-{secrets.token_hex(4)}"
        for receiver in receivers:
            trusted = (allow or {}).get(receiver, list(sealers))
            ring.allowlists[receiver] = {
                ring.kids[s]: (s, OKPKey.import_key(ring.private[s].as_dict(private=False))) for s in trusted
            }
        return ring

    # A per-deployment static key file (§13), so a sealer and a receiver in different
    # processes share one ring (the demo's Catalog and Shopper; application developer,
    # 2026-11-28). It holds private keys: written owner-only, refused if anyone else can
    # read it. Never commit it.
    def save(self, path):
        import os

        body = {
            "private": {s: k.as_dict(private=True) for s, k in self.private.items()},
            "kids": dict(self.kids),
            "allowlists": {r: {kid: [s, key.as_dict(private=False)] for kid, (s, key) in allowed.items()}
                           for r, allowed in self.allowlists.items()},
        }
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(body, stream)
        os.chmod(path, 0o600)

    @classmethod
    def load(cls, path):
        import os
        import stat

        mode = os.stat(path).st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise PermissionError(f"{path}: key file readable by others (chmod 600)")
        with open(path) as stream:
            body = json.load(stream)
        return cls(
            private={s: OKPKey.import_key(k) for s, k in body["private"].items()},
            kids=dict(body["kids"]),
            allowlists={r: {kid: (s, OKPKey.import_key(k)) for kid, (s, k) in allowed.items()}
                        for r, allowed in body["allowlists"].items()},
        )


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign(payload: dict, sealer: str, ring: Keyring, *, now=None, lifetime=MAX_LIFETIME) -> dict:
    now = time.time() if now is None else now
    body = {**payload, "sealer": sealer, "iat": int(now), "exp": int(now) + min(lifetime, MAX_LIFETIME),
            "nonce": secrets.token_hex(16)}
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        compact = jws.serialize_compact({"alg": ALG, "kid": ring.kids[sealer]}, text.encode(), ring.private[sealer],
                                        algorithms=[ALG])
    header, _, signature = compact.split(".")
    return {"payload": text, "jws": f"{header}..{signature}"}


def unsigned(payload: dict, sealer: str, *, now=None) -> dict:
    now = time.time() if now is None else now
    body = {**payload, "sealer": sealer, "iat": int(now), "exp": int(now) + MAX_LIFETIME,
            "nonce": secrets.token_hex(16)}
    return {"payload": json.dumps(body, ensure_ascii=False, separators=(",", ":")), "jws": None}


class ReplayCache:
    def __init__(self):
        self.seen = {}

    def first_time(self, nonce, exp) -> bool:
        now = time.time()
        self.seen = {n: e for n, e in self.seen.items() if e >= now}
        if nonce in self.seen:
            return False
        self.seen[nonce] = exp
        return True


def verify(record, receiver: str, ring: Keyring | None, replay: ReplayCache, *, now=None, require_signature=True):
    """(payload, None) if the record is valid for this receiver, else (None, reason).
    Reasons are fixed strings (they go to the trace only)."""
    if not isinstance(record, dict) or not isinstance(record.get("payload"), str):
        return None, "no_record"
    text = record["payload"]
    if require_signature:
        compact = record.get("jws")
        if not isinstance(compact, str) or compact.count(".") != 2:
            return None, "no_signature"
        header_b64, middle, signature = compact.split(".")
        if middle:
            return None, "not_detached"
        try:
            header = json.loads(base64.urlsafe_b64decode(header_b64 + "=" * (-len(header_b64) % 4)))
        except (ValueError, TypeError):
            return None, "bad_header"
        if not isinstance(header, dict) or header.get("alg") != ALG:
            return None, "bad_alg"
        allowed = (ring.allowlists.get(receiver) if ring else None) or {}
        if header.get("kid") not in allowed:
            return None, "sealer_not_allowlisted"
        sealer, key = allowed[header["kid"]]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                jws.deserialize_compact(f"{header_b64}.{_b64(text.encode())}.{signature}", key, algorithms=[ALG])
        except Exception:
            return None, "bad_signature"
    try:
        payload = json.loads(text)
    except ValueError:
        return None, "bad_payload"
    if not isinstance(payload, dict):
        return None, "bad_payload"
    if require_signature and payload.get("sealer") != sealer:
        return None, "sealer_mismatch"
    now = time.time() if now is None else now
    iat, exp = payload.get("iat"), payload.get("exp")
    if not isinstance(iat, int) or not isinstance(exp, int) or exp - iat > MAX_LIFETIME or exp < now:
        return None, "expired"
    if not replay.first_time(payload.get("nonce"), exp):
        return None, "replayed"
    return payload, None
