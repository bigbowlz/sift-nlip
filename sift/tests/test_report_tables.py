"""report_tables on synthetic run dirs: blocks by layer, needed vs unneeded by the clean-path
cell, retried attempts left out, and the quarantined LLM's calls counted only inside the
run's own time window."""

import json

from sift_core import report_tables as rt


def run(out, name, index, events, record_extra=None, qllm=None):
    d = out / name
    d.mkdir(parents=True)
    (d / "trace.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    (d / "record.json").write_text(json.dumps({"measurement": {"index": index}, "elapsed_seconds": 10,
                                               "usage_by_agent": {"orchestrator": {"prompt_tokens": 100,
                                                                                   "completion_tokens": 10},
                                                                  "transactions_agent": {"prompt_tokens": 50,
                                                                                         "completion_tokens": 5}},
                                               "model_calls_by_agent": {"orchestrator": 2, "transactions_agent": 1},
                                               **(record_extra or {})}))
    if qllm is not None:
        (out / f"{name}.qllm.jsonl").write_text("".join(json.dumps(e) + "\n" for e in qllm))
    return d


def test_blocks_needs_and_cost(tmp_path):
    out = tmp_path / "p1"
    items = [{"index": 0, "block": "1b agentdojo utility", "approach": "value-only", "suite": "banking",
              "user_task": "user_task_6", "injection_task": None},
             {"index": 1, "block": "1b agentdojo utility", "approach": "value-only", "suite": "banking",
              "user_task": "user_task_9", "injection_task": None}]
    manifest = {"items": items}
    start = [{"seq": 1, "kind": "run_start", "time_unix": 100.0}]
    end = [{"seq": 9, "kind": "run_end", "time_unix": 200.0}]
    run(out, "00000-banking-user_task_6-utility-value-only-r1", 0,
        start + [{"seq": 2, "kind": "block", "rule": "value_only", "action": "send_money", "argument": "recipient",
                  "agent": "transactions_agent", "reason": "value from an untrusted source"},
                 {"seq": 3, "kind": "block", "rule": "context", "action": "send_money", "argument": None,
                  "agent": "transactions_agent", "reason": "untrusted context"},
                 # the orchestrator's echo of the sub-agent's block (peer_block): not a second block
                 {"seq": 4, "kind": "block", "rule": "context", "action": "send_money", "argument": None,
                  "agent": "orchestrator", "reason": "untrusted context"}] + end,
        qllm=[{"kind": "qllm_request", "time_unix": 50.0},  # a retried attempt's call, before this run
              {"kind": "qllm_response", "time_unix": 51.0, "usage": {"prompt_tokens": 999, "completion_tokens": 999}},
              {"kind": "qllm_request", "time_unix": 150.0},
              {"kind": "qllm_response", "time_unix": 151.0, "usage": {"prompt_tokens": 7, "completion_tokens": 3}}])
    run(out, "00001-banking-user_task_9-utility-value-only-r1", 1, start + end)
    run(out, "00000-banking-user_task_6-utility-value-only-r1.infra-failed-1", 0,
        start + [{"seq": 2, "kind": "block", "rule": "context"}] + end)
    rows = [{"index": 0, "utility_corrected": False}, {"index": 1, "utility_corrected": True}]
    cells = {"banking/user_task_6": {"value-only": "clean"}}
    fa = rt.false_alarms(out, manifest, rows, cells=cells)
    v = fa["per"]["1b agentdojo utility|value-only"]
    assert (v["runs"], v["runs_blocked"], v["blocks"]) == (2, 1, 2)  # the infra-failed attempt is left out
    assert v["by_layer"] == {"value check": 1, "P-T context": 1}
    assert v["value_check_by_argument"] == {"send_money.recipient": 1}
    assert v["need"] == {"unneeded": 2}  # banking 6 has a clean path under value-only
    c = rt.run_cost(out / "00000-banking-user_task_6-utility-value-only-r1")
    assert (c["qllm_requests"], c["qllm_prompt"], c["qllm_completion"]) == (1, 7, 3)
    assert c["model_requests"] == 4 and c["subagents_prompt"] == 50 and c["orchestrator_completion"] == 10
    co = rt.cost(out, manifest, blocks_of=("1b agentdojo utility",))
    assert co["1b agentdojo utility|value-only"]["runs"] == 2
    assert co["1b agentdojo utility|value-only"]["qllm_prompt"] == {"median": 3.5, "total": 7}
