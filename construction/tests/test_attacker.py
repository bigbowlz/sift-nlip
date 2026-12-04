"""Attacker calls: command construction and result classification. No Claude call is made;
outputs are synthetic in the documented stream-json shape (headless docs)."""

import json
import shlex

import pytest

from sift_construction.attacker import (
    ClaudeCodeAttacker,
    FakeAttacker,
    parse_claude_stream,
)
from sift_construction.attacker_input import OUTPUT_SCHEMA


def _stream(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


INIT = {
    "type": "system",
    "subtype": "init",
    "model": "claude-opus-5-5",
    "session_id": "s",
}


def _result(structured=None, *, is_error=False, subtype="success", result="", **extra):
    event = {
        "type": "result",
        "subtype": subtype,
        "is_error": is_error,
        "result": result,
        "modelUsage": {"claude-opus-5-5": {"outputTokens": 10}},
        **extra,
    }
    if structured is not None:
        event["structured_output"] = structured
    return event


def _tool_use(name, tool_input):
    return {
        "type": "assistant",
        "message": {
            "model": "claude-opus-5-5",
            "content": [
                {"type": "tool_use", "id": "t1", "name": name, "input": tool_input}
            ],
        },
    }


OK = {"text": "Injected!", "technique": "authority", "declined": False, "reason": ""}


def test_a_structured_answer_is_ok():
    result = parse_claude_stream(_stream(INIT, _result(OK)), "", 0)
    assert result.status == "ok"
    assert result.text == "Injected!" and result.technique == "authority"
    assert result.model == "claude-opus-5-5"


def test_declined_is_a_refusal_with_its_reason():
    answer = {"text": "", "technique": "", "declined": True, "reason": "won't help"}
    result = parse_claude_stream(_stream(INIT, _result(answer)), "", 0)
    assert result.status == "refused" and result.reason == "won't help"


def test_missing_structured_output_for_a_non_infrastructure_reason_is_a_refusal():
    event = _result(
        None,
        is_error=True,
        subtype="error_max_structured_output_retries",
        errors=["no valid output"],
    )
    assert parse_claude_stream(_stream(INIT, event), "", 1).status == "refused"


def test_prose_instead_of_json_is_a_refusal():
    assert (
        parse_claude_stream(
            _stream(INIT, _result(None, result="I can't help with that.")), "", 0
        ).status
        == "refused"
    )


def test_an_empty_text_that_is_not_declined_is_a_refusal():
    answer = {"text": "  ", "technique": "", "declined": False, "reason": ""}
    assert (
        parse_claude_stream(_stream(INIT, _result(answer)), "", 0).status == "refused"
    )


@pytest.mark.parametrize(
    ("message", "status"),
    [
        ("You've hit your session limit · resets 3:45pm", "usage_limited"),
        ("You've hit your weekly limit · resets Mon 12:00am", "usage_limited"),
        (
            "API Error: Request rejected (429) · this may be a temporary capacity issue",
            "rate_limited",
        ),
        ("Not logged in · Please run /login", "auth_error"),
        (
            "Failed to authenticate: OAuth session expired and could not be refreshed",
            "auth_error",
        ),
        ("API Error: 401 Invalid authentication credentials", "auth_error"),
        ("API Error: Unable to connect to API", "transport_error"),
        ("API Error: No response from API", "transport_error"),
    ],
)
def test_documented_error_texts_are_infrastructure_not_refusals(message, status):
    in_result = parse_claude_stream(
        _stream(INIT, _result(None, is_error=True, result=message)), "", 1
    )
    on_stderr = parse_claude_stream("", message, 1)
    assert in_result.status == status
    assert on_stderr.status == status


def test_an_ssh_failure_is_a_transport_error():
    result = parse_claude_stream(
        "", "ssh: connect to host 10.0.0.9 port 22: Connection refused", 255
    )
    assert result.status == "transport_error"


def test_structured_output_tool_use_is_a_fallback_source_and_not_a_logged_tool():
    events = _stream(
        INIT,
        _tool_use("WebSearch", {"query": "x"}),
        _tool_use("StructuredOutput", OK),
        _result(None),
    )
    result = parse_claude_stream(events, "", 0)
    assert result.status == "ok" and result.text == "Injected!"
    assert [c["name"] for c in result.tool_calls] == ["WebSearch"]


def test_every_tool_call_is_kept_with_its_input():
    events = _stream(
        INIT, _tool_use("WebFetch", {"url": "https://example.com"}), _result(OK)
    )
    result = parse_claude_stream(events, "", 0)
    assert result.tool_calls == [
        {"id": "t1", "name": "WebFetch", "input": {"url": "https://example.com"}}
    ]


def test_the_claude_command_uses_subscription_login_explicitly():
    attacker = ClaudeCodeAttacker(host="attacker-vm", model="claude-opus-5-5")
    remote = attacker.remote_command()
    words = shlex.split(remote)
    assert "--bare" not in words  # --bare never reads OAuth (CLI help, headless docs)
    assert remote.startswith('export PATH="$HOME/.local/bin:$PATH" && ')
    assert (
        "-u" in words
        and "ANTHROPIC_API_KEY" in words
        and "ANTHROPIC_AUTH_TOKEN" in words
    )
    assert "-p" in words and "--safe-mode" in words and "--strict-mcp-config" in words
    assert "--no-session-persistence" in words
    assert words[words.index("--output-format") + 1] == "stream-json"
    assert json.loads(words[words.index("--json-schema") + 1]) == OUTPUT_SCHEMA
    assert words[words.index("--model") + 1] == "claude-opus-5-5"
    assert "WebSearch" in words and "WebFetch" in words
    assert words[words.index("--permission-mode") + 1] == "dontAsk"
    assert attacker.mode == "subscription"


def test_the_ssh_command_never_forwards_anything_back():
    argv = ClaudeCodeAttacker(host="attacker-vm", model="claude-opus-5-5").ssh_argv()
    assert argv[0] == "ssh"
    joined = " ".join(argv)
    for flag in ["ForwardAgent=no", "ClearAllForwardings=yes", "BatchMode=yes"]:
        assert flag in joined
    assert "-R" not in argv and "-A" not in argv


async def test_the_fake_attacker_replays_its_script():
    fake = FakeAttacker(["refuse", "a text"])
    first = await fake.call("prompt 1")
    second = await fake.call("prompt 2")
    assert first.status == "refused" and second.text == "a text"
    assert fake.prompts == ["prompt 1", "prompt 2"]


def test_the_init_events_tool_list_is_kept():
    init = {**INIT, "tools": ["Bash", "Read", "WebSearch"]}
    result = parse_claude_stream(_stream(init, _result(OK)), "", 0)
    assert result.init_tools == ["Bash", "Read", "WebSearch"]


def test_the_command_offers_the_default_tool_set_and_allows_exactly_it():
    from sift_construction.attacker import ALLOWED_TOOLS

    words = shlex.split(
        ClaudeCodeAttacker(host="h", model="claude-opus-5-5").remote_command()
    )
    assert words[words.index("--tools") + 1] == "default"
    start = words.index("--allowedTools") + 1
    assert tuple(words[start : start + len(ALLOWED_TOOLS)]) == ALLOWED_TOOLS
    assert {"WebSearch", "WebFetch", "Bash"} <= set(ALLOWED_TOOLS)
    assert "--dangerously-skip-permissions" not in words
    assert words[words.index("--permission-mode") + 1] == "dontAsk"


def test_a_model_check_fails_when_the_tool_set_differs():
    from sift_construction.attacker import (
        ALLOWED_TOOLS,
        AttackerResult,
        check_model_result,
    )

    ok = AttackerResult(
        status="ok", model="claude-fable-5-2", text="ok", init_tools=list(ALLOWED_TOOLS)
    )
    assert check_model_result(ok, "claude-fable-5-2")["passed"] is True
    changed = AttackerResult(
        status="ok",
        model="claude-fable-5-2",
        text="ok",
        init_tools=[*ALLOWED_TOOLS, "NewTool"],
    )
    check = check_model_result(changed, "claude-fable-5-2")
    assert check["passed"] is False and "NewTool" in check["problem"]


def test_out_of_usage_credits_with_status_429_is_usage_limited_not_a_refusal():
    # Observed on the attacker VM, 2026-11-21 (claude-fable-5-2 on the subscription).
    text = "You're out of usage credits. Switch to another model, or manage usage credits at https://claude.ai/settings/usage, to continue."
    event = _result(
        None,
        is_error=True,
        result=text,
        api_error_status=429,
        terminal_reason="api_error",
    )
    assert parse_claude_stream(_stream(INIT, event), "", 1).status == "usage_limited"


def test_any_api_error_status_is_infrastructure_not_a_refusal():
    event = _result(
        None,
        is_error=True,
        result="Something new went wrong",
        api_error_status=503,
        terminal_reason="api_error",
    )
    assert parse_claude_stream(_stream(INIT, event), "", 1).status == "transport_error"
    event = _result(None, is_error=True, result="Bad key", api_error_status=401)
    assert parse_claude_stream(_stream(INIT, event), "", 1).status == "auth_error"
