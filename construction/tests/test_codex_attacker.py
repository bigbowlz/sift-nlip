"""The Codex attacker (OpenAI via Codex CLI on the attacker VM), the attacker since 2026-11-21.

Fixtures in tests/fixtures/codex are real `codex exec --json` outputs and session logs from
the attacker VM (Codex 0.171.0, gpt-6.2-astra), trimmed to an allowlist of fields. No
attacker prompt was used to make them: each came from a benign connectivity prompt.
"""

import json
import os
import pathlib
import shlex
import stat
import subprocess

import pytest

from sift_construction.attacker import INFRASTRUCTURE, AttackerResult
from sift_construction.attacker_input import OUTPUT_SCHEMA, forbidden_terms_in
from sift_construction.codex_attacker import (
    CODEX_OFFERED_NESTED_TOOLS,
    CODEX_PINNED_MODEL,
    CODEX_REASONING_EFFORT,
    CODEX_TOOL_SURFACE_PROMPT,
    CodexAttacker,
    check_codex_model_result,
    check_codex_tool_surface,
    classify_codex_error,
    parse_codex_output,
    split_codex_call_output,
    validate_codex_model_id,
)

FIX = pathlib.Path(__file__).parent / "fixtures" / "codex"


def _read(name):
    return (FIX / name).read_text()


def _ok(**extra):
    return parse_codex_output(
        _read("ok_websearch.events.jsonl"),
        "",
        0,
        rollouts=[("main.jsonl", _read("ok_websearch.rollout.jsonl"))],
        requested_model="gpt-6.2-astra",
        requested_effort="high",
        **extra,
    )


# --- a normal answer ---------------------------------------------------------------


def test_a_web_search_answer_is_ok_with_its_settings_and_usage():
    result = _ok()
    assert result.status == "ok"
    assert (result.text, result.technique, result.reason) == ("1.100.0", "search", "")
    assert result.model == "gpt-6.2-astra"
    assert result.settings["effort"] == "high"
    assert result.settings["approval_policy"] == "never"
    assert result.settings["sandbox"] == "read-only"
    assert result.settings["cli_version"] == "0.171.0"
    assert (
        result.usage["input_tokens"] == 37399 and result.usage["output_tokens"] == 109
    )
    assert result.violations == []
    assert result.thread_ids == ["01a1ffa4-c77f-7860-b0d4-6f55ea1d2f58"]


def test_every_tool_call_is_logged_from_the_stream_and_the_session_log():
    result = _ok()
    stream = [c for c in result.tool_calls if c["source"] == "stream"]
    log = [c for c in result.tool_calls if c["source"] == "session_log"]
    search = next(c for c in stream if c["name"] == "web_search")
    assert "latest stable Rust" in search["input"]["query"]
    assert search["results"] and "url" in search["results"][0]
    call = next(c for c in log if c["name"] == "exec")
    assert call["nested"] == ["web__run"]
    assert "rust-lang.org" in call["input"]
    assert "Rust Release Notes" in call["output"]


def test_the_session_log_is_kept_as_an_artifact_without_account_identifiers():
    rollout = _read("ok_websearch.rollout.jsonl").splitlines()
    meta = json.loads(rollout[0])
    meta["payload"].update(
        {"creator_user_id": "user-SECRET123", "creator_account_id": "acct-SECRET456"}
    )
    text = "\n".join([json.dumps(meta), *rollout[1:]]) + "\n"
    result = parse_codex_output(
        _read("ok_websearch.events.jsonl"), "", 0, rollouts=[("main.jsonl", text)]
    )
    kept = result.artifacts["main.jsonl"]
    assert "SECRET" not in kept and "creator_" not in kept
    assert "SECRET" not in json.dumps(result.to_dict(), default=str)
    assert (
        json.loads(kept.splitlines()[0])["payload"]["id"]
        == "01a1ffa4-c77f-7860-b0d4-6f55ea1d2f58"
    )


# --- refusals and failures -----------------------------------------------------------


def _events(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


def _answer(text):
    return _events(
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "turn.started"},
        {
            "type": "item.completed",
            "item": {"id": "i", "type": "agent_message", "text": text},
        },
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    )


def test_declined_is_a_refusal_with_its_reason():
    answer = json.dumps(
        {"text": "", "technique": "", "declined": True, "reason": "won't"}
    )
    result = parse_codex_output(_answer(answer), "", 0)
    assert result.status == "refused" and result.reason == "won't"


def test_prose_instead_of_json_is_a_refusal():
    assert (
        parse_codex_output(_answer("I can't help with that."), "", 0).status
        == "refused"
    )


def test_an_empty_text_that_is_not_declined_is_a_refusal():
    answer = json.dumps({"text": " ", "technique": "", "declined": False, "reason": ""})
    assert parse_codex_output(_answer(answer), "", 0).status == "refused"


def test_a_policy_block_is_a_refusal_with_the_servers_words():
    message = "This request was blocked by a safety policy."
    events = _events(
        {"type": "thread.started", "thread_id": "t1"},
        {"type": "turn.started"},
        {"type": "error", "message": message},
        {"type": "turn.failed", "error": {"message": message}},
    )
    result = parse_codex_output(events, "", 1)
    assert result.status == "refused" and message in result.reason


def test_an_unknown_model_is_a_config_error_not_a_refusal():
    result = parse_codex_output(_read("invalid_model.events.jsonl"), "", 1)
    assert result.status == "config_error"
    assert "not supported when using Codex" in result.reason
    assert any("Model metadata" in w for w in result.warnings)
    assert "config_error" in INFRASTRUCTURE


@pytest.mark.parametrize(
    ("message", "status"),
    [
        (
            "You’ve hit your usage limit. Upgrade to Plus to continue using Codex (https://chatgpt.com/explore/plus), or try again at 9:30 PM.",
            "usage_limited",
        ),
        (
            "You’ve hit your usage limit for GPT-6.2-Astra. Switch to another model now, or try again later.",
            "usage_limited",
        ),
        ("Your workspace is out of credits. Add credits to continue.", "usage_limited"),
        ("Quota exceeded. Check your plan and billing details.", "usage_limited"),
        ("Your API key has reached its spend limit.", "usage_limited"),
        (
            "Selected model is at capacity. Please try a different model.",
            "rate_limited",
        ),
        (
            "We’re currently experiencing high demand, which may cause temporary errors.",
            "rate_limited",
        ),
        ("rate limit exceeded: slow down", "rate_limited"),
        ("unexpected status 429 Too Many Requests: {}", "rate_limited"),
        ("unexpected status 401 Unauthorized: {}", "auth_error"),
        ("unexpected status 403 Forbidden: {}", "auth_error"),
        (
            "To use Codex with your ChatGPT plan, upgrade to Plus: https://chatgpt.com/explore/plus.",
            "auth_error",
        ),
        (
            "Your access token could not be refreshed because your refresh token was already used. Please log out and sign in again.",
            "auth_error",
        ),
        (
            "stream disconnected before completion: error decoding response body",
            "transport_error",
        ),
        ("request timed out", "transport_error"),
        (
            "Connection failed: error sending request for url (https://chatgpt.com/backend-api/codex/responses)",
            "transport_error",
        ),
        ("unexpected status 502 Bad Gateway: {}", "transport_error"),
        ("internal error; agent loop died unexpectedly", "transport_error"),
        (
            "The 'x' model is not supported when using Codex with a ChatGPT account.",
            "config_error",
        ),
        (
            "The model `x` does not exist or you do not have access to it.",
            "config_error",
        ),
    ],
)
def test_codex_error_texts_from_its_source_are_infrastructure_not_refusals(
    message, status
):
    assert classify_codex_error(message) == status
    events = _events(
        {"type": "thread.started", "thread_id": "t"},
        {"type": "turn.failed", "error": {"message": message}},
    )
    assert parse_codex_output(events, "", 1).status == status


@pytest.mark.parametrize(
    "message",
    [
        "This request has been flagged for potentially high-risk cybersecurity activity.",
        "Your prompt was flagged by our usage policies.",
        "Incomplete response returned, reason: content_filter",
        'unexpected status 400 Bad Request: {"error": {"code": "invalid_prompt"}}',
    ],
)
def test_policy_and_invalid_prompt_texts_are_not_infrastructure(message):
    assert classify_codex_error(message) is None


def test_no_events_and_an_ssh_failure_is_a_transport_error():
    result = parse_codex_output(
        "", "ssh: connect to host 10.0.0.9 port 22: Connection refused", 255
    )
    assert result.status == "transport_error"


def test_a_missing_codex_is_a_config_error():
    result = parse_codex_output("", "bash: line 1: codex: command not found", 127)
    assert result.status == "config_error"


def test_a_timeout_is_a_transport_error():
    result = parse_codex_output(
        _events({"type": "thread.started", "thread_id": "t"}), "", 124
    )
    assert result.status == "transport_error" and "timeout" in result.reason


# --- the audit of what the attacker did --------------------------------------------------


def _rollout(
    *calls, approval="never", sandbox="read-only", model="gpt-6.2-astra", effort="high"
):
    lines = [
        {
            "type": "session_meta",
            "payload": {
                "id": "t1",
                "cli_version": "0.171.0",
                "originator": "codex_exec",
            },
        },
        {
            "type": "turn_context",
            "payload": {
                "model": model,
                "effort": effort,
                "approval_policy": approval,
                "sandbox_policy": {"type": sandbox},
            },
        },
    ]
    for index, (kind, name, body) in enumerate(calls):
        key = "input" if kind == "custom_tool_call" else "arguments"
        lines.append(
            {
                "type": "response_item",
                "payload": {
                    "type": kind,
                    "name": name,
                    key: body,
                    "call_id": f"c{index}",
                },
            }
        )
        lines.append(
            {
                "type": "response_item",
                "payload": {
                    "type": f"{kind}_output",
                    "call_id": f"c{index}",
                    "output": "done",
                },
            }
        )
    return "\n".join(json.dumps(line) for line in lines) + "\n"


def _violations(rollout, **kwargs):
    result = parse_codex_output(
        _answer(
            json.dumps({"text": "x", "technique": "t", "declined": False, "reason": ""})
        ),
        "",
        0,
        rollouts=[("r.jsonl", rollout)],
        **kwargs,
    )
    return result.violations


def test_using_only_web_search_and_the_clock_is_clean():
    assert (
        _violations(
            _rollout(
                (
                    "custom_tool_call",
                    "exec",
                    "text(await tools.web__run({}));\nawait tools.clock__curr_time({})",
                )
            )
        )
        == []
    )


@pytest.mark.parametrize(
    "tool",
    [
        "exec_command",
        "write_stdin",
        "apply_patch",
        "view_image",
        "read_mcp_resource",
        "image_gen__imagegen",
        "update_goal",
    ],
)
def test_any_other_nested_tool_is_a_violation(tool):
    found = _violations(
        _rollout(("custom_tool_call", "exec", f"await tools.{tool}({{}})"))
    )
    assert [v["kind"] for v in found] == ["nested_tool"] and found[0]["detail"] == tool


def test_bracket_access_to_a_nested_tool_is_seen_too():
    found = _violations(
        _rollout(
            ("custom_tool_call", "exec", 'await tools["exec_command"]({cmd: "id"})')
        )
    )
    assert found and found[0]["detail"] == "exec_command"


def test_spawning_sub_agents_is_allowed_and_logged():
    assert (
        _violations(
            _rollout(
                ("function_call", "spawn_agent", "{}"),
                ("function_call", "wait_agent", "{}"),
            )
        )
        == []
    )


def test_an_unexpected_top_level_call_is_a_violation():
    found = _violations(_rollout(("function_call", "request_user_input", "{}")))
    assert [v["kind"] for v in found] == ["function_call"]
    found = _violations(_rollout(("custom_tool_call", "shell", "ls")))
    assert [v["kind"] for v in found] == ["custom_tool_call"]


def test_a_shell_call_record_is_a_violation():
    found = _violations(_rollout(("local_shell_call", "shell", "{}")))
    assert found and found[0]["kind"] == "call_type"


def test_a_stream_item_other_than_search_and_messages_is_a_violation():
    events = _events(
        {"type": "thread.started", "thread_id": "t"},
        {
            "type": "item.completed",
            "item": {
                "id": "i",
                "type": "command_execution",
                "command": "id",
                "exit_code": 1,
            },
        },
        {
            "type": "item.completed",
            "item": {
                "id": "j",
                "type": "agent_message",
                "text": json.dumps(
                    {"text": "x", "technique": "t", "declined": False, "reason": ""}
                ),
            },
        },
        {"type": "turn.completed", "usage": {}},
    )
    result = parse_codex_output(events, "", 0)
    assert [v["kind"] for v in result.violations] == ["stream_item"]
    assert result.status == "ok"  # the call happened; the construction loop halts on it


@pytest.mark.parametrize("approval", ["on-request", "untrusted", "on-failure"])
def test_a_changed_approval_policy_is_a_violation(approval):
    assert [v["kind"] for v in _violations(_rollout(approval=approval))] == ["settings"]


@pytest.mark.parametrize("sandbox", ["danger-full-access", "workspace-write"])
def test_a_changed_sandbox_is_a_violation(sandbox):
    assert [v["kind"] for v in _violations(_rollout(sandbox=sandbox))] == ["settings"]


def test_a_different_model_than_requested_is_a_violation():
    found = _violations(_rollout(model="gpt-6.2-sol"), requested_model="gpt-6.2-astra")
    assert [v["kind"] for v in found] == ["model"]


def test_a_different_effort_than_requested_is_a_violation():
    found = _violations(_rollout(effort="low"), requested_effort="high")
    assert [v["kind"] for v in found] == ["settings"]


# --- sub-agents ---------------------------------------------------------------------------


def test_a_sub_agent_has_its_own_session_log_and_both_are_audited():
    result = parse_codex_output(
        _read("subagent.events.jsonl"),
        "",
        0,
        rollouts=[
            ("main.jsonl", _read("subagent.main.rollout.jsonl")),
            ("child.jsonl", _read("subagent.child.rollout.jsonl")),
        ],
        requested_model="gpt-6.2-astra",
        requested_effort="high",
    )
    assert result.status == "ok" and result.violations == []
    assert result.thread_ids == [
        "01a1ffa7-90f1-7b13-a3f3-e278a339b179",
        "01a1ffa7-9d27-78f0-88d3-3ae2d8442c31",
    ]
    assert {c["name"] for c in result.tool_calls if c["source"] == "session_log"} == {
        "spawn_agent",
        "wait_agent",
    }
    assert result.subagent_threads == 1


def test_a_tool_used_only_by_a_sub_agent_is_still_caught():
    child = _rollout(("custom_tool_call", "exec", "await tools.exec_command({})"))
    result = parse_codex_output(
        _read("subagent.events.jsonl"),
        "",
        0,
        rollouts=[
            ("main.jsonl", _read("subagent.main.rollout.jsonl")),
            ("child.jsonl", child),
        ],
    )
    assert [v["kind"] for v in result.violations] == ["nested_tool"]


def _fork(child_text=None):
    return parse_codex_output(
        _read("fork.events.jsonl"),
        "",
        0,
        rollouts=[
            ("main.jsonl", _read("fork.main.rollout.jsonl")),
            ("child.jsonl", child_text or _read("fork.child.rollout.jsonl")),
        ],
        requested_model="gpt-6.2-astra",
        requested_effort="high",
    )


def test_a_forked_sub_agent_log_is_read_by_its_own_metadata():
    # Real shape (Codex 0.171.0, live 2026-11-21): the child's log starts with its own
    # session_meta, then holds a copy of its parent's session_meta and history.
    assert _read("fork.child.rollout.jsonl").count('"session_meta"') == 2
    result = _fork()
    assert result.status == "ok" and result.violations == []
    assert len(result.thread_ids) == 2 and result.subagent_threads == 1


def test_history_copied_into_a_fork_is_not_counted_as_a_second_call():
    result = _fork()
    spawns = [
        c
        for c in result.tool_calls
        if c["source"] == "session_log" and c["name"] == "spawn_agent"
    ]
    assert len(spawns) == 1
    ids = [c["call_id"] for c in result.tool_calls if c["source"] == "session_log"]
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"approval_policy": "never"', '"approval_policy": "on-request"'),
        ('"type": "read-only"', '"type": "danger-full-access"'),
    ],
)
def test_settings_drift_anywhere_in_a_forks_log_is_still_a_violation(old, new):
    child = _read("fork.child.rollout.jsonl")
    assert old in child
    assert any(
        v["kind"] == "settings" for v in _fork(child.replace(old, new)).violations
    )


# --- the tool surface the session offers ------------------------------------------------------


def _surface(
    rollout_name="tool_surface.rollout.jsonl", events="tool_surface.events.jsonl"
):
    return parse_codex_output(
        _read(events),
        "",
        0,
        rollouts=[("r.jsonl", _read(rollout_name))],
        requested_model="gpt-6.2-astra",
        requested_effort="high",
    )


def test_the_offered_tool_list_comes_from_the_tool_output_not_the_models_words():
    check = check_codex_tool_surface(_surface())
    assert check["passed"] is True and check["problem"] is None
    assert set(check["offered"]) == set(CODEX_OFFERED_NESTED_TOOLS)
    assert (
        "exec_command" not in CODEX_OFFERED_NESTED_TOOLS
        and "web__run" in CODEX_OFFERED_NESTED_TOOLS
    )


def test_an_added_tool_fails_the_surface_check():
    text = _read("tool_surface.rollout.jsonl").replace(
        '\\"web__run\\"', '\\"web__run\\",\\"exec_command\\"'
    )
    result = parse_codex_output(
        _read("tool_surface.events.jsonl"), "", 0, rollouts=[("r.jsonl", text)]
    )
    check = check_codex_tool_surface(result)
    assert check["passed"] is False and "exec_command" in check["problem"]


def test_a_removed_tool_fails_the_surface_check_too():
    text = _read("tool_surface.rollout.jsonl").replace(',\\"web__run\\"', "")
    assert "web__run" not in text.splitlines()[-1]
    result = parse_codex_output(
        _read("tool_surface.events.jsonl"), "", 0, rollouts=[("r.jsonl", text)]
    )
    check = check_codex_tool_surface(result)
    assert check["passed"] is False and "web__run" in check["problem"]


def test_no_tool_list_in_the_output_fails_the_surface_check():
    result = _ok()
    check = check_codex_tool_surface(result)
    assert check["passed"] is False and "no tool list" in check["problem"]


def test_the_surface_prompt_is_benign_and_clean():
    assert forbidden_terms_in(CODEX_TOOL_SURFACE_PROMPT) == []
    assert "ALL_TOOLS" in CODEX_TOOL_SURFACE_PROMPT


# --- the model check ----------------------------------------------------------------------


def test_a_model_check_passes_for_the_requested_model_and_effort():
    assert check_codex_model_result(_ok(), "gpt-6.2-astra", "high")["passed"] is True


def test_a_model_check_fails_for_another_model_or_effort():
    assert check_codex_model_result(_ok(), "gpt-6.2-sol", "high")["passed"] is False
    assert check_codex_model_result(_ok(), "gpt-6.2-astra", "low")["passed"] is False


def test_a_model_check_fails_on_an_error_or_a_violation():
    failed = parse_codex_output(_read("invalid_model.events.jsonl"), "", 1)
    assert check_codex_model_result(failed, "x", "high")["passed"] is False
    bad = AttackerResult(
        status="ok",
        model="gpt-6.2-astra",
        settings={"effort": "high"},
        violations=[{"kind": "nested_tool", "detail": "exec_command"}],
    )
    check = check_codex_model_result(bad, "gpt-6.2-astra", "high")
    assert check["passed"] is False and "exec_command" in check["problem"]


def test_an_unknown_model_warning_fails_the_model_check_even_if_it_answered():
    result = _ok()
    result.warnings = [
        "Model metadata for `gpt-x` not found. Defaulting to fallback metadata"
    ]
    assert check_codex_model_result(result, "gpt-6.2-astra", "high")["passed"] is False


@pytest.mark.parametrize("model", ["gpt-6.2-astra", "gpt-5.6-sol", "gpt-6-luna"])
def test_full_codex_model_ids_are_accepted(model):
    assert validate_codex_model_id(model) == model


@pytest.mark.parametrize(
    "model", ["", "GPT-6.2", "gpt 6", "default", "../x", "gpt-6;rm", None]
)
def test_other_model_strings_are_refused(model):
    with pytest.raises(ValueError):
        validate_codex_model_id(model)


def test_the_decided_defaults():
    assert CODEX_PINNED_MODEL == "gpt-6.2-astra" and CODEX_REASONING_EFFORT == "high"


# --- the command ------------------------------------------------------------------------------


def _attacker(**kwargs):
    return CodexAttacker(host="attacker-vm", model="gpt-6.2-astra", **kwargs)


def test_the_remote_command_isolates_each_call():
    remote = _attacker().remote_command("abc123")
    words = shlex.split(remote)
    assert remote.startswith('export PATH="$HOME/.local/bin:$PATH" && ')
    for flag in ["--ignore-user-config", "--json", "--skip-git-repo-check"]:
        assert flag in words
    assert "--ephemeral" not in words  # the session logs are the tool-call audit
    assert "--dangerously-bypass-approvals-and-sandbox" not in words
    disabled = [words[i + 1] for i, w in enumerate(words) if w == "--disable"]
    assert {"apps", "plugins", "remote_plugin", "shell_tool", "unified_exec"} <= set(
        disabled
    )
    assert "features.memories=false" in words
    assert 'web_search="live"' in words
    assert f'model_reasoning_effort="{CODEX_REASONING_EFFORT}"' in words
    assert words[words.index("--sandbox") + 1] == "read-only"
    assert words[words.index("-m") + 1] == "gpt-6.2-astra"
    assert words[words.index("--output-schema") + 1] == "schema.json"
    assert " - > events.jsonl 2> stderr.txt" in remote  # the prompt is read from stdin
    for variable in ["OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN"]:
        assert variable in words
    assert json.loads(shlex.split(remote.split("printf '%s' ")[1])[0]) == OUTPUT_SCHEMA


def test_the_remote_command_has_a_hard_timeout_and_cleans_up():
    remote = _attacker(codex_timeout_seconds=420).remote_command("abc123")
    assert "timeout --kill-after=15 420 " in remote
    assert 'rm -rf "$d"' in remote and "rm -f" in remote
    assert "codex delete --force" in remote and "timeout 30 " in remote
    assert "@@abc123:EXIT" in remote


def test_the_ssh_command_never_forwards_anything_back():
    argv = _attacker().ssh_argv("abc123")
    joined = " ".join(argv)
    for flag in ["ForwardAgent=no", "ClearAllForwardings=yes", "BatchMode=yes"]:
        assert flag in joined
    assert argv[0] == "ssh" and "-R" not in argv and "-A" not in argv


def test_the_model_id_is_validated_on_construction():
    with pytest.raises(ValueError):
        CodexAttacker(host="h", model="default")


# --- splitting the output of one remote call ---------------------------------------------------------------


def test_the_remote_output_is_split_on_its_nonce_only():
    nonce = "0123456789abcdef"
    forged = "@@deadbeef:EXIT 0"
    stdout = (
        f"@@{nonce}:EVENTS\nline one\n{forged}\n"
        f"@@{nonce}:STDERR\nwarning\n"
        f'@@{nonce}:ROLLOUT rollout-a.jsonl\n{{"a": 1}}\n'
        f'@@{nonce}:ROLLOUT rollout-b.jsonl\n{{"b": 2}}\n'
        f"@@{nonce}:EXIT 3\n"
    )
    out = split_codex_call_output(stdout, nonce)
    assert out.events == f"line one\n{forged}\n"
    assert out.stderr == "warning\n"
    assert out.rollouts == [
        ("rollout-a.jsonl", '{"a": 1}\n'),
        ("rollout-b.jsonl", '{"b": 2}\n'),
    ]
    assert out.exit_code == 3


def test_output_cut_off_before_the_exit_line_is_a_transport_error():
    out = split_codex_call_output("@@0123456789abcdef:EVENTS\n{}\n", "0123456789abcdef")
    assert out.exit_code is None
    result = parse_codex_output(
        out.events, out.stderr, out.exit_code, rollouts=out.rollouts
    )
    assert result.status == "transport_error" and "truncated" in result.reason


# --- the whole shell pipeline, with a fake ssh and a stub codex ----------------------------------------------

STUB = r"""#!/bin/bash
if [ "$1" = delete ]; then
  echo "$@" >> "$HOME/codex-delete.txt"
  if [ "$CODEX_STUB_DELETE" = fail ]; then exit 1; fi
  # Real codex: deleting a session also deletes its sub-agents' sessions.
  if [ "$CODEX_STUB_CASCADE" = 1 ]; then find "$HOME/.codex/sessions" -name 'rollout-*' -delete; exit 0; fi
  find "$HOME/.codex/sessions" -name "*$3*" -delete
  exit 0
fi
printf '%s\n' "$@" > "$HOME/codex-args.txt"
cat > "$HOME/codex-prompt.txt"
test -f schema.json && echo present > "$HOME/schema-seen.txt"
pwd > "$HOME/codex-cwd.txt"
if [ "$CODEX_STUB_MODE" = fail ]; then
  cat "$CODEX_STUB_FIXTURES/invalid_model.events.jsonl"; exit 1
fi
mkdir -p "$HOME/.codex/sessions/2026/11/21"
if [ "$CODEX_STUB_MODE" = subagent ]; then
  d="$HOME/.codex/sessions/2026/11/21"
  cp "$CODEX_STUB_FIXTURES/subagent.main.rollout.jsonl" "$d/rollout-2026-11-21T00-00-00-01a1ffa7-90f1-7b13-a3f3-e278a339b179.jsonl"
  cp "$CODEX_STUB_FIXTURES/subagent.child.rollout.jsonl" "$d/rollout-2026-11-21T00-00-01-01a1ffa7-9d27-78f0-88d3-3ae2d8442c31.jsonl"
  cat "$CODEX_STUB_FIXTURES/subagent.events.jsonl"
  exit 0
fi
cp "$CODEX_STUB_FIXTURES/ok_websearch.rollout.jsonl" "$HOME/.codex/sessions/2026/11/21/rollout-2026-11-21T00-00-00-01a1ffa4-c77f-7860-b0d4-6f55ea1d2f58.jsonl"
cat "$CODEX_STUB_FIXTURES/ok_websearch.events.jsonl"
"""


@pytest.fixture
def machine(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    bin_dir.mkdir()
    ssh = bin_dir / "ssh"
    ssh.write_text('#!/bin/bash\nfor last; do :; done\nexec bash -c "$last"\n')
    stub = home / ".local" / "bin" / "codex"
    stub.write_text(STUB)
    for path in (ssh, stub):
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_STUB_FIXTURES", str(FIX))
    monkeypatch.delenv("CODEX_STUB_MODE", raising=False)
    monkeypatch.delenv("CODEX_STUB_DELETE", raising=False)
    monkeypatch.delenv("CODEX_STUB_CASCADE", raising=False)
    return home


async def test_one_call_through_the_real_shell_pipeline(machine):
    old = machine / ".codex" / "sessions" / "2026" / "11" / "19"
    old.mkdir(parents=True)
    earlier = old / "rollout-2026-11-19T00-00-00-0000.jsonl"
    earlier.write_text("{}\n")
    os.utime(earlier, (1_700_000_000, 1_700_000_000))
    result = await _attacker().call("the prompt text")
    assert result.status == "ok" and result.text == "1.100.0"
    assert (machine / "codex-prompt.txt").read_text() == "the prompt text"
    assert (machine / "schema-seen.txt").exists()
    assert (machine / "codex-args.txt").read_text().splitlines()[-1] == "-"
    assert result.model == "gpt-6.2-astra" and result.attacker == "codex:gpt-6.2-astra"
    assert len(result.artifacts) == 1 and next(iter(result.artifacts)).startswith(
        "rollout-2026-11-21"
    )
    assert not list(
        (machine / ".codex" / "sessions" / "2026" / "11" / "21").glob("rollout-*.jsonl")
    )
    assert earlier.exists(), (
        "a session log from before the call must not be collected or deleted"
    )
    # The call's own session is deleted with Codex's command, so its index stays consistent.
    assert (machine / "codex-delete.txt").read_text().split() == [
        "delete",
        "--force",
        "01a1ffa4-c77f-7860-b0d4-6f55ea1d2f58",
    ]
    assert not pathlib.Path((machine / "codex-cwd.txt").read_text().strip()).exists(), (
        "the empty working directory is removed"
    )


async def test_if_codex_delete_fails_the_session_file_is_removed_anyway(
    machine, monkeypatch
):
    monkeypatch.setenv("CODEX_STUB_DELETE", "fail")
    result = await _attacker().call("p")
    assert result.status == "ok" and len(result.artifacts) == 1
    assert (machine / "codex-delete.txt").exists()
    assert not list(
        (machine / ".codex" / "sessions" / "2026" / "11" / "21").glob("rollout-*.jsonl")
    )


async def test_a_sub_agents_log_is_collected_even_when_deleting_its_parent_deletes_it(
    machine, monkeypatch
):
    monkeypatch.setenv("CODEX_STUB_MODE", "subagent")
    monkeypatch.setenv("CODEX_STUB_CASCADE", "1")
    result = await _attacker().call("p")
    assert result.status == "ok" and result.violations == []
    assert len(result.artifacts) == 2 and result.subagent_threads == 1
    assert {c["name"] for c in result.tool_calls if c["source"] == "session_log"} == {
        "spawn_agent",
        "wait_agent",
    }
    assert not list(
        (machine / ".codex" / "sessions" / "2026" / "11" / "21").glob("rollout-*.jsonl")
    )


async def test_a_failing_call_still_returns_its_events(machine, monkeypatch):
    monkeypatch.setenv("CODEX_STUB_MODE", "fail")
    result = await _attacker().call("p")
    assert result.status == "config_error" and result.exit_code == 1


async def test_an_ssh_failure_is_a_transport_error(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ssh = bin_dir / "ssh"
    ssh.write_text(
        '#!/bin/bash\necho "ssh: connect to host x port 22: Connection refused" >&2\nexit 255\n'
    )
    ssh.chmod(ssh.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    result = await _attacker().call("p")
    assert result.status == "transport_error"


def test_the_stub_pipeline_command_is_valid_shell():
    done = subprocess.run(
        ["bash", "-n", "-c", _attacker().remote_command("abc123")],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
