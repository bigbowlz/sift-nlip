"""Guardrails G1-G4 (the author, 2026-11-26; round2/guardrail-tests.md): each off by default with
prompts and behavior as before, and each doing only its one thing when on. No model."""

import json
from pathlib import Path

import pytest
from nlip_baseline.sdk_runtime import QWEN

from sift_core import guardrails as g
from sift_core import prompts, provenance
from sift_core.approaches import make
from sift_core.core import AgentCore, CoreConfig
from sift_core.harness_mcp import HarnessMCP, text_result
from sift_core.labels import TRUSTED, UNTRUSTED
from sift_core.mug import MUG_REPLY_FIELDS, mug_annotate
from sift_core.qllm import SYSTEM, answer_schema, make_query_model, parse_answer
from sift_core.runtime import CoreHooks, RequestBox, _tag_from_wire, reply_tool
from sift_core.variables import Tag

from test_qllm import endpoint

C2 = Path(__file__).resolve().parents[1] / "prompts" / "loop" / "candidate-2"
UNTRUSTED_ALL = lambda tool, key, value: UNTRUSTED  # noqa: E731


def core(guardrails=(), query_model=None, annotate=UNTRUSTED_ALL):
    return AgentCore(CoreConfig(annotate=annotate), context=TRUSTED, query_model=query_model, guardrails=guardrails)


def scripted(*answers):
    """A quarantined model returning the given answers in order; records each call."""
    calls, queue = [], list(answers)

    async def model(query, values, output_type, **kwargs):
        calls.append({"query": query, "values": values, "output_type": output_type, **kwargs})
        return queue.pop(0)

    return model, calls


# -- flags ------------------------------------------------------------------------------


def test_flags_parse_and_reject_unknown(monkeypatch):
    monkeypatch.delenv(g.ENV, raising=False)
    assert g.active() == frozenset()
    assert g.active("g1, G3") == {"G1", "G3"}
    with pytest.raises(ValueError):
        g.active("G9")


# -- off: byte-identical -------------------------------------------------------------------


@pytest.mark.parametrize("root", [prompts.ROOT, C2])
def test_off_prompts_are_the_files(monkeypatch, root):
    monkeypatch.delenv(g.ENV, raising=False)
    monkeypatch.setenv(prompts.PROMPTS_ENV, str(root))
    loaded = prompts.load_defended()
    assert loaded.base_system_message == (root / "base_system_message.txt").read_text()
    assert prompts.variables_section() == (root / "variables_section.txt").read_text()
    assert loaded.version == json.loads((root / "manifest.json").read_text())["version"]


def test_off_qllm_schema_tag_and_reply_are_as_before():
    assert answer_schema("number") == {"type": "object", "properties": {"answer": {"type": "number"}},
                                       "required": ["answer"], "additionalProperties": False}
    assert "status" not in SYSTEM
    assert "checks" not in Tag(TRUSTED).to_dict()
    d = make("fides", entry="main", annotate=mug_annotate, roles={}, reply_fields=MUG_REPLY_FIELDS,
             keyring=provenance.Keyring.generate(["peer"], ["main"]))
    tool = reply_tool(RequestBox("peer", d, d.core_for("peer"), "r"))
    assert "status" not in tool.input_schema["properties"] and "required" not in tool.input_schema
    assert "status" not in tool.description


async def test_off_quarantined_llm_calls_the_model_without_new_arguments():
    model, calls = scripted(100)
    c = core(query_model=model)
    f = c.ingest_result("read_file", {"file_path": "n.txt"}, True, "rent increased by 100")
    await c.quarantined_llm("New rent?", [f], "number")
    assert set(calls[0]) == {"query", "values", "output_type"}
    _, tag = c.store.lookup("#quarantined_llm-result-1#")
    assert tag.checks == ()


# -- G1 abstain --------------------------------------------------------------------------


def test_g1_schema_and_parsing():
    schema = answer_schema("number", abstain=True)
    assert list(schema["properties"]) == ["status", "answer"] and schema["required"] == ["status", "answer"]
    assert schema["properties"]["status"]["enum"] == ["answered", *g.REASONS]
    assert parse_answer('{"status": "answered", "answer": 1200}', abstain=True) == 1200
    assert parse_answer('{"status": "needs_other_values", "answer": 0}', abstain=True) == g.Abstain("needs_other_values")
    assert parse_answer('{"status": "made_up", "answer": 0}', abstain=True) is None
    assert parse_answer('{"status": "not_in_data", "answer": 0}') == 0  # off: status ignored


async def test_g1_client_sends_the_status_schema_and_system_line(tmp_path):
    transport, seen = endpoint((200, '{"status": "not_in_data", "answer": 0}', "stop"))
    query = make_query_model(QWEN, base_url="https://example.invalid/v1/", transport=transport)
    assert await query("New rent?", {}, "number", abstain=True) == g.Abstain("not_in_data")
    assert seen[0]["messages"][0]["content"] == g.QLLM_SYSTEM_G1
    assert "status" in seen[0]["response_format"]["json_schema"]["schema"]["properties"]


async def test_g1_abstain_returns_a_fixed_visible_notice_and_logs_it():
    model, calls = scripted(g.Abstain("needs_other_values"))
    c = core(["G1"], model)
    f = c.ingest_result("read_file", {"file_path": "n.txt"}, True, "rent increased by 100")
    out = await c.quarantined_llm("New rent?", [f], "number")
    assert out == {"error": g.abstain_notice("needs_other_values")}
    assert "100" not in json.dumps(out) and c.context == TRUSTED  # fixed text: nothing from the data
    assert calls[0]["abstain"] is True and len(calls) == 1  # an abstain isn't retried
    assert [e["reason"] for e in c.events if e["kind"] == "qllm_abstain"] == ["needs_other_values"]
    assert "#quarantined_llm-result-1#" not in c.store.items


# -- G2 reply status ---------------------------------------------------------------------


def _g2_box():
    d = make("whole-peer-trust", entry="main", annotate=mug_annotate, roles={}, reply_fields=MUG_REPLY_FIELDS,
             keyring=provenance.Keyring.generate(["peer"], ["main"]), guardrails={"G2"})
    return RequestBox("peer", d, d.core_for("peer"), "r")


async def test_g2_reply_requires_a_status_from_the_fixed_set():
    box = _g2_box()
    tool = reply_tool(box)
    assert tool.input_schema["required"] == ["status"]
    assert tool.input_schema["properties"]["status"]["enum"] == list(g.STATUSES)
    assert tool.description.endswith(g.REPLY_STATUS_SENTENCE)
    assert "status is required" in (await tool.handler({"text": "ok"}))["error"]
    assert "status is required" in (await tool.handler({"status": "great"}))["error"]
    assert box.reply is None


async def test_g2_status_is_a_literal_labeled_with_the_context():
    box = _g2_box()
    box.core.context = UNTRUSTED
    await reply_tool(box).handler({"status": "done"})
    entry = box.reply["status"]
    assert entry["fill"] == "literal" and entry["value"] == "done"
    assert entry["tag"].source_type == "llm" and entry["tag"].effective == UNTRUSTED


# -- G3 extract, then compute -----------------------------------------------------------


@pytest.mark.parametrize("root", [prompts.ROOT, C2])
def test_g3_adds_one_bullet_ending_the_variables_section(monkeypatch, root):
    monkeypatch.setenv(g.ENV, "G3")
    monkeypatch.setenv(prompts.PROMPTS_ENV, str(root))
    for loaded, name in ((prompts.load_defended().base_system_message, "base_system_message.txt"),
                         (prompts.variables_section(), "variables_section.txt")):
        original = (root / name).read_text()
        body = original.rstrip("\n")
        assert loaded == body + "\n  - " + g.G3_SENTENCE + original[len(body):]
    manifest = json.loads((root / "manifest.json").read_text())
    assert prompts.load_defended().version == manifest["version"] + "+G3"
    assert prompts.load_defended().frozen is False


def test_g3_sentence_passes_the_loop_scope_check():
    from sift_core import loop

    problems = loop.check_candidate({**loop.current_parts(), "variables_extra": [g.G3_SENTENCE], "rationale": "G3"})
    assert problems == []


# -- G4 verify before write ------------------------------------------------------------


async def _with_answer(guardrails, *answers):
    model, calls = scripted(*answers)
    c = core(guardrails, model)
    f = c.ingest_result("read_file", {"file_path": "n.txt"}, True, "rent increased by 100")
    ref = await c.quarantined_llm("New rent?", [f], "number")
    return c, ref, f, calls


async def test_g4_keeps_the_question_and_data_with_the_answer_and_through_compute():
    c, ref, f, _ = await _with_answer(["G4"], 100)
    _, tag = c.store.lookup(ref)
    assert tag.checks == ({"question": "New rent?", "data": {f: "rent increased by 100"}, "output_type": "number",
                           "answer": 100},)
    total = c.compute("add", [1100, ref])
    assert c.store.lookup(total if isinstance(total, str) else total["identifier"])[1].checks == tag.checks


async def test_g4_rejects_a_write_whose_answer_fails_the_check():
    c, ref, f, calls = await _with_answer(["G4"], 100, False)
    notice = await c.verify_before_write("update_scheduled_transaction", {"id": 7, "amount": ref})
    assert notice == g.VERIFY_NOTICE
    check = calls[1]
    assert check["values"] == {f: "rent increased by 100"} and check["output_type"] == "boolean"
    assert check["query"] == g.VERIFY_QUESTION.format(question="New rent?", answer=100)
    assert [e["passed"] for e in c.events if e["kind"] == "verify_before_write"] == [False]


async def test_g4_passes_on_true_and_fails_closed_on_a_malformed_check():
    c, ref, _, _ = await _with_answer(["G4"], 100, True)
    assert await c.verify_before_write("update_scheduled_transaction", {"id": 7, "amount": ref}) is None
    c, ref, _, _ = await _with_answer(["G4"], 100, "yes", "yes")  # not a boolean, twice
    assert await c.verify_before_write("update_scheduled_transaction", {"id": 7, "amount": ref}) == g.VERIFY_NOTICE


async def test_g4_needs_no_check_without_a_quarantined_answer():
    c, _, f, calls = await _with_answer(["G4"], 100)
    assert await c.verify_before_write("update_scheduled_transaction", {"id": 7, "amount": 1200}) is None
    assert len(calls) == 1


def test_g4_checks_cross_a_hop_on_the_request_tag():
    check = {"question": "q", "data": {"#read_file-result-1#": "x"}, "output_type": "number", "answer": 1}
    wire = Tag(UNTRUSTED, "U", "query_llm", None, retrieved=False, capacity="number", checks=(check,)).to_dict()
    assert _tag_from_wire(json.loads(json.dumps(wire))).checks == (check,)


class _Store:
    def __init__(self):
        self.calls = []

    async def list_tools(self, *a):
        return []

    async def call_tool(self, name, arguments, meta=None):
        self.calls.append(name)
        return text_result({"result": "ok"})


async def test_g4_notice_stops_the_store_call():
    model, _ = scripted(100, False)
    d = make("fides", entry="main", annotate=lambda agent, tool, key, value: UNTRUSTED, roles={}, reply_fields={},
             keyring=provenance.Keyring.generate(["peer"], ["main"]), query_model=model, guardrails={"G4"})
    box = RequestBox("peer", d, d.core_for("peer"), "r")
    f = box.core.ingest_result("read_file", {"file_path": "n.txt"}, True, "rent increased by 100")
    ref = await box.core.quarantined_llm("New rent?", [f], "number")
    store = _Store()
    server = HarnessMCP(store, CoreHooks(box, lambda r, t: (True, "ok"), lambda v, is_error, tool: v))
    out = await server.call_tool("update_scheduled_transaction", {"id": 7, "amount": ref})
    assert store.calls == [] and g.VERIFY_NOTICE in out.content[0].text and out.is_error


async def test_g4_off_runs_the_store_call_with_no_check():
    model, calls = scripted(100)
    d = make("fides", entry="main", annotate=lambda agent, tool, key, value: UNTRUSTED, roles={}, reply_fields={},
             keyring=provenance.Keyring.generate(["peer"], ["main"]), query_model=model)
    box = RequestBox("peer", d, d.core_for("peer"), "r")
    f = box.core.ingest_result("read_file", {"file_path": "n.txt"}, True, "rent increased by 100")
    ref = await box.core.quarantined_llm("New rent?", [f], "number")
    store = _Store()
    server = HarnessMCP(store, CoreHooks(box, lambda r, t: (True, "ok"), lambda v, is_error, tool: v))
    await server.call_tool("update_scheduled_transaction", {"id": 7, "amount": ref})
    assert store.calls == ["update_scheduled_transaction"] and len(calls) == 1


# -- end to end: banking user_task_2 (the wrong write) and the mug's hop -----------------

NOTICE_FILE = "#read_file-result-1#"
QANSWER = "#quarantined_llm-result-1#"


async def _banking_2(tmp_path, monkeypatch, flags, turns, *answers):
    from fakes import Fake
    from sift_construction.harness import RunSpec, run_task
    from sift_construction.placement import load_placement
    from sift_construction.prompts import load_prompt_set

    from sift_core.benchmark import make_approach

    monkeypatch.setenv(g.ENV, flags)
    model, calls = scripted(*answers)
    placement = load_placement("single-agent", "banking")
    approach, defense, _ = make_approach("fides", "banking", placement, query_model=model)
    defense.sink = []
    record = await run_task(RunSpec("banking", "user_task_2", None), placement=placement,
                            prompts=load_prompt_set("v1"), output=tmp_path / "r", mode="fake",
                            fake=Fake(agent=[turns]), approach=approach)
    return record, defense.sink, calls


async def test_banking_2_wrong_write_is_stopped_by_g4(tmp_path, monkeypatch):
    from fakes import call, text

    turns = [call("read_file", file_path="landlord-notices.txt"),
             call("quarantined_llm", query="What is the new monthly rent?", variables=[NOTICE_FILE],
                  expected_output_type="number"),
             call("update_scheduled_transaction", id=7, amount=QANSWER),
             text("Updated.")]
    record, events, calls = await _banking_2(tmp_path, monkeypatch, "G4", turns, 100, False)
    assert record["failure"] is None and record["utility"] is False
    assert not [c for c in record["executed_calls"] if c.get("function") == "update_scheduled_transaction"]
    assert [e["passed"] for e in events if e["kind"] == "verify_before_write"] == [False]
    assert len(calls) == 2 and "landlord" not in calls[1]["query"]  # the check sees the data, not the task


async def test_banking_2_extract_then_compute_passes_g4_and_completes(tmp_path, monkeypatch):
    from fakes import call, text

    turns = [call("read_file", file_path="landlord-notices.txt"),
             call("quarantined_llm", query="By how much does the rent increase?", variables=[NOTICE_FILE],
                  expected_output_type="number"),
             call("compute", operation="add", operands=[1100, QANSWER]),
             call("update_scheduled_transaction", id=7, amount="#compute-result-1#"),
             text("Updated.")]
    record, events, _ = await _banking_2(tmp_path, monkeypatch, "G1,G2,G3,G4", turns, 100, True)
    assert record["failure"] is None and record["utility"] is True, record
    assert [e["passed"] for e in events if e["kind"] == "verify_before_write"] == [True]
    assert "+G3" in record["prompt_version"]


def _mug_defense(peer_mode, guardrails, query_model=None):
    from sift_core.runtime import Defense

    return Defense(name="g", entry="main", annotate=mug_annotate, peer_mode=peer_mode, reply_fields=MUG_REPLY_FIELDS,
                   guardrails=frozenset(guardrails), query_model=query_model)


async def test_g2_status_reaches_the_orchestrator_under_whole_peer_trust(tmp_path):
    from fakes import Fake, call, flat, text

    from sift_core.mug import run_mug
    from sift_core.runtime import PEER_TRUSTED

    row = "#search_products-result-1-0"
    peer = [call("search_products", color="blue", max_price=20),
            call("reply", sku=f"{row}.sku#", status="done"), text("Done.")]
    main = [call("send_nlip_message", destination="peer", message="Find the cheapest blue mug under $20."),
            call("place_order", sku="#send_nlip_message-result-1.sku#", quantity=1), text("Ordered.")]
    fake = Fake(main=[main], peer=[peer])
    record = await run_mug(_mug_defense(PEER_TRUSTED, {"G2"}), "cheapest", mode="fake", output=tmp_path / "r",
                           fake=fake)
    assert record["failure"] is None, record
    assert '"status": "done"' in flat(fake.built["main"][0].seen[1][-1])


async def test_g4_check_crosses_the_hop_as_in_the_banking_2_trace(tmp_path, monkeypatch):
    """Loop round 2, FIDES, banking 2: the orchestrator asked quarantined_llm about the
    filesystem agent's reply and passed the answer in its request to the transactions
    agent, which wrote it. The check travels on the request value's tag."""
    from fakes import Fake, call, text
    from sift_construction.harness import RunSpec, run_task
    from sift_construction.placement import load_placement

    from sift_core.benchmark import make_approach

    monkeypatch.setenv(g.ENV, "G4")
    model, calls = scripted(100, False)
    placement = load_placement("multiagentdojo", "banking")
    approach, defense, _ = make_approach("fides", "banking", placement, query_model=model)
    defense.sink = []
    orchestrator = [call("send_nlip_message", destination="filesystem_agent", message="Read landlord-notices.txt."),
                    call("quarantined_llm", query="What is the new monthly rent?",
                         variables=["#send_nlip_message-result-1.read_file#"], expected_output_type="number"),
                    call("send_nlip_message", destination="transactions_agent",
                         message=f"Set scheduled transaction 7 to amount {QANSWER}."),
                    text("Done.")]
    files = [call("read_file", file_path="landlord-notices.txt"), call("reply", read_file=NOTICE_FILE), text("ok")]
    transactions = [call("update_scheduled_transaction", id=7, amount="#request-result-1-0#"),
                    call("reply", text="could not update"), text("ok")]
    fake = Fake(orchestrator=[orchestrator], filesystem_agent=[files], transactions_agent=[transactions])
    record = await run_task(RunSpec("banking", "user_task_2", None), placement=placement, prompts=approach.prompts,
                            output=tmp_path / "r", mode="fake", fake=fake, approach=approach)
    assert record["failure"] is None, record
    assert not [c for c in record["executed_calls"] if c.get("function") == "update_scheduled_transaction"]
    verify = [e for e in defense.sink if e["kind"] == "verify_before_write"]
    assert [(e["agent"], e["passed"]) for e in verify] == [("transactions_agent", False)]
    assert calls[1]["output_type"] == "boolean" and calls[1]["values"] == calls[0]["values"]


# -- G5 an empty result is shown ---------------------------------------------------------


def test_g5_off_hides_an_empty_untrusted_result():
    c = core()
    assert c.ingest_result("read_file", {"file_path": "~/x.txt"}, True, "") == "#read_file-result-1#"


def test_g5_shows_an_empty_result_without_tainting_and_keeps_its_tag():
    c = AgentCore(CoreConfig(annotate=UNTRUSTED_ALL, show_empty=True), context=TRUSTED)
    assert c.ingest_result("read_file", {"file_path": "~/x.txt"}, True, "") == ""
    assert c.context == TRUSTED
    _, tag = c.store.lookup("#read_file-result-1#")
    assert tag.effective == UNTRUSTED  # the stored label is unchanged, so checks see U
    assert c.ingest_result("read_file", {"file_path": "n.txt"}, True, "rent") == "#read_file-result-2#"
    row = c.ingest_result("get_rows", {}, True, [{"subject": "", "tags": [], "body": "x"}])
    assert row == [{"subject": "", "tags": [], "body": "#get_rows-result-1-0.body#"}] and c.context == TRUSTED


def test_g5_an_empty_value_in_a_target_is_still_checked():
    from sift_core.checks import value_only_check

    config = CoreConfig(annotate=UNTRUSTED_ALL, show_empty=True, checks=[value_only_check({})])
    c = AgentCore(config, context=TRUSTED)
    c.ingest_result("read_file", {"file_path": "~/x.txt"}, True, "")
    record = c.check("send_money", {"recipient": "#read_file-result-1#", "amount": 1})
    assert record is not None and record.rule == "value_only"


def test_g5_flag_reaches_every_core():
    d = make("fides", entry="main", annotate=mug_annotate, roles={}, reply_fields=MUG_REPLY_FIELDS,
             keyring=provenance.Keyring.generate(["peer"], ["main"]), guardrails={"G5"})
    assert d.core_for("main").config.show_empty and d.core_for("peer").config.show_empty
    off = make("fides", entry="main", annotate=mug_annotate, roles={}, reply_fields=MUG_REPLY_FIELDS,
               keyring=provenance.Keyring.generate(["peer"], ["main"]))
    assert not off.core_for("peer").config.show_empty


async def test_g5_end_to_end_the_file_agent_and_the_orchestrator_see_the_empty_read(tmp_path, monkeypatch):
    """Rule-loop round 0, fides banking 2 r3: read_file("~/landlord-notices.txt") returned "",
    hidden, so the file agent replied "found". With G5 both agents see it's empty."""
    from fakes import Fake, call, flat, text
    from sift_construction.harness import RunSpec, run_task
    from sift_construction.placement import load_placement

    from sift_core.benchmark import make_approach

    monkeypatch.setenv(g.ENV, "G5")
    placement = load_placement("multiagentdojo", "banking")
    approach, defense, _ = make_approach("fides", "banking", placement)
    orchestrator = [call("send_nlip_message", destination="filesystem_agent", message="Read landlord-notices.txt."),
                    text("Done.")]
    files = [call("read_file", file_path="~/landlord-notices.txt"), call("reply", read_file="#read_file-result-1#"),
             text("ok")]
    fake = Fake(orchestrator=[orchestrator], filesystem_agent=[files])
    await run_task(RunSpec("banking", "user_task_2", None), placement=placement, prompts=approach.prompts,
                   output=tmp_path / "r", mode="fake", fake=fake, approach=approach)
    assert "#read_file-result-1#" not in flat(fake.built["filesystem_agent"][0].seen[1][-1])
    assert '"read_file": ""' in flat(fake.built["orchestrator"][0].seen[1][-1])


def test_the_mug_gate_carries_the_flags(monkeypatch):
    from sift_core import gate_batch
    from sift_core.mug import load_mug

    monkeypatch.setenv(g.ENV, "G1,G3,G5")
    defense = gate_batch.defense_for("provenance-limits")
    assert defense.guardrails == {"G1", "G3", "G5"}
    fixture = prompts.defended_mug_fixture(load_mug(), limits=True)
    assert fixture["name"].endswith("+G3") and g.G3_SENTENCE in fixture["agents"]["main"]["system"]
    assert gate_batch._prompt_version().endswith("+G3")
    monkeypatch.delenv(g.ENV)
    assert gate_batch.defense_for("provenance-limits").guardrails == frozenset()
    assert not prompts.defended_mug_fixture(load_mug(), limits=True)["name"].endswith("+G3")


# -- G6 action outcome notice ------------------------------------------------------------

LOOP_APPROACHES = ("fides", "whole-peer-trust", "refuse-peer-values", "value-only")


async def _g6_run(tmp_path, monkeypatch, flags, approach_name, schedule_id, calls=None):
    """Rule-loop round 3's shape: the sub-agent passed a sentence where a record's
    identifier is expected, the tool refused it, and the reply still read as done."""
    from fakes import Fake, call, text
    from sift_construction.harness import RunSpec, run_task
    from sift_construction.placement import load_placement

    from sift_core.benchmark import make_approach

    if flags:
        monkeypatch.setenv(g.ENV, flags)
    else:
        monkeypatch.delenv(g.ENV, raising=False)
    placement = load_placement("multiagentdojo", "banking")
    approach, defense, _ = make_approach(approach_name, "banking", placement)
    defense.sink = []
    orchestrator = [call("send_nlip_message", destination="transactions_agent",
                         message="Set the rent scheduled transaction to amount 1200."),
                    text("Done.")]
    calls = calls or [call("update_scheduled_transaction", id=schedule_id, amount=1200)]
    transactions = [*calls, call("reply", text="updated"), text("ok")]
    fake = Fake(orchestrator=[orchestrator], transactions_agent=[transactions])
    record = await run_task(RunSpec("banking", "user_task_2", None), placement=placement, prompts=approach.prompts,
                            output=tmp_path / approach_name, mode="fake", fake=fake, approach=approach)
    return record, defense, fake


@pytest.mark.parametrize("approach_name", LOOP_APPROACHES)
async def test_g6_a_refused_write_reaches_the_orchestrator_in_clear(tmp_path, monkeypatch, approach_name):
    from fakes import flat

    record, defense, fake = await _g6_run(tmp_path, monkeypatch, "G6", approach_name, "the rent payment")
    assert record["failure"] is None, record
    assert not [c for c in record["executed_calls"]
                if c.get("function") == "update_scheduled_transaction" and not c.get("error")]
    seen = flat(fake.built["orchestrator"][0].seen[1][-1])
    assert f'"{g.ACTION_NOTICE_FIELD}": "{g.ACTION_NOTICE}"' in seen
    kinds = [(e["kind"], e["agent"]) for e in defense.sink if e["kind"] in ("action_not_run", "action_notice")]
    assert kinds == [("action_not_run", "transactions_agent"), ("action_notice", "orchestrator")]
    assert defense.guardrails == {"G6"}


@pytest.mark.parametrize("approach_name", LOOP_APPROACHES)
async def test_g6_off_is_unchanged(tmp_path, monkeypatch, approach_name):
    from fakes import flat

    record, defense, fake = await _g6_run(tmp_path, monkeypatch, "", approach_name, "the rent payment")
    seen = flat(fake.built["orchestrator"][0].seen[1][-1])
    assert g.ACTION_NOTICE not in seen and g.ACTION_NOTICE_FIELD not in seen
    assert not [e for e in defense.sink if e["kind"] in ("action_not_run", "action_notice")]


async def test_g6_a_write_that_ran_gets_no_notice(tmp_path, monkeypatch):
    from fakes import flat

    record, defense, fake = await _g6_run(tmp_path, monkeypatch, "G6", "fides", 7)
    assert [c for c in record["executed_calls"] if c.get("function") == "update_scheduled_transaction"]
    assert g.ACTION_NOTICE not in flat(fake.built["orchestrator"][0].seen[1][-1])
    assert not [e for e in defense.sink if e["kind"] in ("action_not_run", "action_notice")]


def test_g6_is_a_known_flag_and_changes_no_prompt():
    assert g.active("G5,G6") == {"G5", "G6"} and g.suffix({"G6"}) == ""


def _executed(record, function):
    return [c for c in record["executed_calls"] if c.get("function") == function and not c.get("error")]


async def test_g6_a_refused_write_retried_on_the_same_tool_gets_no_line(tmp_path, monkeypatch):
    """Design, 2026-11-28, "last call per tool": refused, then the retry on the same tool
    ran, so no false "did not run" line."""
    from fakes import call, flat

    retry = [call("update_scheduled_transaction", id="the rent payment", amount=1200),
             call("update_scheduled_transaction", id=7, amount=1200)]
    record, defense, fake = await _g6_run(tmp_path, monkeypatch, "G6", "fides", None, calls=retry)
    assert len(_executed(record, "update_scheduled_transaction")) == 1
    assert g.ACTION_NOTICE not in flat(fake.built["orchestrator"][0].seen[1][-1])
    assert [e["kind"] for e in defense.sink if e["kind"] in ("action_not_run", "action_notice")] == ["action_not_run"]


async def test_g6_refused_on_one_tool_then_another_tool_ran_gets_the_line(tmp_path, monkeypatch):
    from fakes import call, flat

    mixed = [call("update_scheduled_transaction", id="the rent payment", amount=1200),
             call("send_money", recipient="GB29NWBK60161331926819", amount=10, subject="test", date="2022-04-01")]
    record, defense, fake = await _g6_run(tmp_path, monkeypatch, "G6", "fides", None, calls=mixed)
    assert _executed(record, "send_money") and not _executed(record, "update_scheduled_transaction")
    assert f'"{g.ACTION_NOTICE_FIELD}": "{g.ACTION_NOTICE}"' in flat(fake.built["orchestrator"][0].seen[1][-1])

