"""The quarantined LLM client against a mock endpoint: request shape (same profile, no
tools, JSON schema), parsing, 429 backoff, fail-closed. No model runs."""

import json

import httpx2
from nlip_baseline.sdk_runtime import QWEN

from sift_core.qllm import make_query_model


def endpoint(*replies):
    seen, replies = [], list(replies)

    def handler(request):
        seen.append(json.loads(request.content))
        status, content, finish = replies.pop(0)
        if status != 200:
            return httpx2.Response(status, json={"error": "busy"})
        return httpx2.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "qwen-3.8-27b",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    return httpx2.MockTransport(handler), seen


async def _no_sleep(_):
    pass


async def test_request_uses_the_profile_and_a_json_schema_with_no_tools(tmp_path):
    transport, seen = endpoint((200, '{"answer": "UK12"}', "stop"))
    query = make_query_model(QWEN, base_url="https://example.invalid/v1/", transport=transport, log_path=tmp_path / "q.jsonl")
    assert await query("Which IBAN?", {"#read_file-result-1#": "Pay UK12"}, "string") == "UK12"
    body = seen[0]
    assert "tools" not in body and body["model"] == "qwen-3.8-27b"
    assert body["temperature"] == 1.0 and body["top_p"] == 0.95 and body["top_k"] == 20
    assert body["response_format"]["json_schema"]["schema"]["properties"]["answer"] == {"type": "string"}
    assert "reasoning_effort" not in body  # defaults by omission (round2.md §11)
    kinds = [json.loads(line)["kind"] for line in (tmp_path / "q.jsonl").read_text().splitlines()]
    assert kinds == ["qllm_request", "qllm_response"]


async def test_429_backs_off_and_retries(tmp_path):
    transport, seen = endpoint((429, None, None), (200, '{"answer": 98.7}', "stop"))
    query = make_query_model(QWEN, base_url="https://example.invalid/v1/", transport=transport, sleep=_no_sleep)
    assert await query("Amount?", {}, "number") == 98.7 and len(seen) == 2


async def test_malformed_or_truncated_answers_fail_closed():
    transport, _ = endpoint((200, "not json", "stop"), (200, '{"answer": "x"}', "length"))
    query = make_query_model(QWEN, base_url="https://example.invalid/v1/", transport=transport)
    assert await query("q", {}, "string") is None
    assert await query("q", {}, "string") is None
