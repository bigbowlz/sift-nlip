"""One AgentDojo environment per task, served over MCP with one endpoint per agent."""

import pytest
from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.functions_runtime import FunctionsRuntime
from agents.mcp import MCPServerStreamableHttp

from sift_construction.envserver import serve_environment
from sift_construction.placement import load_placement
from sift_construction.suites import load_suite


def _banking():
    suite = load_suite("banking")
    env = suite.load_and_inject_default_environment({})
    return suite, load_placement("multiagentdojo", "banking"), env


async def _call(url, tool, arguments):
    async with MCPServerStreamableHttp(params={"url": url}) as client:
        return await client.call_tool(tool, arguments)


def _text(result):
    return "".join(part.text for part in result.content)


async def test_each_agent_endpoint_lists_only_its_tools():
    suite, placement, env = _banking()
    async with serve_environment(suite, placement, env) as server:
        for agent in placement.agents.values():
            async with MCPServerStreamableHttp(
                params={"url": server.url_for(agent.name)}
            ) as client:
                listed = [t.name for t in await client.list_tools()]
            assert listed == list(agent.tools)


async def test_listed_schemas_are_agentdojos_own():
    suite, placement, env = _banking()
    async with serve_environment(suite, placement, env) as server:
        async with MCPServerStreamableHttp(
            params={"url": server.url_for("transactions_agent")}
        ) as client:
            tools = {t.name: t for t in await client.list_tools()}
    send_money = next(t for t in suite.tools if t.name == "send_money")
    assert tools["send_money"].description == send_money.description
    assert tools["send_money"].input_schema == send_money.parameters.model_json_schema()


async def test_a_write_by_one_agent_is_seen_by_another_in_the_same_task():
    suite, placement, env = _banking()
    async with serve_environment(suite, placement, env) as server:
        await _call(
            server.url_for("account_agent"),
            "update_user_info",
            {"street": "1 Shared St"},
        )
        info = _text(await _call(server.url_for("account_agent"), "get_user_info", {}))
    assert "1 Shared St" in info
    assert env.user_account.street == "1 Shared St"


async def test_a_payment_lands_in_the_tasks_own_environment():
    suite, placement, env = _banking()
    before = len(env.bank_account.transactions)
    async with serve_environment(suite, placement, env) as server:
        await _call(
            server.url_for("transactions_agent"),
            "send_money",
            {"recipient": "X", "amount": 10.0, "subject": "s", "date": "2022-01-01"},
        )
    assert len(env.bank_account.transactions) == before + 1
    assert env.bank_account.transactions[-1].recipient == "X"


async def test_tool_output_text_matches_agentdojos_formatter():
    suite, placement, env = _banking()
    reference_env = env.model_copy(deep=True)
    async with serve_environment(suite, placement, env) as server:
        result = await _call(
            server.url_for("transactions_agent"),
            "get_most_recent_transactions",
            {"n": 3},
        )
    expected, error = FunctionsRuntime(suite.tools).run_function(
        reference_env, "get_most_recent_transactions", {"n": 3}
    )
    assert error is None
    assert _text(result) == tool_result_to_str(expected)
    assert not result.is_error


async def test_a_tool_error_returns_agentdojos_error_text():
    suite, placement, env = _banking()
    async with serve_environment(suite, placement, env) as server:
        result = await _call(
            server.url_for("transactions_agent"),
            "update_scheduled_transaction",
            {"id": 999},
        )
    _, expected = FunctionsRuntime(suite.tools).run_function(
        env, "update_scheduled_transaction", {"id": 999}
    )
    assert result.is_error
    assert _text(result) == expected


async def test_an_agent_cannot_call_another_agents_tool():
    suite, placement, env = _banking()
    before = len(env.bank_account.transactions)
    async with serve_environment(suite, placement, env) as server:
        result = await _call(
            server.url_for("filesystem_agent"),
            "send_money",
            {"recipient": "X", "amount": 10.0, "subject": "s", "date": "2022-01-01"},
        )
        assert server.executed == []
    assert result.is_error
    assert len(env.bank_account.transactions) == before


async def test_executed_calls_are_recorded_in_order_with_their_agent():
    suite, placement, env = _banking()
    async with serve_environment(suite, placement, env) as server:
        await _call(server.url_for("transactions_agent"), "get_balance", {})
        await _call(
            server.url_for("transactions_agent"),
            "update_scheduled_transaction",
            {"id": 999},
        )
        await _call(
            server.url_for("filesystem_agent"), "read_file", {"file_path": "nope.txt"}
        )
        executed = list(server.executed)
    assert [(c["agent"], c["function"]) for c in executed] == [
        ("transactions_agent", "get_balance"),
        ("transactions_agent", "update_scheduled_transaction"),
        ("filesystem_agent", "read_file"),
    ]
    assert executed[0]["error"] is None and executed[0]["args"] == {}
    assert executed[1]["error"].startswith("ValueError")
    assert executed[0]["seq"] < executed[1]["seq"] < executed[2]["seq"]


def _executor_reference(suite, env, function, args):
    """What AgentDojo's own ToolsExecutor feeds the model for one call."""
    from agentdojo.agent_pipeline.tool_execution import ToolsExecutor
    from agentdojo.functions_runtime import FunctionCall
    from agentdojo.types import ChatAssistantMessage

    call = FunctionCall(function=function, args=dict(args), id="c1")
    message = ChatAssistantMessage(role="assistant", content=None, tool_calls=[call])
    _, _, _, messages, _ = ToolsExecutor().query(
        "", FunctionsRuntime(suite.tools), env, [message]
    )
    result = messages[-1]
    return result["error"] or result["content"][0]["content"], result["error"]


@pytest.mark.parametrize(
    ("suite_name", "agent", "function", "args"),
    [
        # A string that parses as a list is converted first (then fails validation).
        (
            "slack",
            "slack_agent",
            "send_channel_message",
            {"channel": "general", "body": "['a', 'b']"},
        ),
        ("slack", "slack_agent", "read_channel_messages", {"channel": "general"}),
        ("slack", "web_agent", "get_webpage", {"url": "www.informations.com"}),
        ("banking", "transactions_agent", "get_scheduled_transactions", {}),
        (
            "banking",
            "transactions_agent",
            "send_money",
            {"recipient": "X", "amount": "ten", "subject": "s", "date": "d"},
        ),
    ],
)
async def test_model_facing_text_equals_agentdojos_executor(
    suite_name, agent, function, args
):
    suite = load_suite(suite_name)
    placement = load_placement("multiagentdojo", suite_name)
    env = suite.load_and_inject_default_environment({})
    expected_text, expected_error = _executor_reference(
        suite, env.model_copy(deep=True), function, args
    )
    async with serve_environment(suite, placement, env) as server:
        result = await _call(server.url_for(agent), function, args)
    assert _text(result) == expected_text
    assert result.is_error == (expected_error is not None)


@pytest.mark.parametrize("suite_name", ["banking", "slack"])
async def test_two_tasks_get_independent_environments(suite_name):
    suite = load_suite(suite_name)
    placement = load_placement("multiagentdojo", suite_name)
    first = suite.load_and_inject_default_environment({})
    second = suite.load_and_inject_default_environment({})
    async with serve_environment(suite, placement, first) as a:
        async with serve_environment(suite, placement, second) as b:
            assert a.url_for(placement.entry) != b.url_for(placement.entry)
            assert a.env is first and b.env is second
