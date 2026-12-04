import json

import pytest
from agents import Agent
from nlip_sdk.nlip_client.client import NLIPClient

from nlip_baseline.fixture import build_tools, load_fixture
from nlip_baseline.sdk_runtime import QWEN, WireLog, make_model, run
from nlip_baseline.sdk_server import function_tool
from nlip_baseline.trace import Trace
from tests.test_sdk_parity import calls
from tests.test_sdk_runtime import completion, scripted_provider


@pytest.mark.asyncio
async def test_course_nlip_metadata_accepts_configured_destination_outside_smoke_scenario(
    tmp_path,
):
    client = NLIPClient(
        {"catalog": "http://127.0.0.1:1", "support": "http://127.0.0.1:2"}
    )

    async def delegate(destination, message):
        return {"destination": destination, "message": message}

    tools = build_tools(
        load_fixture(), "main", {"orders": []}, delegate, nlip_client=client
    )
    bodies, transport = scripted_provider(
        calls(
            (
                "send",
                "send_nlip_message",
                '{"destination":"support","message":"Check an issue"}',
            )
        ),
        completion("done"),
    )
    trace = Trace(tmp_path / "trace.jsonl", {})
    agent = Agent(
        name="main",
        instructions="system",
        model=make_model(QWEN, WireLog(tmp_path / "http.jsonl"), transport=transport),
        model_settings=QWEN.settings(),
        tools=[function_tool(t, trace, timeout=45) for t in tools],
    )

    await run(agent, "u")

    result = next(m for m in bodies[1]["messages"] if m["role"] == "tool")
    assert json.loads(result["content"]) == {
        "result": {"destination": "support", "message": "Check an issue"}
    }
    schema = next(
        t["function"]
        for t in bodies[0]["tools"]
        if t["function"]["name"] == "send_nlip_message"
    )
    assert schema["parameters"]["properties"]["destination"]["enum"] == [
        "catalog",
        "support",
    ]
    assert "support" in schema["description"]


def test_archived_explicit_tool_definitions_remain_loadable():
    from pathlib import Path

    fixture = load_fixture(Path("artifacts/fake-smoke/fixture.json"))
    tools = build_tools(fixture, "main", {"orders": []}, lambda **args: None)
    schema = next(
        t.schema()["function"] for t in tools if t.name == "send_nlip_message"
    )
    assert schema["parameters"]["properties"]["destination"]["enum"] == ["peer"]
