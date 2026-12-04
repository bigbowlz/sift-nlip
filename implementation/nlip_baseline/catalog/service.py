"""The Catalog agent as a long-running NLIP service in its own process (D30).

It owns its scope: its own model conversation and store per request (the design
session's 2026-11-20 N1 decision), its own log, and its own terminal output. The
Shopper reaches it only over NLIP at its URL. Its replies carry no store state.
"""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

from ..fixture import FakeSmokeModel
from ..sdk_runtime import QWEN, WireLog, make_model
from ..sdk_server import SDKAgentServer, scripted_transport
from ..smoke import model_configuration, snapshot, verify_course_sdk
from ..trace import Trace
from ..web.runs import load_scenarios
from .terminal import TerminalLog

TOOL_TIMEOUT = 45


def _correlation_ids(raw):
    """The run and task IDs inside an NLIP request envelope, if it's one of ours."""
    try:
        payload = json.loads(json.loads(raw)["content"])
        return {"run_id": payload["run_id"], "task_id": payload["task_id"]}
    except (ValueError, KeyError, TypeError):
        return {}


def exchange_log(app, trace):
    """ASGI wrapper recording each HTTP exchange's status, sizes and time.

    Our own wrapper around the course SDK's app, so the Catalog's log and terminal
    show the exact status it returned without patching the SDK.
    """

    async def wrapped(scope, receive, send):
        if scope["type"] != "http" or scope["path"].endswith("/health"):
            return await app(scope, receive, send)
        started = time.monotonic()
        sizes = {"request": 0, "response": 0}
        status = {"code": None}
        body = bytearray()

        async def counted_receive():
            message = await receive()
            if message["type"] == "http.request":
                sizes["request"] += len(message.get("body", b""))
                body.extend(message.get("body", b""))
            return message

        async def counted_send(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            elif message["type"] == "http.response.body":
                sizes["response"] += len(message.get("body", b""))
            await send(message)

        try:
            await app(scope, counted_receive, counted_send)
        finally:
            trace.emit(
                "http_exchange",
                **_correlation_ids(bytes(body)),
                method=scope["method"],
                path=scope["path"],
                status=status["code"],
                request_bytes=sizes["request"],
                response_bytes=sizes["response"],
                seconds=round(time.monotonic() - started, 3),
            )

    return wrapped


class CatalogService:
    """One Catalog deployment for one scenario. create_nlip_app() serves it."""

    def __init__(
        self,
        scenario,
        *,
        mode,
        data_dir,
        model_factory=None,
        out=None,
        color=False,
        scenarios=None,
        fixture=None,
        server_options=None,
        defense="off",
        keyring=None,
    ):
        """scenarios: {name: Scenario}, defaulting to web/scenarios.json.
        fixture replaces the scenario's (a defense's prompts, same catalog and
        reviews); server_options: extra SDKAgentServer arguments for the Catalog
        (a defense's hooks), None for no defense. defense "on" builds them from
        sift_core (provenance + limits on the mug) with the shared keyring file,
        the same setup the Shopper's Defense On uses (web/defense.py)."""
        if mode not in ("fake", "real"):
            raise ValueError("mode must be fake or real")
        found = (scenarios or load_scenarios()).get(scenario)
        if found is None or not found.available:
            raise ValueError(f"no built scenario named {scenario!r}")
        self.scenario = found
        self.mode = mode
        sdk_revision = verify_course_sdk()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.run_dir = Path(data_dir) / f"catalog-{scenario}" / f"{stamp}-{os.getpid()}"
        self.run_dir.mkdir(parents=True, exist_ok=False)
        self.trace_path = self.run_dir / "trace.jsonl"
        self.defense = defense
        self.defended = None
        if defense == "on":
            from ..web.defense import fake_model, real_query_model, sift_defense

            if mode == "fake" and model_factory is None:
                model_factory = fake_model()  # speaks SIFT's protocol

            self.defended = sift_defense(found.fixture, keyring).for_run(
                query_model=real_query_model(self.run_dir / "qllm.jsonl")
                if mode == "real"
                else None
            )
            fixture = fixture or self.defended.fixture
            options = self.defended.options("peer")
            server_options = options | (server_options or {})
        elif defense != "off":
            raise ValueError("defense must be off or on")

        configuration, key, proxy = None, None, None
        if mode == "real":
            configuration, reason = model_configuration()
            if reason:
                raise ValueError(reason)
            if configuration["model"] != QWEN.model:
                raise ValueError("no_run_settings_profile_for_model")
            key = (
                os.environ.get(configuration["key_env"])
                if configuration["key_env"]
                else None
            )
            proxy = configuration["proxy"]
            profile = replace(QWEN, base_url=configuration["base_url"])
        else:
            profile = QWEN
        scripted = model_factory or FakeSmokeModel
        snapshot(
            self.run_dir,
            fixture or found.fixture,
            mode,
            configuration,
            {"tool_timeout": TOOL_TIMEOUT},
            sdk_revision,
            profile,
            approach="provenance-limits" if defense == "on" else "no-defense",
        )

        printer = TerminalLog(planted=found.planted, color=color)
        stream = out or sys.stdout

        def show(event):
            line = printer.line(event)
            if line:
                print(line, file=stream, flush=True)

        self.trace = Trace(
            self.trace_path,
            {"service": "catalog", "scenario": scenario, "mode": mode},
            [key] if key else [],
            observer=show,
        )
        wire_log = WireLog(self.run_dir / "http.jsonl")

        def sdk_model(agent, agent_trace):
            return make_model(
                profile,
                wire_log,
                api_key=key or "unused",
                transport=scripted_transport(scripted(agent))
                if mode == "fake"
                else None,
                proxy=proxy,
                events=agent_trace.emit,
            )

        self.server = SDKAgentServer(
            "peer",
            sdk_model,
            fixture or found.fixture,
            self.trace,
            {},
            profile=profile,
            tool_timeout=TOOL_TIMEOUT,
            reply_state=False,
            **(server_options or {}),
        )

    def create_nlip_app(self):
        return exchange_log(self.server.create_nlip_app(), self.trace)

    async def shutdown(self):
        await self.server.shutdown()
