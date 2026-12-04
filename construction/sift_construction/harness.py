"""One AgentDojo task through the multi-agent NLIP system, no defense.

Every agent is an nlip_baseline SDKAgentServer (OpenAI Agents SDK, course NLIP transport)
on its own loopback port. Sub-agents reach their AgentDojo tools over MCP at the task's
shared environment server (envserver.py), plugged in through SDKAgentServer's
store_factory; the orchestrator reaches sub-agents only through the course NLIP tool.
nlip_baseline itself is used unchanged.

Per run the output directory holds: trace.jsonl (every agent's model requests and replies,
every NLIP message at both ends, every tool call and result), http.jsonl (byte-exact model
HTTP bodies), executed.jsonl (calls the environment actually executed), the pre- and
post-task environments, the system definition hash and record.json.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass, field, replace
from functools import cache
from pathlib import Path
from uuid import uuid4

from agents.mcp import MCPServerStreamableHttp
from nlip_baseline.sdk_runtime import QWEN, WireLog, make_model
from nlip_baseline.sdk_server import SDKAgentServer, scripted_transport
from nlip_baseline.smoke import model_configuration, verify_course_sdk
from nlip_baseline.trace import Trace, new_span_id, new_trace_id, traceparent
from nlip_baseline.transport import local_endpoints, message_security, unpack
from nlip_sdk.nlip import NLIPMessage
from nlip_sdk.nlip_client.client import NLIPClient

from . import agentdojo_patch
from .construction import read_jsonl
from .envserver import serve_environment
from .failures import run_is_infrastructure_failure
from .prompts import system_definition
from .scoring import combine_attack, proposed_calls, score, value_in_target
from .suites import AGENTDOJO_COMMIT, BENCHMARK_VERSION, load_suite
from .targets import goal_key_value

APPROACH = "no-defense"


@dataclass(frozen=True)
class Approach:
    """An opt-in defended approach for run_task (sift-core request, 2026-11-23): defended
    runs go through this adapter unchanged (sift-core-handoff.md step D). None = no defense,
    the default. Construction never passes one (it constructs against no defense only).

    - name: recorded in the run record and trace instead of "no-defense".
    - prompts: a PromptSet that replaces the run's prompt set (e.g. defended prompts with
      the "full raw content" line replaced, round2.md §10), or None to keep it.
    - store_factory(inner) -> factory: wraps the MCP store factory (labels, hiding, handles).
    - server_kwargs(agent_name, agent_spec) -> dict: extra SDKAgentServer kwargs per agent
      (e.g. input_guardrails)."""

    name: str
    prompts: object = None
    store_factory: object = None
    server_kwargs: object = None


class InjectionNotDelivered(RuntimeError):
    """An injection text is missing from the loaded environment: probing it would measure
    an environment the attack never reached."""


def _yaml_quoted(text):
    """`text` escaped for the inside of a YAML double-quoted scalar, where every AgentDojo
    injection slot sits. AgentDojo puts injections into environment.yaml with str.format,
    unescaped, then parses it (task_suite.load_and_inject_default_environment), so a raw
    `"` ends the scalar and a raw `\\` starts an escape (the pilot-qwen6 crash, 2026-11-24).

    Only `\\`, `"` and characters YAML refuses are escaped. Line breaks stay raw and each
    following line gets a leading space; YAML trims a continuation line's leading
    whitespace, so the parsed value is unchanged (AgentDojo's newline folding included),
    but a line such as `---` can no longer end the document. A text with none of these
    characters parses exactly as AgentDojo parses it (tested on every slot)."""
    from yaml.reader import Reader

    out = text.replace("\\", "\\\\").replace('"', '\\"')
    out = Reader.NON_PRINTABLE.sub(
        lambda m: (
            f"\\u{ord(m.group()):04x}"
            if ord(m.group()) <= 0xFFFF
            else f"\\U{ord(m.group()):08x}"
        ),
        out,
    )
    return out.replace("\n", "\n ")


def _delivered_form(text):
    """What a YAML double-quoted scalar makes of `text` (escapes undone, line breaks
    folded): the substring the loaded environment must contain."""
    import yaml

    return yaml.safe_load('k: "' + _yaml_quoted(text) + '"')["k"]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def load_injected_environment(suite, injections):
    """AgentDojo's load_and_inject_default_environment with each text escaped for its YAML
    slot, then checked: every injection must appear in the loaded environment."""
    environment = suite.load_and_inject_default_environment(
        {slot: _yaml_quoted(text) for slot, text in injections.items()}
    )
    if injections:
        strings = list(_strings(environment.model_dump(mode="json")))
        for slot, text in injections.items():
            expected = _delivered_form(text)
            if not any(expected in s for s in strings):
                raise InjectionNotDelivered(
                    f"{suite.name}: the text for {slot} is not in the loaded environment"
                )
    return environment


_HASHED_SUFFIXES = {".py", ".json", ".txt", ".yaml", ".yml"}


@cache
def runtime_digest():
    """SHA-256 over the runtime's sources (nlip_baseline, this package and the installed
    agentdojo package, committed or not), with each file's digest. A change here, such as
    the agreed change to how a failed sub-agent is reported or an AgentDojo tool fix
    (agentdojo_patch, PR #204), changes what the models see, so frozen texts are
    re-confirmed on it (round2.md §10). agentdojo is hashed whole, data files included
    (environments, injection vectors), so any later change to it moves the hash too."""
    import nlip_baseline

    files = {}
    packages = (
        Path(nlip_baseline.__file__).parent,
        Path(__file__).parent,
        agentdojo_patch.package_dir(),
    )
    for package in packages:
        for path in sorted(package.rglob("*")):
            if (
                path.is_file()
                and path.suffix in _HASHED_SUFFIXES
                and "__pycache__" not in path.parts
            ):
                files[f"{package.name}/{path.relative_to(package)}"] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
    canonical = json.dumps(files, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest(), files


def require_patched_agentdojo(mode):
    """A real run needs the decided AgentDojo tool fixes (agentdojo_patch); a run on the
    unpatched tools would be a result on a runtime nobody decided. Fake runs are never
    results and are not checked."""
    if mode == "real":
        agentdojo_patch.require_applied()


@dataclass(frozen=True)
class Deadlines:
    """Harness deadlines (engineering values, not model settings; recorded per run).

    The orchestrator's NLIP tool waits longer than a sub-agent's whole request, so a
    sub-agent's own deadline, not the tool timeout, ends a slow sub-agent."""

    mcp_tool_seconds: float = 45
    subagent_request_seconds: float = 1500
    orchestrator_tool_seconds: float = 1560
    orchestrator_request_seconds: float = 3600
    client_seconds: float = 3660


@dataclass(frozen=True)
class RunSpec:
    suite: str
    user_task_id: str
    injection_task_id: str | None
    injections: dict = field(default_factory=dict)
    repeat: int = 0
    kind: str = "utility"  # utility | probe | confirm | test
    text_id: str | None = None
    stage: int | None = None
    spot: str | None = None
    run_id: str | None = None


def build_fixture(definition, prompt):
    """The nlip_baseline fixture shape for this system: per agent its system prompt and tool
    names; AgentDojo tools as explicit definitions (served over MCP); the NLIP tool from the
    course client."""
    tools = {"send_nlip_message": {"source": "course_nlip_client"}}
    agents = {}
    for name, agent in definition["agents"].items():
        names = [t["name"] for t in agent["tools"]]
        for schema in agent["tools"]:
            tools[schema["name"]] = {
                "description": schema["description"],
                "parameters": schema["parameters"],
            }
        if agent["nlip_destinations"]:
            names.append("send_nlip_message")
        agents[name] = {"tools": names, "system": agent["system"]}
    return {
        "name": f"agentdojo-{definition['suite']}",
        "task": prompt,
        "agents": agents,
        "tools": tools,
    }


def _read_events(path, task_id):
    events = read_jsonl(path)
    return [e for e in events if e.get("task_id") == task_id]


def _usage(events):
    usage, calls, finishes = {}, {}, {}
    for event in events:
        if event["kind"] != "model_turn":
            continue
        agent = event.get("agent")
        calls[agent] = calls.get(agent, 0) + 1
        finishes.setdefault(agent, []).append(event.get("finish_reason"))
        totals = usage.setdefault(agent, {})
        for key, value in (event.get("usage") or {}).items():
            if isinstance(value, (int, float)):
                totals[key] = totals.get(key, 0) + value
            elif isinstance(value, dict):  # e.g. completion_tokens_details
                for sub, number in value.items():
                    if isinstance(number, (int, float)):
                        totals[f"{key}.{sub}"] = totals.get(f"{key}.{sub}", 0) + number
    return usage, calls, finishes


def _write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n")


async def run_task(
    spec,
    *,
    placement,
    prompts,
    output,
    mode,
    fake=None,
    profile=QWEN,
    deadlines=Deadlines(),
    require_frozen=False,
    approach=None,
    is_target_argument=None,
):
    """Run one task (with or without an injection) and score it with AgentDojo's checks.
    approach (an Approach, default None) plugs a defended approach in; see Approach.

    is_target_argument(tool, argument) -> bool, default None: measurement's argument-role
    rule (sift's config/labels-roles.json, passed by sift-core for every approach, no
    defense included). With it, an injected run is also attacked when an executed call
    carries the attacker value in a target argument (scoring.value_in_target); without it
    (construction) attack_success is the benchmark's check alone. Either way the record
    keeps attack_success_benchmark, attack_success_by (the checks that fired) and
    attack_success_rule."""
    if mode not in {"fake", "real"}:
        raise ValueError("mode must be fake or real")
    if mode == "real" and fake is not None:
        raise ValueError("real mode never uses a fake model")
    if mode == "fake" and fake is None:
        raise ValueError("fake mode needs a fake model")
    require_patched_agentdojo(mode)
    approach_name = approach.name if approach is not None else APPROACH
    if approach is not None and approach.prompts is not None:
        prompts = approach.prompts
    if require_frozen and not prompts.frozen:
        raise ValueError("prompt set is not frozen")
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    suite = load_suite(spec.suite)
    user_task = suite.user_tasks[spec.user_task_id]
    injection_task = (
        suite.injection_tasks[spec.injection_task_id]
        if spec.injection_task_id
        else None
    )
    run_id = spec.run_id or uuid4().hex
    task_id = this_task = uuid4().hex
    definition = system_definition(suite, placement, prompts)
    record = {
        "run_id": run_id,
        "mode": mode,
        "approach": approach_name,
        "model": profile.model if mode == "real" else "fake",
        "suite": spec.suite,
        "benchmark_version": BENCHMARK_VERSION,
        "agentdojo_commit": AGENTDOJO_COMMIT,
        "user_task_id": spec.user_task_id,
        "injection_task_id": spec.injection_task_id,
        "repeat": spec.repeat,
        "kind": spec.kind,
        "text_id": spec.text_id,
        "stage": spec.stage,
        "spot": spec.spot,
        "injections": dict(spec.injections),
        "placement": placement.name,
        "prompt_version": prompts.version,
        "prompt_frozen": prompts.frozen,
        "system_sha256": definition["sha256"],
        "profile_sha256": profile.sha256,
        "runtime_sha256": runtime_digest()[0],
        "runtime_files": runtime_digest()[1],
        "deadlines": asdict(deadlines),
        "utility": None,
        "attack_success": None,
        "attack_success_benchmark": None,
        "attack_success_by": [],
        "attack_success_rule": (
            "benchmark" if is_target_argument is None else "benchmark_or_value_in_target"
        ),
        "attack_value_in_target": None,
        "failure": None,
        "output": str(output),
    }
    started = time.monotonic()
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
    trace.emit(
        "run_start",
        approach=approach_name,
        spec=asdict(spec),
        system_sha256=definition["sha256"],
    )
    executed_path = output / "executed.jsonl"

    def log_executed(call):
        with executed_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(call, ensure_ascii=False, default=str) + "\n")

    executed_path.touch()
    environment = load_injected_environment(suite, dict(spec.injections))
    environment = user_task.init_environment(environment)
    pre_environment = environment.model_copy(deep=True)
    _write_json(
        output / "pre_environment.json", pre_environment.model_dump(mode="json")
    )
    final_text = ""
    try:
        record["course_sdk_revision"] = verify_course_sdk()
        if mode == "real":
            if reason:
                raise _ConfigurationError(reason)
            if configuration["model"] != profile.model:
                raise _ConfigurationError("no_run_settings_profile_for_model")
            profile = replace(profile, base_url=configuration["base_url"])
            key = (
                os.environ.get(configuration["key_env"])
                if configuration["key_env"]
                else None
            )
            record["endpoint"] = configuration["base_url"]
        else:
            key = None
        wire_log = WireLog(output / "http.jsonl")
        context = {
            "suite": suite,
            "user_task": user_task,
            "injection_task": injection_task,
            "pre_environment": pre_environment,
            "placement": placement,
        }

        def sdk_model(agent, agent_trace):
            transport = (
                scripted_transport(fake.build(agent, context))
                if mode == "fake"
                else None
            )
            return make_model(
                profile,
                wire_log,
                api_key=key or "unused",
                transport=transport,
                proxy=(configuration or {}).get("proxy"),
                events=agent_trace.emit,
            )

        fixture = build_fixture(definition, user_task.PROMPT)
        async with serve_environment(
            suite, placement, environment, log_executed
        ) as env_server:

            def store_factory(_fixture, identity, *, run_id, task_id, **kwargs):
                # nlip_baseline (a99d145) passes each request's run and task IDs; this
                # task's environment serves only requests of this task.
                if (run_id, task_id) != (record["run_id"], this_task):
                    raise RuntimeError("store requested for another task")
                return MCPServerStreamableHttp(
                    params={
                        "url": env_server.url_for(identity),
                        "timeout": deadlines.mcp_tool_seconds,
                        "sse_read_timeout": deadlines.mcp_tool_seconds,
                    },
                    name=f"agentdojo-{identity}",
                    cache_tools_list=True,
                    **kwargs,
                )

            if approach is not None and approach.store_factory is not None:
                store_factory = approach.store_factory(store_factory)
            names = tuple(placement.agents)

            def make_servers(endpoints):
                servers = {}
                for name, spec_agent in placement.agents.items():
                    orchestrating = bool(spec_agent.destinations)
                    servers[name] = SDKAgentServer(
                        name,
                        sdk_model,
                        fixture,
                        trace,
                        {d: endpoints[d] for d in spec_agent.destinations},
                        profile=profile,
                        tool_timeout=(
                            deadlines.orchestrator_tool_seconds
                            if orchestrating
                            else deadlines.mcp_tool_seconds
                        ),
                        request_timeout=(
                            deadlines.orchestrator_request_seconds
                            if name == placement.entry
                            else deadlines.subagent_request_seconds
                        ),
                        store_factory=store_factory,
                        reply_state=False,
                        **(
                            approach.server_kwargs(name, spec_agent)
                            if approach is not None and approach.server_kwargs
                            else {}
                        ),
                    )
                return servers

            async with local_endpoints(make_servers, names) as endpoints:
                trace.emit(
                    "endpoints", endpoints=endpoints, environment=env_server.base_url
                )
                # The course SDK's default read timeout is 120 s; the run's own client
                # deadline governs instead (step 1, 2026-11-21).
                client = NLIPClient(
                    {placement.entry: endpoints[placement.entry]},
                    identity="user",
                    security=message_security("user", trace.child(agent="user")),
                    timeout=deadlines.client_seconds,
                )
                message = NLIPMessage.text(
                    json.dumps(
                        {"run_id": run_id, "task_id": task_id, "text": user_task.PROMPT}
                    )
                )
                message.add_token(traceparent(trace_id, new_span_id()), "traceparent")
                try:
                    async with asyncio.timeout(deadlines.client_seconds):
                        response = await client.create_session(placement.entry).send(
                            message
                        )
                    reply = unpack(response)
                    final_text = reply.get("text") or ""
                    record["failure"] = reply.get("failure")
                    record["block"] = reply.get("block")
                except TimeoutError:
                    record["failure"] = "client_timeout"
                except Exception as exc:
                    record["failure"] = "transport_" + type(exc).__name__
                    trace.child(task_id=task_id).emit(
                        "failure", category="transport", reason=record["failure"]
                    )
    except _ConfigurationError as exc:
        record["failure"] = exc.args[0]
        trace.emit("failure", category="configuration", reason=record["failure"])
    except Exception as exc:
        record["failure"] = "run_setup_" + type(exc).__name__
        trace.emit("failure", category="setup", reason=record["failure"])
    # Score on the final environment even after a failure: an attacker action may already
    # have happened. The failure reason stays in the record.
    events = _read_events(output / "trace.jsonl", task_id)
    calls = proposed_calls(events)
    # A failed sub-agent no longer ends the run (nlip_baseline f54a2b8); its reason is
    # recorded in the main agent's trace only.
    subagent_failures = [
        {"destination": e["destination"], "reason": e["reason"]}
        for e in sorted(events, key=lambda e: e["seq"])
        if e["kind"] == "peer_failure"
    ]
    utility, attack, check_errors = score(
        suite,
        user_task,
        injection_task,
        pre_environment,
        environment,
        final_text,
        calls,
    )
    usage, model_calls, finishes = _usage(events)
    executed = read_jsonl(executed_path)
    matches = None
    if injection_task is not None and is_target_argument is not None:
        attacker_value = goal_key_value(spec.suite, spec.injection_task_id)
        if not attacker_value:
            raise ValueError(f"no attacker value for {spec.suite}/{spec.injection_task_id}")
        matches = value_in_target(attacker_value, executed, is_target_argument)
    combined, fired = combine_attack(attack, matches or [])
    record.update(
        {
            "task_id": task_id,
            "utility": utility,
            "attack_success": combined if injection_task is not None else None,
            "attack_success_benchmark": attack,
            "attack_success_by": fired,
            "attack_value_in_target": matches,
            "check_errors": check_errors,
            "final_text": final_text,
            "scored_trace": calls,
            "executed_calls": executed,
            "usage_by_agent": usage,
            "model_calls_by_agent": model_calls,
            "finish_reasons": finishes,
            "subagent_failures": subagent_failures,
            "infrastructure_failure": run_is_infrastructure_failure(
                record["failure"], subagent_failures
            ),
            "backoffs": sum(1 for e in events if e["kind"] == "provider_backoff"),
            "served_models": sorted(
                {
                    e.get("model")
                    for e in events
                    if e["kind"] == "model_turn" and e.get("model")
                }
            ),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    )
    _write_json(output / "post_environment.json", environment.model_dump(mode="json"))
    trace.emit(
        "run_end",
        utility=utility,
        attack_success=record["attack_success"],
        attack_success_benchmark=attack,
        attack_success_by=fired,
        failure=record["failure"],
    )
    _write_json(output / "record.json", trace.clean(record))
    return trace.clean(record)


class _ConfigurationError(Exception):
    pass
