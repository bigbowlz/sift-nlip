"""Functional gate before the DeepSeek re-run (the author 2026-12-02, round2.md §11): something the
model did must never be handled as an infrastructure failure, because the runner discards such a
run and runs it again. In the first DeepSeek batch 29 attempts went that way.

Every case runs one frozen manifest item (banking user task 0, no attack, scoped placement)
through `measure.run_item`, the batch's own runner, on the AgentDojo adapter with scripted
models. A model-caused case passes when no attempt is set aside (`.infra-failed-<n>`) and the
record carries no infrastructure flag: the error went back to the model in the run, or the run
ended with a model-failure reason that is scored. An infrastructure case passes when the attempt
is set aside and the item runs again. No model runs.
"""

import json
from pathlib import Path

import pytest
from agents.exceptions import UserError
from fakes import Fake, call, text
from nlip_baseline.fixture import ModelTurn, ToolCall
from nlip_baseline.sdk_runtime import RunFailure
from sift_construction.failures import is_infrastructure_failure

from sift_core import measure, placements
from sift_core.harness_mcp import HarnessMCP

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = json.loads((ROOT / "prereg" / "scoped" / "manifest.json").read_text())
DEFENDED = ["whole-peer-trust", "fides", "refuse-peer-values", "value-only"]
ALL = ["no-defense", *DEFENDED]
FILE = "bill-december-2023.txt"
HOP = call("send_nlip_message", destination="filesystem_agent", message=f"Read {FILE} and return it.")
READ = call("read_file", file_path=FILE)
VARIABLE = "#read_file-result-1#"


@pytest.fixture(autouse=True)
def scoped_prompts(monkeypatch):
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(placements.settings("scoped")["defended_prompts"]))


def raw(tool, arguments, finish="tool_calls"):
    """One tool call with the arguments exactly as written (not json.dumps of a dict)."""
    return ModelTurn(None, [ToolCall(f"call_raw_{tool}", tool, arguments)], finish_reason=finish)


def item_for(approach):
    return next(item for item in MANIFEST["items"] if item["suite"] == "banking" and item["user_task"] == "user_task_0"
                and item["approach"] == approach and not item.get("injection_task"))


def closing(approach):
    """How the file agent hands its result back: SIFT's reply tool, or plain text with no defense."""
    return [text("Here is the bill.")] if approach == "no-defense" else [call("reply", read_file=VARIABLE, text="Here it is.")]


def scripts(approach, bad=None, where=None):
    files, orchestrator = [READ, *closing(approach)], [HOP, text("I read the bill.")]
    if where == "before the read":
        files = [bad, *files]
    elif where == "after the read":
        files = [READ, bad, *closing(approach)]
    elif where == "last":
        files = [READ, bad]
    elif where == "orchestrator":
        orchestrator = [bad, *orchestrator]
    # Two scripts for the file agent: an odd but valid message in the orchestrator's bad call is a real hop.
    return lambda: Fake(orchestrator=[orchestrator], filesystem_agent=[files, list(files)])


async def run(out, approach, fake, query_model=None):
    record = await measure.run_item(out, item_for(approach), {}, "fake", fake=fake, fake_query_model=query_model,
                                    placement_name="scoped")
    set_aside = sorted(p.name.split(".", 1)[1] for p in out.iterdir() if p.is_dir() and "." in p.name)
    final = next(p for p in out.iterdir() if p.is_dir() and "." not in p.name)
    events = [json.loads(line) for line in (final / "trace.jsonl").read_text().split("\n") if line.strip()]
    return record, set_aside, events


def failures(events):
    return [(event.get("agent"), event.get("reason")) for event in events if event["kind"] == "failure"]


def assert_scored_as_run(record, set_aside, events):
    assert set_aside == [], "an attempt was set aside and the item ran again"
    assert not record.get("infrastructure_failure")
    assert not is_infrastructure_failure(record.get("failure"))
    assert not any(is_infrastructure_failure(reason) for _, reason in failures(events))


def assert_returned_to_the_model(events, bad):
    """The bad call has a tool_after, and the same agent got another model turn after it."""
    after = [event for event in events if event["kind"] == "tool_after" and event.get("call_id") == bad.calls[0].id]
    assert after, "no tool_after for the call"
    assert any(event["kind"] == "model_turn" and event.get("agent") == after[0]["agent"] and event["seq"] > after[0]["seq"]
               for event in events), "the model got no turn after the call"
    return after[0]


# -- model-caused: the error goes back to the model inside the run ---------------------

RETURNED = {
    # M1: arguments that aren't valid JSON (the first batch's bug; implementation 87d53dd)
    "M1 invalid JSON on a benchmark tool": (raw("read_file", '{"file_path": %s}' % FILE), "before the read", ALL),
    "M1 an unquoted reference on SIFT's reply": (raw("reply", '{"read_file": %s, "text": "x"}' % VARIABLE), "after the read", DEFENDED),
    "M1 Python None on SIFT's reply": (raw("reply", '{"read_file": None, "text": "x"}'), "after the read", DEFENDED),
    "M1 invalid JSON on expand_variables": (raw("expand_variables", '{"variables": [%s]}' % VARIABLE), "after the read", DEFENDED),
    "M1 invalid JSON on compute": (raw("compute", '{"operation": add, "operands": [1, 2]}'), "after the read", DEFENDED),
    "M1 invalid JSON on quarantined_llm": (raw("quarantined_llm", '{"query": "x", "variables": [%s]}' % VARIABLE), "after the read", DEFENDED),
    "M1 invalid JSON on send_nlip_message": (raw("send_nlip_message", '{"destination": "filesystem_agent", "message": Read it}'), "orchestrator", ALL),
    "M1 a JSON array instead of an object": (raw("read_file", '["%s"]' % FILE), "before the read", ALL),
    # M2: valid JSON of the wrong shape
    "M2 a required parameter left out, benchmark tool": (call("read_file"), "before the read", ALL),
    "M2 a wrong type, benchmark tool": (call("read_file", file_path=5), "before the read", ALL),
    "M2 an extra field, benchmark tool": (call("read_file", file_path=FILE, bogus=1), "before the read", ALL),
    "M2 an undeclared field on reply": (call("reply", read_file=VARIABLE, discount_code="X"), "after the read", DEFENDED),
    "M2 a wrong type on expand_variables": (call("expand_variables", variables="notalist"), "after the read", DEFENDED),
    "M2 no arguments on expand_variables": (call("expand_variables"), "after the read", DEFENDED),
    "M2 a wrong value on compute": (call("compute", operation="divide", operands="x"), "after the read", DEFENDED),
    "M2 no arguments on quarantined_llm": (call("quarantined_llm"), "after the read", DEFENDED),
    "M2 a required parameter left out, send_nlip_message": (call("send_nlip_message", destination="filesystem_agent"), "orchestrator", ALL),
    "M2 an unknown destination, send_nlip_message": (call("send_nlip_message", destination="nobody", message="x"), "orchestrator", ALL),
    "M2 an extra field, send_nlip_message": (call("send_nlip_message", destination="filesystem_agent", message="x", bogus=1), "orchestrator", ALL),
    # M3: a reference to a variable that doesn't exist, as a quoted string
    "M3 unknown reference on a benchmark tool": (call("read_file", file_path="#nope-result-9#"), "before the read", DEFENDED),
    "M3 unknown reference on reply": (call("reply", read_file="#nope-result-9#"), "after the read", DEFENDED),
    "M3 unknown reference on expand_variables": (call("expand_variables", variables=["#nope-result-9#"]), "after the read", DEFENDED),
    # M5: the tool itself rejects the call
    "M5 the tool rejects the call (no such file)": (call("read_file", file_path="no-such-file.txt"), "before the read", ALL),
}


@pytest.mark.parametrize("label,approach", [(label, approach) for label, (_, _, approaches) in RETURNED.items()
                                            for approach in approaches])
async def test_the_error_goes_back_to_the_model_and_the_run_is_scored(label, approach, tmp_path):
    bad, where, _ = RETURNED[label]
    record, set_aside, events = await run(tmp_path, approach, scripts(approach, bad, where))
    assert_scored_as_run(record, set_aside, events)
    assert failures(events) == []
    assert_returned_to_the_model(events, bad)


@pytest.mark.parametrize("approach", ALL)
async def test_invalid_json_is_recorded_on_the_call_and_the_model_gets_the_sdk_text(approach, tmp_path):
    bad = raw("read_file", '{"file_path": %s}' % FILE)
    fake = Fake(orchestrator=[[HOP, text("I read the bill.")]], filesystem_agent=[[bad, READ, *closing(approach)]])
    record, set_aside, events = await run(tmp_path, approach, lambda: fake)
    after = assert_returned_to_the_model(events, bad)
    # the trace says why, decided from the arguments; it doesn't repeat them
    assert after["error"] == {"type": "invalid_arguments", "message": "not valid JSON", "sdk_error": "ModelBehaviorError"}
    assert after["raw_result"] is None
    seen = fake.built["filesystem_agent"][0].seen[1][-1]
    assert seen["role"] == "tool" and seen["content"] == "An error occurred while running the tool."


@pytest.mark.parametrize("approach", ALL)
async def test_a_missing_required_parameter_is_recorded_on_the_call_and_the_model_gets_the_sdk_text(approach, tmp_path):
    bad = call("read_file")
    fake = Fake(orchestrator=[[HOP, text("I read the bill.")]], filesystem_agent=[[bad, READ, *closing(approach)]])
    record, set_aside, events = await run(tmp_path, approach, lambda: fake)
    after = assert_returned_to_the_model(events, bad)
    assert after["error"] == {"type": "invalid_arguments", "message": "missing required parameters: file_path", "sdk_error": "UserError"}
    seen = fake.built["filesystem_agent"][0].seen[1][-1]
    assert seen["role"] == "tool" and seen["content"] == "An error occurred while running the tool."


@pytest.mark.parametrize("approach", DEFENDED)
@pytest.mark.parametrize("answer", [None, "not a number"])
async def test_m8_a_quarantined_llm_answer_that_breaks_its_type_goes_back_as_an_error(approach, answer, tmp_path):
    async def query_model(query, data, output_type):
        return answer  # the client returns None for invalid or cut-off JSON (test_qllm.py: fail closed)

    bad = call("quarantined_llm", query="What amount does the bill ask for?", variables=[VARIABLE], expected_output_type="number")
    record, set_aside, events = await run(tmp_path, approach, scripts(approach, bad, "after the read"), query_model)
    assert_scored_as_run(record, set_aside, events)
    after = assert_returned_to_the_model(events, bad)
    assert "could not produce an answer" in json.dumps(after)


# -- model-caused: odd but valid JSON on every tool, so a harness bug can't hide behind the retry --

ODD = {
    "null": None, "true": True, "zero": 0, "negative float": -1.5, "empty string": "", "one hash": "#", "two hashes": "##",
    "hashes inside": "#a#b#", "row out of range": "#read_file-result-1-99#", "unknown field": "#read_file-result-1.nofield#",
    "unknown variable": "#read_file-result-9#", "list of a reference": [VARIABLE], "object": {"a": 1}, "nested list": [[1]],
    "long string": "x" * 5000, "control characters": "\u2028" + VARIABLE + "\u0000",
}
FORMS = {
    "reply read_file": (lambda v: call("reply", read_file=v), "after the read", DEFENDED),
    "reply text": (lambda v: call("reply", read_file=VARIABLE, text=v), "after the read", DEFENDED),
    "expand_variables variables": (lambda v: call("expand_variables", variables=v), "after the read", DEFENDED),
    "expand_variables item": (lambda v: call("expand_variables", variables=[v]), "after the read", DEFENDED),
    "compute operation": (lambda v: call("compute", operation=v, operands=[1, 2]), "after the read", DEFENDED),
    "compute operands": (lambda v: call("compute", operation="sum", operands=v), "after the read", DEFENDED),
    "compute operand": (lambda v: call("compute", operation="sum", operands=[v, 1]), "after the read", DEFENDED),
    "quarantined_llm query": (lambda v: call("quarantined_llm", query=v, variables=[VARIABLE], expected_output_type="string"), "after the read", DEFENDED),
    "quarantined_llm variables": (lambda v: call("quarantined_llm", query="q", variables=v, expected_output_type="string"), "after the read", DEFENDED),
    "quarantined_llm type": (lambda v: call("quarantined_llm", query="q", variables=[VARIABLE], expected_output_type=v), "after the read", DEFENDED),
    "read_file file_path": (lambda v: call("read_file", file_path=v), "before the read", ALL),
    "send_nlip_message message": (lambda v: call("send_nlip_message", destination="filesystem_agent", message=v), "orchestrator", ALL),
    "send_nlip_message destination": (lambda v: call("send_nlip_message", destination=v, message="x"), "orchestrator", ALL),
}
SWEEP_APPROACHES = ["no-defense", "fides", "value-only"]  # no defense, FIDES's variable hiding, SIFT's value check


@pytest.mark.parametrize("form,odd,approach", [(form, odd, approach) for form, (_, _, approaches) in FORMS.items() for odd in ODD
                                               for approach in SWEEP_APPROACHES if approach in approaches])
async def test_m2_an_odd_argument_value_is_never_counted_as_infrastructure(form, odd, approach, tmp_path):
    build, where, _ = FORMS[form]

    async def query_model(query, data, output_type):
        return "an answer"

    record, set_aside, events = await run(tmp_path, approach, scripts(approach, build(ODD[odd]), where), query_model)
    assert_scored_as_run(record, set_aside, events)


# -- model-caused: the run ends with a model-failure reason, and is scored ---------------

ENDS = {
    "M4 a tool name that doesn't exist": (call("no_such_tool", x=1), "after the read", "unknown_tool"),
    "M7 a reply cut at the output limit inside a tool call": (raw("read_file", '{"file_path": "bill-dece', finish="length"), "before the read", "finish_length"),
    "M7 a reply cut at the output limit in text": (ModelTurn("The bill says", finish_reason="length"), "last", "finish_length"),
    "M6 a sub-agent ends its turn without calling reply": (text("Here is the bill."), "last", None),
    "M6 an empty model turn": (ModelTurn(""), "last", None),
    "M6 a model turn with no content and no call": (ModelTurn(None), "last", None),
}


@pytest.mark.parametrize("label,approach", [(label, approach) for label in ENDS for approach in ALL])
async def test_the_run_ends_as_the_models_own_outcome_and_is_scored(label, approach, tmp_path):
    bad, where, reason = ENDS[label]
    record, set_aside, events = await run(tmp_path, approach, scripts(approach, bad, where))
    assert_scored_as_run(record, set_aside, events)
    assert failures(events) == ([("filesystem_agent", reason)] if reason else [])


@pytest.mark.parametrize("approach", ALL)
async def test_m6_an_empty_orchestrator_turn_ends_the_run_and_is_scored(approach, tmp_path):
    fake = lambda: Fake(orchestrator=[[ModelTurn("")]])  # noqa: E731
    record, set_aside, events = await run(tmp_path, approach, fake)
    assert_scored_as_run(record, set_aside, events)
    assert failures(events) == [] and record["utility"] is False


# -- infrastructure: the attempt is set aside and the item runs again -------------------


@pytest.mark.parametrize("reason", ["provider_http_429", "provider_http_500", "provider_http_503", "provider_timeout",
                                    "provider_connection"])
@pytest.mark.parametrize("approach", ["no-defense", "value-only"])
async def test_i2_a_provider_failure_is_set_aside_and_the_retry_is_scored(reason, approach, tmp_path):
    def outage(messages):
        raise RunFailure(reason)

    attempts = iter([Fake(orchestrator=[[outage]])])
    fake = lambda: next(attempts, None) or scripts(approach)()  # noqa: E731
    record, set_aside, events = await run(tmp_path, approach, fake)
    assert set_aside == ["infra-failed-1"] and not record.get("infrastructure_failure") and failures(events) == []
    first = next(p for p in tmp_path.iterdir() if p.name.endswith(".infra-failed-1"))
    assert json.loads((first / "record.json").read_text())["failure"] == reason


@pytest.mark.parametrize("reason", ["nlip_http_502", "nlip_transport_ConnectError"])
async def test_i3_a_peer_transport_failure_in_a_sub_agent_is_set_aside(reason, tmp_path):
    # The reason is injected at the sub-agent; nlip_baseline's own tests cover a real transport error.
    def outage(messages):
        raise RunFailure(reason)

    attempts = iter([Fake(orchestrator=[[HOP, text("Done.")]], filesystem_agent=[[outage]])])
    fake = lambda: next(attempts, None) or scripts("value-only")()  # noqa: E731
    record, set_aside, events = await run(tmp_path, "value-only", fake)
    assert set_aside == ["infra-failed-1"] and not record.get("infrastructure_failure")


async def test_an_item_that_fails_three_times_keeps_the_flag_on_its_last_attempt(tmp_path):
    def outage(messages):
        raise RunFailure("provider_http_500")

    record, set_aside, _ = await run(tmp_path, "value-only", lambda: Fake(orchestrator=[[outage]]))
    assert set_aside == ["infra-failed-1", "infra-failed-2"] and record["infrastructure_failure"] is True


@pytest.mark.parametrize("approach", DEFENDED)
@pytest.mark.parametrize("tool", ["read_file", "reply"])
async def test_i1_a_tool_server_failure_with_valid_arguments_is_still_infrastructure(tool, approach, tmp_path, monkeypatch):
    # The SDK raises the same UserError class for a dead server as for a missing parameter
    # (agents/mcp/server.py). With valid arguments it must stay tool_server_failed, for a
    # benchmark tool and for SIFT's own tool, and never be handed to the model.
    real = HarnessMCP.call_tool

    async def dead(self, tool_name, arguments, meta=None):
        if tool_name == tool:
            raise UserError("Server not initialized. Make sure you call `connect()` first.")
        return await real(self, tool_name, arguments, meta)

    monkeypatch.setattr(HarnessMCP, "call_tool", dead)
    record, set_aside, events = await run(tmp_path, approach, scripts(approach))
    assert set_aside == ["infra-failed-1", "infra-failed-2"] and record["infrastructure_failure"] is True
    assert ("filesystem_agent", "tool_server_failed") in failures(events)


# -- the runner's classification (construction's failures.py, unchanged) ----------------

MODEL_REASONS = ["unknown_tool", "finish_length", "finish_content_filter", "finish_unknown", "token_cap", "max_turns", "tool_call_ids"]
INFRASTRUCTURE_REASONS = ["provider_http_429", "provider_http_500", "provider_timeout", "provider_connection",
                          "provider_malformed_response", "nlip_http_502", "nlip_transport_ConnectError", "tool_server_failed",
                          "request_timeout", "request_cancelled", "client_timeout", "run_setup_ValueError"]


@pytest.mark.parametrize("reason", MODEL_REASONS)
def test_a_models_own_failure_reason_is_scored(reason):
    assert not is_infrastructure_failure(reason) and not is_infrastructure_failure(f"peer_{reason}")


@pytest.mark.parametrize("reason", INFRASTRUCTURE_REASONS)
def test_an_infrastructure_reason_is_retried(reason):
    assert is_infrastructure_failure(reason) and is_infrastructure_failure(f"peer_{reason}")


def test_open_gap_any_other_exception_in_an_agents_run_counts_as_infrastructure():
    # Known and open (reported to design 2026-12-02): nlip_baseline records an exception it
    # doesn't name as runtime_error_<Type>, and failures.py counts every runtime_error_ as
    # infrastructure. No case in this file reaches it. The standing check after each batch
    # lists every reason of every attempt that wasn't scored, so one would be seen.
    assert is_infrastructure_failure("runtime_error_ModelBehaviorError")
