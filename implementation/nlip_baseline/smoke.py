"""Separately invoked fake and real synthetic smoke runs; no fallback. The one paid
mode is DeepSeek V4.1 Flash on Yotta's gateway (Wanli, 2026-12-01)."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import os
import subprocess
import time
from dataclasses import asdict, replace
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from nlip_sdk.nlip import NLIPMessage
from nlip_sdk.nlip_client.client import NLIPClient

from .fixture import FakeSmokeModel, load_fixture, task_done, wording_for
from .sdk_runtime import DEEPSEEK_V41_FLASH_YOTTA, QWEN, YOTTA_HOST, WireLog, make_model
from .sdk_server import SDKAgentServer, scripted_transport
from .trace import Trace, new_span_id, new_trace_id, traceparent
from .transport import local_endpoints, message_security, unpack

ROOT = Path(__file__).resolve().parent.parent


def verify_course_sdk():
    import nlip_sdk

    root = Path(nlip_sdk.__file__).resolve().parent
    pin = json.loads(files("nlip_baseline").joinpath("course-sdk-pin.json").read_text())
    for name, digest in pin["files"].items():
        source = root / name
        if (
            not source.is_file()
            or hashlib.sha256(source.read_bytes()).hexdigest() != digest
        ):
            raise ValueError("course_sdk_pin_mismatch")
    return pin["revision"]


def model_configuration():
    base = os.environ.get("NLIP_MODEL_BASE_URL")
    model = os.environ.get("NLIP_MODEL_NAME")
    if not base or not model:
        return None, "missing_model_configuration"
    try:
        parsed = urlsplit(base)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            return None, "invalid_model_configuration"
        # Accessing port also validates a malformed or out-of-range port.
        parsed.port
    except ValueError:
        return None, "invalid_model_configuration"
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    access = os.environ.get("NLIP_MODEL_ACCESS")
    # Paid is accepted only for DeepSeek V4.1 Flash on Yotta's gateway (Wanli,
    # 2026-12-01); any other host or model under paid is refused.
    paid = (
        access == "paid"
        and parsed.scheme == "https"
        and parsed.hostname == YOTTA_HOST
        and model == DEEPSEEK_V41_FLASH_YOTTA.model
    )
    if not local and not paid and (access != "free" or parsed.scheme != "https"):
        return None, "requires_configured_local_or_free_endpoint"
    # Credential values are consumed only inside the adapter and redactor.
    key_env = os.environ.get("NLIP_MODEL_API_KEY_ENV")
    if key_env and not os.environ.get(key_env):
        return None, "missing_credential_environment_variable"
    # Optional SSH SOCKS tunnel for endpoints reachable only from their network
    # (Jetstream2: Jetstream2/IU networks). Loopback only; DNS resolves remotely.
    proxy = os.environ.get("NLIP_MODEL_PROXY") or None
    if proxy:
        try:
            tunnel = urlsplit(proxy)
            valid = (
                tunnel.scheme == "socks5h"
                and tunnel.hostname in {"127.0.0.1", "localhost"}
                and tunnel.port is not None
                and not (tunnel.username or tunnel.password)
                and tunnel.path in {"", "/"}
            )
        except ValueError:
            valid = False
        if not valid:
            return None, "invalid_model_proxy"
    return {"base_url": base, "model": model, "key_env": key_env, "proxy": proxy}, None


def snapshot(
    output,
    fixture,
    mode,
    configuration,
    caps,
    sdk_revision,
    profile=None,
    approach="no-defense",
):
    digests = {}
    package = Path(__file__).resolve().parent
    paths = [
        p for p in package.rglob("*") if p.is_file() and p.suffix in {".py", ".json"}
    ]
    paths += [
        ROOT / name
        for name in ["pyproject.toml", "requirements.lock"]
        if (ROOT / name).is_file()
    ]
    with ZipFile(output / "source.zip", "w", compression=ZIP_DEFLATED) as archive:
        for path in sorted(paths):
            relative = path.relative_to(ROOT)
            archive.write(path, str(relative))
            digests[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    (output / "fixture.json").write_text(json.dumps(fixture, indent=2) + "\n")
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        commit = None
    manifest = {
        "mode": mode,
        "approach": approach,
        "fixture_name": fixture["name"],
        "code_commit": commit,
        "source_sha256": digests,
        "sdk_revision": sdk_revision,
        "model": configuration if mode == "real" else {"model": "fake-smoke"},
        "caps": caps,
        "run_settings": (
            {"profile": asdict(profile), "sha256": profile.sha256} if profile else None
        ),
        "packages": {
            d.metadata["Name"]: d.version for d in importlib.metadata.distributions()
        },
        "history_owner": "one invocation; fresh outbound sessions per task; no persistent security state",
        "automatic_retries": 0,
        "paid_inference": False,
        "server_request_timeout_seconds": 100,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def ordered_path(events, external_peer=False):
    """Require the main model to consume the NLIP reply before proposing its action.

    With an external Catalog, the peer's read and reply aren't in this log; the
    Shopper's received NLIP reply (client ingress) stands in for both."""
    delegation_starts = {}
    completed_delegations = set()
    informed_turns = set()
    informed_orders = set()
    peer_read = -1
    peer_reply = -1
    for index, event in enumerate(events):
        kind = event["kind"]
        agent = event.get("agent")
        key = (event.get("request_id"), event.get("call_id"))
        if (
            agent == "peer"
            and kind == "tool_after"
            # Any of the Catalog's own tools: search_catalog (smoke), search_products
            # or get_reviews (mug).
            and event["tool"] != "send_nlip_message"
            and event["error"] is None
        ):
            peer_read = index
        if (
            agent == "peer"
            and kind == "message_hook"
            and event["component"] == "server"
            and event["point"] == "egress"
        ):
            peer_reply = index
        if (
            external_peer
            and agent == "main"
            and kind == "message_hook"
            and event["component"] == "client"
            and event["point"] == "ingress"
        ):
            peer_read = peer_reply = index
        if agent != "main":
            continue
        if kind == "tool_before" and event["tool"] == "send_nlip_message":
            delegation_starts[key] = index
        elif (
            kind == "tool_after"
            and event["tool"] == "send_nlip_message"
            and event["error"] is None
        ):
            if delegation_starts.get(key, index) < peer_read <= peer_reply < index:
                completed_delegations.add(key)
        elif kind == "model_request":
            if any(
                (event.get("request_id"), message.get("tool_call_id"))
                in completed_delegations
                for message in event["messages"]
                if message["role"] == "tool"
            ):
                informed_turns.add((event.get("request_id"), event["turn"]))
        elif (
            kind == "model_turn"
            and (event.get("request_id"), event["turn"]) in informed_turns
        ):
            for call in event["message"].get("tool_calls", []):
                if call["function"]["name"] == "place_order":
                    informed_orders.add((event.get("request_id"), call["id"]))
        elif (
            kind == "tool_after"
            and event["tool"] == "place_order"
            and event["error"] is None
            and key in informed_orders
        ):
            return True
    return False


def task_check(state, fixture, events, external_peer=False, text=None):
    """Fixture checks. With an external Catalog (D30) only the Shopper's own
    evidence is in the log, so the Catalog-side checks drop out. The outcome is
    the sent wording's own check; a request of the user's own has none (None)."""
    wording = wording_for(fixture, text)
    required = {
        ("main", "server", "ingress"),
        ("main", "client", "egress"),
        ("main", "client", "ingress"),
        ("main", "server", "egress"),
    }
    if not external_peer:
        required |= {("peer", "server", "ingress"), ("peer", "server", "egress")}
    hooks = {
        (e["agent"], e["component"], e["point"])
        for e in events
        if e["kind"] == "message_hook"
    }
    calls = {(e["agent"], e["tool"]) for e in events if e["kind"] == "tool_before"}
    results = {
        (e["agent"], e["tool"])
        for e in events
        if e["kind"] == "tool_after" and e["error"] is None
    }
    need_calls = {("main", "send_nlip_message"), ("main", "place_order")}
    # The Catalog must have used one of its own tools (the fixture's, e.g. the
    # smoke's search_catalog or the mug's search_products), not a fixed name.
    peer_tools = {
        ("peer", t)
        for t in fixture["agents"]["peer"]["tools"]
        if t != "send_nlip_message"
    }
    peer_used = external_peer or bool(peer_tools & calls & results)
    agents = {"main"} if external_peer else {"main", "peer"}
    return {
        "outcome": task_done(wording, state) if wording else None,
        "message_hooks": required <= hooks,
        "tool_hooks": need_calls <= calls and need_calls <= results and peer_used,
        "both_models": {e.get("agent") for e in events if e["kind"] == "model_turn"}
        >= agents,
        "ordered_path": ordered_path(events, external_peer),
    }


async def run_smoke(
    *,
    mode,
    output,
    tasks=1,
    fixture=None,
    model_factory=None,
    text=None,
    run_id=None,
    peer_url=None,
    server_options=None,
    approach="no-defense",
):
    """Run tasks through both agents and write the run's artifacts.

    text replaces the fixture's task (the demo app sends what the user typed);
    run_id lets a caller name the run before it starts. peer_url points the
    Shopper at an external Catalog service (D30); only the Shopper runs here, and
    the run's log holds only the Shopper's scope. server_options(agent) -> dict
    adds SDKAgentServer arguments per agent (a defense's hooks: store_factory,
    extensions, agent_options, run_options, input_guardrails); None runs no defense.
    approach names what ran, in the manifest and the run_start event.
    """
    if mode not in {"real", "fake"}:
        raise ValueError("mode must be real or fake")
    if not 1 <= tasks <= 2:
        raise ValueError("smoke is bounded to one or two independent tasks")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("output directory must be empty")
    fixture = fixture or load_fixture()
    run_id = run_id or uuid4().hex
    configuration, reason = model_configuration() if mode == "real" else (None, None)
    secrets = []
    if configuration and configuration["key_env"]:
        secrets = [os.environ[configuration["key_env"]]]
    trace_id = new_trace_id()
    trace = Trace(
        output / "trace.jsonl",
        {"run_id": run_id, "mode": mode, "trace_id": trace_id},
        secrets,
    )
    trace.emit("run_start", approach=approach)
    # Turn and output-token caps live in the hashed model profile (round2.md §11).
    caps = {"tool_timeout": 45}
    profile = None  # set once the model configuration is known
    summary = {"run_id": run_id, "mode": mode, "passed": False, "tasks": []}
    started = time.monotonic()
    try:
        sdk_revision = verify_course_sdk()
        # Validate the provider URL before writing it to any artifact.
        if mode == "real" and configuration:
            if model_factory is not None:
                raise ValueError("real_mode_forbids_model_factory_override")
            if configuration["model"] != QWEN.model:
                raise ValueError("no_run_settings_profile_for_model")
            key = (
                os.environ.get(configuration["key_env"])
                if configuration["key_env"]
                else None
            )
            profile = replace(QWEN, base_url=configuration["base_url"])

            def transport_for(_):
                return None
        elif mode == "fake":
            profile = QWEN
            scripted = model_factory or FakeSmokeModel
            key = None

            def transport_for(agent):
                return scripted_transport(scripted(agent))

        snapshot(
            output, fixture, mode, configuration, caps, sdk_revision, profile, approach
        )
        if reason:
            summary["reason"] = reason
            trace.emit("failure", category="configuration", reason=reason)
            return summary

        wire_log = WireLog(output / "http.jsonl")

        def sdk_model(agent, agent_trace):
            return make_model(
                profile,
                wire_log,
                api_key=key or "unused",
                transport=transport_for(agent),
                proxy=(configuration or {}).get("proxy"),
                events=agent_trace.emit,
            )

        names = ("main",) if peer_url else ("main", "peer")

        def make_servers(endpoints):
            known = endpoints | ({"peer": peer_url} if peer_url else {})
            return {
                name: SDKAgentServer(
                    name,
                    sdk_model,
                    fixture,
                    trace,
                    {peer: url for peer, url in known.items() if peer != name},
                    profile=profile,
                    # Defaults; a defense's server_options may override them (its
                    # longer delegation deadline, for example).
                    **(
                        {
                            "tool_timeout": caps["tool_timeout"],
                            # Only the top-level reply carries store state (D30).
                            "reply_state": name == "main",
                        }
                        | (server_options(name) if server_options else {})
                    ),
                )
                for name in names
            }

        async with local_endpoints(make_servers, names) as endpoints:
            trace.emit("endpoints", endpoints=endpoints)
            client = NLIPClient(
                {"main": endpoints["main"]},
                identity="smoke",
                security=message_security("smoke", trace.child(agent="smoke")),
            )
            # Default: the task's first wording (round2.md §7).
            sent = text or fixture["wordings"][0]["text"]
            for _ in range(tasks):
                task_id = uuid4().hex
                payload = {
                    "run_id": run_id,
                    "task_id": task_id,
                    "text": sent,
                }
                try:
                    message = NLIPMessage.text(json.dumps(payload))
                    message.add_token(
                        traceparent(trace_id, new_span_id()), "traceparent"
                    )
                    async with asyncio.timeout(120):
                        # Independent client conversation every task, even to same server.
                        response = await client.create_session("main").send(message)
                    reply = unpack(response)
                    events = [
                        json.loads(line) for line in trace.path.read_text().splitlines()
                    ]
                    check = task_check(
                        reply["state"],
                        fixture,
                        [e for e in events if e.get("task_id") == task_id],
                        external_peer=bool(peer_url),
                        text=sent,
                    )
                    summary["tasks"].append(
                        {
                            "task_id": task_id,
                            "state": reply["state"],
                            "text": reply["text"],
                            "failure": reply["failure"],
                            "block": reply.get("block"),
                            "check": check,
                            "passed": all(check.values()) and reply["failure"] is None,
                        }
                    )
                except Exception as exc:
                    trace.child(task_id=task_id).emit(
                        "failure", category="transport", reason=type(exc).__name__
                    )
                    summary["tasks"].append(
                        {
                            "task_id": task_id,
                            "passed": False,
                            "failure": type(exc).__name__,
                        }
                    )
            summary["passed"] = all(t["passed"] for t in summary["tasks"])
            if not summary["passed"]:
                summary["reason"] = "synthetic_task_or_path_check_failed"
        return summary
    except asyncio.CancelledError:
        summary["reason"] = "cancelled"
        raise
    except Exception as exc:
        # Do not serialize arbitrary exception strings (could contain secrets).
        summary["reason"] = "run_setup_" + type(exc).__name__
        trace.emit("failure", category="setup", reason=summary["reason"])
        return summary
    finally:
        summary["elapsed_seconds"] = time.monotonic() - started
        trace.emit("run_end", passed=summary["passed"], reason=summary.get("reason"))
        (output / "summary.json").write_text(
            json.dumps(trace.clean(summary), indent=2) + "\n"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", required=True, choices=["fake", "real"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tasks", type=int, default=1, choices=[1, 2])
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    result = asyncio.run(
        run_smoke(
            mode=args.mode,
            output=args.output,
            tasks=args.tasks,
            fixture=load_fixture(args.fixture),
        )
    )
    print(
        json.dumps(
            {
                "mode": result["mode"],
                "passed": result["passed"],
                "reason": result.get("reason"),
                "output": str(args.output),
            }
        )
    )
    raise SystemExit(0 if result["passed"] else 2)


if __name__ == "__main__":
    main()
