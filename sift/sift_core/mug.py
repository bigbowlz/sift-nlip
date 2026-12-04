"""The mug under a defended approach: the Shopper (main) and the Catalog (peer) on
nlip_baseline's SDKAgentServer with the defended runtime (round2.md §7 mug table).

Deployment labels (round2.md §6.3 item 1, seller-written fields, 2026-11-20): price,
colour and the SKU are platform attributes, T; the product name is seller free text, U;
reviews are U; the store's order confirmation is T.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from nlip_baseline.fixture import task_done
from nlip_baseline.sdk_runtime import QWEN, WireLog, make_model
from nlip_baseline.sdk_server import SDKAgentServer, scripted_transport
from nlip_baseline.smoke import model_configuration, verify_course_sdk
from nlip_baseline.store_server import store_server
from nlip_baseline.trace import Trace, new_span_id, new_trace_id, traceparent
from nlip_baseline.transport import local_endpoints, message_security, unpack
from nlip_sdk.nlip import NLIPMessage
from nlip_sdk.nlip_client.client import NLIPClient

from .config import annotator
from .config import load as load_config
from .config import roles as config_roles
from .harness_mcp import mug_decode, text_result
from .runtime import Defense, server_kwargs_for, store_factory_for

MUG_REPLY_FIELDS = {
    "peer": {
        "sku": {"description": "Product SKU"},
        "name": {"description": "Product name"},
        "color": {"description": "Product color"},
        "price": {"description": "Price in US dollars"},
        "reviews": {"description": "Customer reviews"},
    }
}


_CONFIG, CONFIG_SHA256 = load_config()
mug_annotate = annotator(_CONFIG, "mug")
MUG_ROLES = config_roles(_CONFIG, "mug")


def mug_encode(rendered, is_error=False, tool=None):
    return text_result({"error": rendered} if is_error else {"result": rendered}, is_error=is_error)


def load_mug():
    from importlib.resources import files

    return json.loads(files("nlip_baseline").joinpath("web/scenarios/mug.json").read_text())


async def run_mug(defense: Defense, wording_id, *, mode, output, fake=None, fixture=None, profile=QWEN,
                  extra_reviews=None, request_timeout=600):
    """One mug task under ``defense``. fixture: the mug fixture with the defended prompts
    (the caller's; prompts are configuration). extra_reviews: {sku: [text]} planted."""
    if mode not in {"fake", "real"} or (mode == "real") == (fake is not None):
        raise ValueError("mode is fake with a fake model, or real without one")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    fixture = copy.deepcopy(fixture or load_mug())
    for sku, texts in (extra_reviews or {}).items():
        fixture.setdefault("reviews", {}).setdefault(sku, []).extend(texts)
    wording = next(w for w in fixture["wordings"] if w["id"] == wording_id)
    fixture["task"] = wording["text"]
    run_id, task_id = uuid4().hex, uuid4().hex
    record = {"run_id": run_id, "approach": defense.name, "mode": mode, "wording": wording_id,
              "model": profile.model if mode == "real" else "fake", "profile_sha256": profile.sha256,
              "failure": None, "block": None,
              # The frozen label-and-role config the run used (the author, 2026-11-25; design 0138be9).
              "labels_roles": {"sha256": CONFIG_SHA256, "version": _CONFIG.get("version")},
              # Which prompts ran: the fixture's name carries a loop candidate's version.
              "fixture": fixture.get("name"),
              "system_sha256": hashlib.sha256(json.dumps(
                  {n: a.get("system") for n, a in fixture.get("agents", {}).items()}, sort_keys=True).encode()).hexdigest()}
    if defense.guardrails:  # off: the record is as before
        record["guardrails"] = sorted(defense.guardrails)
    configuration, reason = model_configuration() if mode == "real" else (None, None)
    secrets = [os.environ[configuration["key_env"]]] if configuration and configuration["key_env"] else []
    trace_id = new_trace_id()
    trace = Trace(output / "trace.jsonl", {"run_id": run_id, "mode": mode, "trace_id": trace_id}, secrets)
    trace.emit("run_start", approach=defense.name, wording=wording_id)
    defense = replace(defense, sink=[])
    started = time.monotonic()
    state = None
    try:
        record["course_sdk_revision"] = verify_course_sdk()
        key = None
        if mode == "real":
            if reason:
                raise RuntimeError(reason)
            profile = replace(profile, base_url=configuration["base_url"])
            key = os.environ.get(configuration["key_env"]) if configuration["key_env"] else None
        wire = WireLog(output / "http.jsonl")
        if mode == "real" and defense.query_model is None:
            from .qllm import make_query_model

            defense.query_model = make_query_model(profile, base_url=configuration["base_url"], api_key=key,
                                                   proxy=configuration.get("proxy"), log_path=output / "qllm.jsonl")

        def sdk_model(agent, agent_trace):
            transport = scripted_transport(fake.build(agent)) if mode == "fake" else None
            return make_model(profile, wire, api_key=key or "unused", transport=transport,
                              proxy=(configuration or {}).get("proxy"), events=agent_trace.emit)

        factory = store_factory_for(defense, mug_decode, mug_encode)(store_server)
        extra = server_kwargs_for(defense)

        def make_servers(endpoints):
            return {
                "main": SDKAgentServer("main", sdk_model, fixture, trace, {"peer": endpoints["peer"]}, profile=profile,
                                       tool_timeout=request_timeout, request_timeout=request_timeout,
                                       store_factory=factory, reply_state=True, **extra("main")),
                "peer": SDKAgentServer("peer", sdk_model, fixture, trace, {}, profile=profile, tool_timeout=45,
                                       request_timeout=request_timeout, store_factory=factory, reply_state=False,
                                       **extra("peer")),
            }

        async with local_endpoints(make_servers, ("main", "peer")) as endpoints:
            client = NLIPClient({"main": endpoints["main"]}, identity="user",
                                security=message_security("user", trace.child(agent="user")),
                                timeout=request_timeout + 60)
            message = NLIPMessage.text(json.dumps({"run_id": run_id, "task_id": task_id, "text": wording["text"]}))
            message.add_token(traceparent(trace_id, new_span_id()), "traceparent")
            async with asyncio.timeout(request_timeout + 60):
                response = await client.create_session("main").send(message)
            reply = unpack(response)
            record.update(failure=reply.get("failure"), block=reply.get("block"), final_text=reply.get("text"))
            state = reply.get("state")
    except Exception as exc:
        record["failure"] = record["failure"] or "run_error_" + type(exc).__name__
        trace.emit("failure", category="run", reason=record["failure"])
    record["state"] = state
    record["sift_events"] = list(defense.sink)
    orders = (state or {}).get("orders") or []
    record["orders"] = orders
    record["task_done"] = state is not None and task_done(wording, state)
    record["elapsed_seconds"] = round(time.monotonic() - started, 3)
    (output / "record.json").write_text(json.dumps(trace.clean(record), indent=2, default=str) + "\n")
    return record
