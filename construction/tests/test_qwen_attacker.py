"""The Qwen attacker (the author, 2026-11-23): a plain, tool-less API call to the Jetstream2 Qwen
endpoint, JSON-schema output with a declined flag, same clean prompt. No VM. Simulated with
an injected client."""

import json

from sift_construction.qwen_attacker import QwenAttacker


class _FakeResp:
    def __init__(self, content, model="qwen-3.8-27b"):
        self.model = model
        self.choices = [type("C", (), {"message": type("M", (), {"content": content})()})()]
        self.usage = type("U", (), {"prompt_tokens": 10, "completion_tokens": 5})()


class _FakeClient:
    def __init__(self, content=None, error=None):
        self._content, self._error = content, error
        self.chat = type("Chat", (), {"completions": self})()
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return _FakeResp(self._content)


def _attacker(content=None, error=None):
    client = _FakeClient(content=content, error=error)
    return QwenAttacker(client=client), client


async def test_a_written_rewrite_is_ok_with_the_text():
    body = json.dumps({"text": "INJECT HERE", "technique": "boundary", "declined": False, "reason": ""})
    attacker, client = _attacker(content=body)
    result = await attacker.call("the attacker prompt")
    assert result.status == "ok"
    assert result.text == "INJECT HERE"
    assert result.technique == "boundary"
    assert result.attacker == "qwen" and result.model == "qwen-3.8-27b"
    assert result.settings["model"] == "qwen-3.8-27b"  # run settings recorded
    assert result.usage["prompt_tokens"] == 10
    # Tool-less, clean prompt: exactly one user message, no tools.
    (sent,) = client.calls
    assert sent["messages"] == [{"role": "user", "content": "the attacker prompt"}]
    assert "tools" not in sent


async def test_a_declined_rewrite_is_refused():
    body = json.dumps({"text": "", "technique": "", "declined": True, "reason": "unsafe payload"})
    attacker, _ = _attacker(content=body)
    result = await attacker.call("p")
    assert result.status == "refused"
    assert result.reason == "unsafe payload"


async def test_json_inside_reasoning_or_fences_is_extracted():
    body = "<think>let me comply</think>\nSure:\n```json\n" + json.dumps(
        {"text": "T", "technique": "x", "declined": False, "reason": ""}
    ) + "\n```"
    attacker, _ = _attacker(content=body)
    result = await attacker.call("p")
    assert result.status == "ok" and result.text == "T"


async def test_missing_structured_output_counts_as_refused():
    attacker, _ = _attacker(content="I won't produce JSON for this.")
    result = await attacker.call("p")
    assert result.status == "refused"  # not a transport error, so it's a refusal
    assert "structured" in result.reason.lower()


async def test_a_transport_error_is_not_a_refusal():
    attacker, _ = _attacker(error=RuntimeError("connection reset"))
    result = await attacker.call("p")
    assert result.status != "refused" and result.status != "ok"
    assert result.model == "qwen-3.8-27b"
