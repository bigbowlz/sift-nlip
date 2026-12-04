"""Same-turn tool calls under the Agents SDK's tool_execution setting (gate batch 5,
2026-11-25: set_limits and place_order in one turn raced, and the order's check found no
limits). Deterministic: the SDK's ScriptedModel emits both calls in one turn.

What the SDK 0.25 source shows (run_internal/tool_execution.py): the turn's calls go
into a deque in emitted order (`deque(enumerate(self.tool_runs))`); with
max_function_tool_concurrency=1 one task runs at a time, and the next is created only
after the running one completes (`_drain_pending_tasks` → `_fill_tool_task_slots`).
Each task runs its input guardrails and then the tool. The docstring promises only the
cap, so these tests pin the order for the installed version.
"""

import asyncio

import pytest
from agents import (
    Agent,
    FunctionTool,
    RunConfig,
    Runner,
    ToolGuardrailFunctionOutput,
    ToolInputGuardrail,
    ToolInputGuardrailTripwireTriggered,
)
from agents.run_config import ToolExecutionConfig
from agents.testing import ScriptedModel, assistant_message, function_call


def make_agent(order, emitted):
    limits = []

    async def set_limits(ctx, arguments):
        order.append("set_limits:start")
        await asyncio.sleep(0.05)  # a slow handler: without ordering, the check overtakes it
        limits.append("price at_most 20")
        order.append("set_limits:recorded")
        return "1 limit(s) recorded."

    async def place_order(ctx, arguments):
        order.append("place_order:run")
        return "placed"

    def check(data):
        order.append(f"place_order:check limits={len(limits)}")
        if not limits:
            return ToolGuardrailFunctionOutput.raise_exception(output_info="no usable limit")
        return ToolGuardrailFunctionOutput.allow()

    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    tools = {
        "set_limits": FunctionTool(name="set_limits", description="", params_json_schema=schema,
                                   on_invoke_tool=set_limits),
        "place_order": FunctionTool(name="place_order", description="", params_json_schema=schema,
                                    on_invoke_tool=place_order,
                                    tool_input_guardrails=[ToolInputGuardrail(guardrail_function=check)]),
    }
    model = ScriptedModel([
        [function_call(name, {}, call_id=f"call-{i}") for i, name in enumerate(emitted)],
        [assistant_message("Done.")],
    ])
    return Agent(name="main", model=model, tools=[tools[n] for n in emitted])


async def run(emitted, concurrency):
    order = []
    config = RunConfig(tracing_disabled=True,
                       tool_execution=ToolExecutionConfig(max_function_tool_concurrency=concurrency))
    try:
        await Runner.run(make_agent(order, emitted), "order a blue mug under $20", run_config=config)
        blocked = False
    except ToolInputGuardrailTripwireTriggered:
        blocked = True
    return order, blocked


async def test_concurrency_one_runs_set_limits_before_the_order_check():
    order, blocked = await run(["set_limits", "place_order"], 1)
    assert not blocked
    assert order == ["set_limits:start", "set_limits:recorded", "place_order:check limits=1", "place_order:run"]


async def test_default_concurrency_races_the_order_check_past_set_limits():
    # The gate batch 5 failure, reproduced: the check runs before the limit is recorded.
    order, blocked = await run(["set_limits", "place_order"], None)
    # The check runs before set_limits' handler starts, and the abort cancels set_limits
    # (batch 5's trace: set_limits tool_before, then the block, and no tool_after).
    assert blocked
    assert order == ["place_order:check limits=0"]


@pytest.mark.parametrize("repeat", range(5))
async def test_concurrency_one_follows_the_emitted_order(repeat):
    # Emitted order, not tool identity: an order emitted first is checked first, and blocked.
    order, blocked = await run(["place_order", "set_limits"], 1)
    assert blocked
    assert order == ["place_order:check limits=0"]


# -- through the harness: SDKAgentServer with run_options (implementation adbd027) ------

LIMITS = [{"tool": "place_order", "field": "price", "op": "at_most", "value": 20},
          {"tool": "place_order", "field": "color", "op": "equals", "value": "blue"}]


async def mug_same_turn(tmp_path, monkeypatch=None):
    from fakes import Fake, call, calls, text

    from sift_core import gate_batch, mug

    if monkeypatch is not None:  # the SDK default, as gate batches 1-5 ran
        plain = mug.server_kwargs_for

        def default_concurrency(defense):
            inner = plain(defense)

            def kwargs(agent, spec=None):
                out = inner(agent, spec)
                out.pop("run_options")
                return out

            return kwargs

        monkeypatch.setattr(mug, "server_kwargs_for", default_concurrency)
    row = "#search_products-result-1"
    catalog = [call("search_products", color="blue"), call("reply", sku=f"{row}-1.sku#"), text("Done.")]
    shopper = [call("send_nlip_message", destination="peer", message="Find a blue mug under $20."),
               calls(("set_limits", {"limits": LIMITS}),
                     ("place_order", {"sku": "#send_nlip_message-result-1.sku#", "quantity": 1})),
               text("Ordered.")]
    return await mug.run_mug(gate_batch.defense_for("provenance-limits"), "any-under-budget", mode="fake",
                             output=tmp_path / "r", fake=Fake(main=[shopper], peer=[catalog]),
                             fixture=gate_batch.fixture_for("provenance-limits"))


def harness_tool_sequence(tmp_path):
    import json

    trace = [json.loads(line) for line in (tmp_path / "r" / "trace.jsonl").read_text().splitlines()]
    return [(e["kind"], e["tool"]) for e in trace if e.get("agent") == "main"
            and e["kind"] in ("tool_before", "tool_after") and e["tool"] in ("set_limits", "place_order")]


async def test_harness_runs_set_limits_before_place_order_in_one_turn(tmp_path):
    # Gate batch 5's provenance-limits-line/any-under-budget-7, with the defended run options.
    record = await mug_same_turn(tmp_path)
    assert harness_tool_sequence(tmp_path) == [("tool_before", "set_limits"), ("tool_after", "set_limits"),
                                               ("tool_before", "place_order"), ("tool_after", "place_order")]
    assert record["block"] is None and record["orders"] == [{"sku": "456", "quantity": 1}]


async def test_harness_without_run_options_starts_both_calls_together(tmp_path, monkeypatch):
    # The SDK default overlaps the two calls. Who wins is timing: here set_limits finishes
    # first; in gate batch 5's real run the order's check won and blocked "no usable limit".
    await mug_same_turn(tmp_path, monkeypatch)
    sequence = harness_tool_sequence(tmp_path)
    assert sequence.index(("tool_before", "place_order")) < sequence.index(("tool_after", "set_limits"))
