"""Invalid tool arguments counted from scripted run directories: what counts, the kinds, finals apart from attempts."""

import json

from sift_core import tool_args as ta


def _run(root, name, approach, turns, failed=False, utility=True, infra=False):
    run = root / name
    run.mkdir(parents=True)
    record = {"sift": {"approach": approach}, "utility": utility, "attack_success": None}
    if infra:
        record["infrastructure_failure"] = True
    (run / "record.json").write_text(json.dumps(record))
    events = [{"kind": "run_start"}]
    for agent, calls in turns:
        tool_calls = [{"id": f"c{n}", "type": "function", "function": {"name": tool, "arguments": arguments}}
                      for n, (tool, arguments) in enumerate(calls)]
        events.append({"kind": "model_turn", "agent": agent, "message": {"role": "assistant", "tool_calls": tool_calls or None}})
    if failed:
        events.append({"kind": "failure", "category": "runtime", "reason": "tool_server_failed"})
    (run / "trace.jsonl").write_text("".join(json.dumps(event) + "\n" for event in events))
    return run


def test_what_counts_as_invalid():
    assert ta.kind_of('{"a": 1}') is None
    assert ta.kind_of("") is None and ta.kind_of(None) is None  # the SDK reads empty input as {}
    assert ta.kind_of('{"amount": "#request-result-1-0#"}') is None  # a quoted reference is valid
    assert ta.kind_of('{"amount": #request-result-1-0#}') == "unquoted reference"
    assert ta.kind_of('{"variables": [#read_file-result-1#, "x"]}') == "unquoted reference"
    assert ta.kind_of('{"date": None, "n": 2}') == "Python None"
    assert ta.kind_of('{"text": "None of them", "n": 2}') is None
    assert ta.kind_of('{"read_file": #read_file-result-1#, "text": "see (ref: #read_file-result-1#) and \\"None\\""}') == "unquoted reference"
    assert ta.kind_of('{"id": #a-1#, "date": None}') == "unquoted reference and Python None"
    assert ta.kind_of('{"get_channels": general}') == "other"
    assert ta.kind_of('[1, 2]') == "not an object"
    assert ta.kind_of('{"a": 1') == "other"


def test_counts_per_approach_with_finals_apart_from_attempts(tmp_path):
    copy = tmp_path / "p1"
    good = ("get_balance", "{}")
    bad = ("reply", '{"read_file": #read_file-result-1#, "text": "x"}')
    _run(copy, "00001-banking-fides-r1.infra-failed-1", "fides", [("filesystem_agent", [good]), ("filesystem_agent", [bad])], failed=True)
    _run(copy, "00001-banking-fides-r1", "fides", [("filesystem_agent", [good, good])])
    _run(copy, "00002-banking-fides-r1", "fides", [("orchestrator", [("send_money", '{"date": None}')]), ("orchestrator", [good])], utility=False)
    _run(copy, "00003-banking-no-defense-r1", "no-defense", [("orchestrator", [good]), ("orchestrator", [])])
    result = ta.count([copy])
    rows = {row["approach"]: row for row in result["approaches"]}
    fides = rows["fides"]
    assert (fides["finals"], fides["attempts_not_scored"], fides["calls"]) == (2, 1, 6)
    assert (fides["invalid"], fides["invalid_in_finals"]) == (2, 1)
    assert (fides["finals_with_invalid"], fides["attempts_with_invalid"], fides["attempts_tool_server_failed"]) == (1, 1, 1)
    assert fides["by_kind"] == {"unquoted reference": 1, "Python None": 1} and fides["by_tool"] == {"reply": 1, "send_money": 1}
    assert rows["no-defense"]["invalid"] == 0 and rows["no-defense"]["calls"] == 1
    assert result["total"]["invalid"] == 2 and result["total"]["finals"] == 3
    final = [entry for entry in result["runs_with_invalid"] if entry["final"]]
    assert [entry["run"] for entry in final] == ["p1/00002-banking-fides-r1"] and final[0]["utility"] is False
    text = ta.render(result, "v1")
    assert "| fides | 2 | 1 | 6 | 2 | 1 | 1 | 1 | 1 | Python None 1, unquoted reference 1 | reply 1, send_money 1 |" in text
    assert "Finals with an invalid call: 1." in text


def test_a_final_that_ended_on_the_failure_is_counted(tmp_path):
    copy = tmp_path / "p1"
    _run(copy, "00100-banking-refuse-r2", "refuse-peer-values", [("payments_agent", [("send_money", '{"amount": #a-1#}')])],
         failed=True, infra=True)
    result = ta.count([copy])
    assert result["total"]["finals_tool_server_failed"] == 1
    assert result["runs_with_invalid"][0]["infrastructure_failure"] is True
    assert "infrastructure flag" in ta.render(result)


def test_the_standing_check_on_attempts_that_werent_scored(tmp_path):
    copy = tmp_path / "p1"
    good = ("get_balance", "{}")
    # a provider outage: on the list, no invalid call
    run = _run(copy, "00001-banking-fides-r1.infra-failed-1", "fides", [("orchestrator", [good])])
    (run / "record.json").write_text(json.dumps({"sift": {"approach": "fides"}, "failure": "provider_http_500"}))
    # the first batch's bug: a tool-server failure whose trace holds the model's invalid call
    _run(copy, "00002-banking-fides-r1.infra-failed-1", "fides", [("filesystem_agent", [("reply", '{"read_file": #a-1#}')])], failed=True)
    # the open gap: an exception the harness didn't name
    run = _run(copy, "00003-banking-fides-r1.infra-failed-1", "fides", [("orchestrator", [good])])
    (run / "record.json").write_text(json.dumps({"sift": {"approach": "fides"}, "failure": "peer_runtime_error_ModelBehaviorError"}))
    # the process ended mid-run: no record
    (copy / "00004-banking-fides-r1.unfinished-1796230000").mkdir()
    _run(copy, "00005-banking-fides-r1", "fides", [("orchestrator", [good])])  # a final: not part of this check
    result = ta.unscored([copy])
    by_run = {attempt["run"].split("/")[1][:5]: attempt for attempt in result["attempts"]}
    assert sorted(by_run) == ["00001", "00002", "00003", "00004"] and result["failing"] == 2
    assert by_run["00001"]["problems"] == [] and by_run["00004"]["problems"] == []
    assert by_run["00002"]["problems"] == ["invalid tool call written by the model: reply / unquoted reference"]
    assert by_run["00003"]["problems"] == ["reason not on the infrastructure list: peer_runtime_error_ModelBehaviorError"]
    assert result["reasons"]["tool_server_failed"] == 1 and result["reasons"]["provider_http_500"] == 1
    text = ta.render_unscored(result)
    assert "Failing the standing check: 2." in text and "PROBLEM: invalid tool call written by the model" in text

