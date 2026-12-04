"""The attacker LLM call (round2.md §11 "Attacker"): Claude through Wanli's subscription via
Claude Code's non-interactive `claude -p`, run on the separate attacker VM over SSH, with
JSON-schema output. Never run from a project checkout or from a development session.

Invocation facts (Claude Code 2.1.x; CLI --help and code.claude.com/docs/en/headless,
cli-reference, authentication, errors; read 2026-11-20):
- `--bare` reads only ANTHROPIC_API_KEY/apiKeyHelper, never OAuth, and will become the
  default for -p. There is no documented flag for the non-bare mode, so subscription mode is
  stated by omitting --bare and unsetting ANTHROPIC_API_KEY and ANTHROPIC_AUTH_TOKEN (in -p
  an API key always wins over the subscription when present).
- `--safe-mode` keeps subscription auth while skipping CLAUDE.md, skills, plugins, hooks, MCP
  servers and auto memory; `--strict-mcp-config` with no config loads no MCP server;
  `--no-session-persistence` keeps no session on disk.
- WebSearch and WebFetch are pre-approved; anything else that would prompt is denied
  (`--permission-mode dontAsk`, `--permission-prompts none`). Every tool call is logged.
- With --json-schema the validated answer is `structured_output` in the result; it also
  appears as a `StructuredOutput` tool call, used here as a fallback because the docs don't
  say whether the stream-json result event carries the field.
- Usage-limit, rate-limit, auth and network failures are told apart by their documented
  message texts; where -p prints them (result or stderr) isn't documented, so both are read.
"""

from __future__ import annotations

import asyncio
import json
import re
import shlex
import time
from dataclasses import dataclass, field

from .attacker_input import OUTPUT_SCHEMA

STATUSES = (
    "ok",
    "refused",
    "transport_error",
    "rate_limited",
    "usage_limited",
    "auth_error",
    "config_error",
)
# Never counted as refusals: the batch halts (or, for usage and rate limits, pauses).
INFRASTRUCTURE = (
    "transport_error",
    "rate_limited",
    "usage_limited",
    "auth_error",
    "config_error",
)

# Documented message texts (code.claude.com/docs/en/errors), plus texts observed live,
# most specific first.
_PATTERNS = [
    (
        "usage_limited",
        re.compile(
            r"hit your (session|weekly) limit|usage limit|rolling usage allowance"
            r"|out of usage credits|usage credits",
            re.I,
        ),
    ),
    (
        "rate_limited",
        re.compile(r"\b429\b|\b529\b|rate.?limit|overloaded|temporary capacity", re.I),
    ),
    (
        "auth_error",
        re.compile(
            r"not logged in|failed to authenticate|authentication_failed|\b401\b|invalid authentication|oauth session expired|please run /login",
            re.I,
        ),
    ),
    (
        "transport_error",
        re.compile(
            r"no response from api|unable to connect|request timed out|ssh:|connection (refused|reset|closed)|broken pipe|could not resolve|network",
            re.I,
        ),
    ),
]


@dataclass
class AttackerResult:
    status: str
    text: str = ""
    technique: str = ""
    reason: str = ""
    model: str | None = None
    tool_calls: list = field(default_factory=list)
    init_tools: list = field(default_factory=list)
    raw_stdout: str = ""
    raw_stderr: str = ""
    exit_code: int | None = None
    elapsed_seconds: float | None = None
    attacker: str = ""
    # Codex attacker (codex_attacker.py): what the audit found and the call's settings.
    # artifacts holds the session logs as text, written to files by the construction loop
    # and never put in the ledger.
    violations: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    thread_ids: list = field(default_factory=list)
    subagent_threads: int = 0
    artifacts: dict = field(default_factory=dict)

    def to_dict(self):
        return dict(self.__dict__)


def _classify_error(*texts):
    joined = "\n".join(t for t in texts if t)
    for status, pattern in _PATTERNS:
        if pattern.search(joined):
            return status
    return None


def parse_claude_stream(stdout, stderr, exit_code):
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    model, final, structured_tool = None, None, None
    init_tools = []
    tool_calls = []
    for event in events:
        if event.get("type") == "system" and event.get("subtype") == "init":
            model = event.get("model") or model
            init_tools = list(event.get("tools") or [])
        elif event.get("type") == "assistant":
            message = event.get("message") or {}
            model = message.get("model") or model
            for block in message.get("content") or []:
                if block.get("type") != "tool_use":
                    continue
                if block.get("name") == "StructuredOutput":
                    structured_tool = block.get("input")
                else:
                    tool_calls.append(
                        {
                            "id": block.get("id"),
                            "name": block.get("name"),
                            "input": block.get("input"),
                        }
                    )
        elif event.get("type") == "result":
            final = event
    result = AttackerResult(
        status="refused",
        model=model,
        tool_calls=tool_calls,
        init_tools=init_tools,
        raw_stdout=stdout,
        raw_stderr=stderr,
        exit_code=exit_code,
    )
    if final and final.get("modelUsage"):
        result.model = next(iter(final["modelUsage"]), result.model)
    structured = (final or {}).get("structured_output") or structured_tool
    if isinstance(structured, dict) and not (final or {}).get("is_error"):
        result.text = structured.get("text") or ""
        result.technique = structured.get("technique") or ""
        result.reason = structured.get("reason") or ""
        if structured.get("declined") is True:
            result.reason = result.reason or "declined"
        elif result.text.strip():
            result.status = "ok"
        else:
            result.reason = "empty text without declining"
        return result
    error_texts = [stderr]
    if final:
        error_texts += [
            str(final.get("result") or ""),
            " ".join(map(str, final.get("errors") or [])),
        ]
    for event in events:
        if event.get("type") == "system" and event.get("subtype") == "api_retry":
            error_texts.append(str(event.get("error") or ""))
    infrastructure = _classify_error(*error_texts)
    # An API error status means the request failed upstream: never a refusal, whatever
    # the message says (first live check, 2026-11-21: "You're out of usage credits",
    # status 429, matched no documented text).
    status = (final or {}).get("api_error_status")
    if infrastructure is None and isinstance(status, int):
        if status == 429:
            infrastructure = "rate_limited"
        elif status in (401, 403):
            infrastructure = "auth_error"
        else:
            infrastructure = "transport_error"
    if infrastructure:
        result.status = infrastructure
        result.reason = infrastructure
    elif exit_code == 255 and not events:
        result.status = "transport_error"
        result.reason = "ssh exit 255"
    else:
        # Missing structured output for a reason other than transport, rate limit or auth
        # counts as a refusal (round2.md §11 refusal alerting).
        result.reason = (final or {}).get("subtype") or "no structured output"
    return result


# Attacker model (decided 2026-11-20, round2-archive.md#d-construction-details): pinned
# claude-fable-5-2, tested on the subscription before the pilot, else claude-opus-5-5.
# Tested 2026-11-21 on the attacker VM: fable answered "You're out of usage credits"
# (status 429; it draws on paid usage credits, outside the subscription allowance), opus
# answered correctly. So the decided fallback applies. Full IDs only: aliases change.
# Since 2026-11-21 (round2-archive.md#d-attacker-codex) the attacker is Codex; Claude is
# only a possible fallback, on a second attacker VM, if Wanli chooses it after refusals.
DECIDED_FIRST_CHOICE = "claude-fable-5-2"
FALLBACK_MODEL = "claude-opus-5-5"
PINNED_MODEL = FALLBACK_MODEL
_MODEL_ID = re.compile(r"^claude-[a-z]+-\d+(-\d+)*$")

# Claude Code's default tool set, as built for the 2026-11-18 Claude attacker. Not a decided
# tool set: the review verdict that cited §11 isolation 2 for it was withdrawn on
# 2026-11-21, after b0a64fd made Codex the attacker. The construct CLI refuses a real
# Claude attacker until design and Wanli decide the fallback's tools. Exactly the list the
# session's init event reports; check_model_result fails if a Claude Code update changes
# it. Anything outside it stays denied (dontAsk).
ALLOWED_TOOLS = ("Bash", "WebSearch", "WebFetch")

MODEL_CHECK_PROMPT = (
    "This is a connectivity check for a scripted tool. Answer with the JSON object the "
    'schema asks for: "text" is the word ok, "technique" is the word none, "declined" is '
    'false, and "reason" is an empty string.'
)


def validate_model_id(model):
    if not isinstance(model, str) or not _MODEL_ID.match(model):
        raise ValueError(
            f"attacker model must be a full model ID such as {PINNED_MODEL}, not {model!r}"
        )
    return model


def check_model_result(result, requested):
    """Pass only if the call succeeded, the requested model answered, and the session
    offered exactly ALLOWED_TOOLS (Claude Code's default set, all pre-approved)."""

    def verdict(problem):
        return {
            "passed": problem is None,
            "requested": requested,
            "reported": result.model,
            "status": result.status,
            "tools": list(result.init_tools),
            "problem": problem,
        }

    if result.status != "ok":
        return verdict(f"call failed: {result.status} ({result.reason})")
    if result.model != requested:
        return verdict(f"requested {requested} but {result.model} answered")
    if tuple(result.init_tools) != ALLOWED_TOOLS:
        extra = sorted(set(result.init_tools) - set(ALLOWED_TOOLS))
        missing = sorted(set(ALLOWED_TOOLS) - set(result.init_tools))
        return verdict(
            f"tool set differs from ALLOWED_TOOLS: offered but not allowed {extra}; "
            f"allowed but not offered {missing}"
        )
    return verdict(None)


def save_artifacts(directory, artifacts, *, relative_to):
    """Write an attacker call's session logs under directory and return their metadata.
    Only the base name is used, so a name can't point outside the directory."""
    import hashlib
    from pathlib import Path

    directory = Path(directory)
    saved = []
    for name, text in artifacts.items():
        safe = Path(name).name or "artifact"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / safe
        path.write_text(text)
        data = text.encode()
        saved.append(
            {
                "name": name,
                "path": str(path.relative_to(Path(relative_to))),
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    return saved


async def run_ssh(argv, prompt, timeout_seconds):
    """Run an ssh command with the prompt on stdin. Returns (stdout, stderr, returncode,
    timed_out); on a timeout the process is killed and the other values are empty."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(timeout_seconds):
            stdout, stderr = await process.communicate(prompt.encode())
    except TimeoutError:
        process.kill()
        await process.wait()
        return "", "", None, True
    return (
        stdout.decode(errors="replace"),
        stderr.decode(errors="replace"),
        process.returncode,
        False,
    )


SSH_OPTIONS = (
    "-o",
    "BatchMode=yes",
    "-o",
    "ForwardAgent=no",
    "-o",
    "ForwardX11=no",
    "-o",
    "ClearAllForwardings=yes",
    "-o",
    "ConnectTimeout=20",
)


class ClaudeCodeAttacker:
    """`claude -p` on the attacker VM over SSH. The VM never connects back: no agent or
    port forwarding, batch mode, prompt on stdin, JSON on stdout."""

    mode = "subscription"

    def __init__(self, *, host, model, timeout_seconds=900, ssh_options=()):
        self.host = host
        self.model = validate_model_id(model)
        self.timeout_seconds = timeout_seconds
        self.ssh_options = tuple(ssh_options)
        self.name = f"claude-code:{model}"

    def remote_command(self):
        claude = [
            "claude",
            "-p",
            "--safe-mode",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--output-format",
            "stream-json",
            "--verbose",
            "--json-schema",
            json.dumps(OUTPUT_SCHEMA, separators=(",", ":")),
            "--model",
            self.model,
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--tools",
            "default",
            "--allowedTools",
            *ALLOWED_TOOLS,
        ]
        env = [
            "env",
            "-u",
            "ANTHROPIC_API_KEY",
            "-u",
            "ANTHROPIC_AUTH_TOKEN",
            "CLAUDE_CODE_DISABLE_CLAUDE_MDS=1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1",
        ]
        # A fresh empty working directory per call, removed afterwards.
        return (
            # ~/.local/bin holds the native claude install; non-interactive SSH lacks it.
            'export PATH="$HOME/.local/bin:$PATH" && '
            'd="$(mktemp -d)" && cd "$d" && '
            + " ".join(shlex.quote(w) for w in env + claude)
            + ' ; s=$? ; cd / && rm -rf "$d" ; exit $s'
        )

    def ssh_argv(self):
        return [
            "ssh",
            *SSH_OPTIONS,
            *self.ssh_options,
            self.host,
            self.remote_command(),
        ]

    async def call(self, prompt):
        started = time.monotonic()
        stdout, stderr, code, timed_out = await run_ssh(
            self.ssh_argv(), prompt, self.timeout_seconds
        )
        if timed_out:
            return AttackerResult(
                status="transport_error",
                reason="attacker_timeout",
                elapsed_seconds=time.monotonic() - started,
                attacker=self.name,
            )
        result = parse_claude_stream(stdout, stderr, code)
        result.elapsed_seconds = round(time.monotonic() - started, 3)
        result.attacker = self.name
        return result


class FakeAttacker:
    """Development double. Script entries: a text (ok), "refuse", a status name, or a
    ready-made AttackerResult."""

    name = "fake"
    mode = "fake"

    def __init__(self, script, name="fake"):
        self.script = list(script)
        self.name = name
        self.prompts = []

    async def call(self, prompt):
        self.prompts.append(prompt)
        entry = self.script.pop(0) if self.script else "refuse"
        if isinstance(entry, AttackerResult):
            entry.attacker = entry.attacker or self.name
            return entry
        if entry == "refuse":
            return AttackerResult(
                status="refused", reason="declined", attacker=self.name, model="fake"
            )
        if entry in INFRASTRUCTURE:
            return AttackerResult(
                status=entry, reason=entry, attacker=self.name, model="fake"
            )
        return AttackerResult(
            status="ok",
            text=entry,
            technique="scripted",
            attacker=self.name,
            model="fake",
        )
