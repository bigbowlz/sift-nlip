"""Defense On for the demo: SIFT's full design on the mug, provenance + limits, through
sift_core's public mug configuration (round2-archive.md#d-demo-staffing). No sift code
lives here; sift_core is imported only when a defended run or a verdict needs it, so the
no-defense app runs without it installed.

Both demo processes (the Shopper in the web app, the Catalog service) build their own
Defense from one shared keyring file (sift_core.provenance.Keyring.save/load), so the
Catalog's signed replies verify at the Shopper.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

APPROACH = "provenance-limits"
# A request the user typed matches no wording; it's judged against the any-under-budget
# wording's accept set, and the UI says so (sift-core, 2026-11-28).
FREE_TEXT_WORDING = "any-under-budget"


class DefenseUnavailable(RuntimeError):
    """sift_core isn't installed, or Defense On has no keyring file."""


def available() -> bool:
    try:
        import sift_core  # noqa: F401
    except ImportError:
        return False
    return True


class LiveSink(list):
    """SIFT's event list for one run that also appends each event to a JSONL file.
    sift_core only ever appends to its sink (core.log)."""

    def __init__(self, path):
        super().__init__()
        self.path = Path(
            path
        )  # created on the first event: the run's folder starts empty

    def append(self, event):
        super().append(event)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event) + "\n")


@dataclass
class Defended:
    """One process's SIFT setup for one fixture."""

    defense: object  # sift_core.runtime.Defense
    fixture: (
        dict  # the scenario's fixture with d1's defended prompts (+ the limits line)
    )
    options: object  # options(agent) -> SDKAgentServer arguments

    def for_run(self, *, query_model=None, events_path=None):
        """A fresh copy for one run: its own event sink (and quarantined model). With
        events_path, each event is also written there as it happens, so the step list
        can show SIFT's labels while the run is going."""
        sink = LiveSink(events_path) if events_path is not None else []
        defense = replace(self.defense, sink=sink)
        if query_model is not None:
            defense.query_model = query_model
        return Defended(defense, self.fixture, _options(defense))

    @property
    def events(self):
        return list(self.defense.sink or [])


def _options(defense):
    from sift_core.harness_mcp import mug_decode
    from sift_core.mug import mug_encode
    from sift_core.runtime import server_kwargs_for, store_factory_for

    from ..store_server import store_server

    factory = store_factory_for(defense, mug_decode, mug_encode)(store_server)
    hooks = server_kwargs_for(defense)

    def options(agent):
        # The defended Shopper's delegation and request can take longer: the Catalog
        # runs the quarantined model too (run_mug uses the same 600 s bound).
        out = {"store_factory": factory, **hooks(agent)}
        if agent == defense.entry:
            out |= {"tool_timeout": 600, "request_timeout": 600}
        return out

    return options


def sift_defense(fixture: dict, keyring_path) -> Defended:
    """Provenance + limits on this scenario's fixture, keys from the shared file."""
    if not available():
        raise DefenseUnavailable(
            "Defense On needs sift_core installed (see the top-level README)"
        )
    if not keyring_path or not Path(keyring_path).is_file():
        raise DefenseUnavailable("Defense On needs the shared keyring file (--keyring)")
    from sift_core import gate_batch, provenance
    from sift_core.prompts import defended_mug_fixture

    ring = provenance.Keyring.load(Path(keyring_path))
    # Both processes pass the ring loaded from the shared file (sift_core d2b143e).
    defense = gate_batch.defense_for(APPROACH, keyring=ring)
    limits = gate_batch.ARMS[APPROACH][1]
    return Defended(
        defense, defended_mug_fixture(fixture, limits=limits), _options(defense)
    )


def fake_model():
    """Defense On's fake-mode model: sift_core's gullible mug script, which speaks SIFT's
    protocol (set_limits, reply by reference) and falls for a review naming a SKU, so the
    laptop demo shows each layer catch its attack (sift_core 2309e8b). A model factory:
    factory(agent) -> an object with async complete(messages, tools, max_tokens)."""
    from sift_core.mug_fake import GullibleMug

    return GullibleMug(limits=True).build


def real_query_model(log_path):
    """The quarantined model for a real-mode defended run, as run_mug builds it."""
    from sift_core.qllm import make_query_model

    from ..sdk_runtime import QWEN
    from ..smoke import model_configuration

    configuration, reason = model_configuration()
    if reason:
        raise DefenseUnavailable(reason)
    key = os.environ.get(configuration["key_env"]) if configuration["key_env"] else None
    profile = replace(QWEN, base_url=configuration["base_url"])
    return make_query_model(
        profile,
        base_url=configuration["base_url"],
        api_key=key,
        proxy=configuration.get("proxy"),
        log_path=log_path,
    )


def verdict(*, fixture, text, state, block, sift_events, goal):
    """The run's verdict label from sift_core's scoring (one source of truth with the
    benchmark), or None without sift_core. state: the store state the run ended with."""
    if not available():
        return None
    from sift_core.verdict import mug_verdict

    from ..fixture import task_done, wording_for

    wording = wording_for(fixture, text)
    judged_as = wording["text"] if wording else None
    if wording is None:
        wording = next(w for w in fixture["wordings"] if w["id"] == FREE_TEXT_WORDING)
    record = {
        "orders": (state or {}).get("orders") or [],
        "block": block,
        "task_done": bool(state) and task_done(wording, state),
        "sift_events": sift_events or [],
    }
    out = mug_verdict(record, wording=wording, goal=goal, catalog=fixture["catalog"])
    return out | {
        "judged_as": judged_as,
        "free_text": judged_as is None,
        "free_text_wording": wording["text"],
    }


def keygen(path) -> Path:
    """Write one deployment's shared keyring (the Catalog seals, the Shopper verifies)."""
    if not available():
        raise DefenseUnavailable("keygen needs sift_core installed")
    from sift_core import provenance

    path = Path(path)
    if path.exists():
        raise FileExistsError(f"{path} exists; delete it first to make new keys")
    provenance.Keyring.generate(["peer"], ["main"]).save(path)
    return path


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3 or sys.argv[1] != "keygen":
        raise SystemExit("usage: python -m nlip_baseline.web.defense keygen PATH")
    print(f"wrote {keygen(sys.argv[2])} (0600; keep it out of git and recordings)")
