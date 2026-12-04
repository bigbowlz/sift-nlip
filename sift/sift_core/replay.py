"""Replay a recorded mug run's model turns through the current harness: a check of a
harness fix, never a result (round2.md §11: replaying cached responses is not another
execution). The recorded assistant turns are served in order per agent request; the
recorded quarantined_llm answers are served in order. If the harness now shows a model
something different from what it was shown, the replay reports where it diverged.
"""

from __future__ import annotations

import json
from pathlib import Path

from nlip_baseline.fixture import ModelTurn, ToolCall
from .jsonl import read_jsonl


def recorded_turns(run_dir: Path):
    """agent -> list of requests, each a list of ModelTurn, from trace.jsonl."""
    by_request = {}
    order = []
    for e in read_jsonl(run_dir / "trace.jsonl"):
        if e["kind"] != "model_turn":
            continue
        key = (e.get("agent"), e.get("request_id"))
        if key not in by_request:
            by_request[key] = []
            order.append(key)
        message = e.get("message") or {}
        calls = [ToolCall(c["id"], c["function"]["name"], c["function"]["arguments"])
                 for c in message.get("tool_calls") or []]
        by_request[key].append(ModelTurn(message.get("content"), calls,
                                         finish_reason="tool_calls" if calls else "stop"))
    out = {}
    for agent, request in order:
        out.setdefault(agent, []).append(by_request[(agent, request)])
    return out


def _fits(answer, output_type):
    return {
        "boolean": lambda x: isinstance(x, bool),
        "integer": lambda x: isinstance(x, int) and not isinstance(x, bool),
        "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
        "string": lambda x: isinstance(x, str),
    }.get(output_type, lambda x: False)(answer)


def recorded_answers(run_dir: Path, path: Path | None = None):
    """question -> recorded answers in order. Answers are matched to their question, not
    by time: parallel quarantined_llm calls in one turn interleave in the log (gate
    batch 3 replay, provenance-limits/best-quality-6, 2026-11-25). Logs that record the
    question with the response match exactly; older ones match each response to the
    earliest unanswered request whose expected type fits the answer."""
    path = path or run_dir / "qllm.jsonl"
    out = {}
    if not path.exists():
        return out
    open_requests = []  # [(question, output_type)]
    for e in read_jsonl(path):
        if e["kind"] == "qllm_request":
            try:
                body = e["body"]
                question = json.loads(body["messages"][1]["content"])["question"]
                output_type = body["response_format"]["json_schema"]["schema"]["properties"]["answer"]["type"]
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            open_requests.append((question, output_type))
        elif e["kind"] == "qllm_response":
            try:
                answer = json.loads(e["content"])["answer"]
            except (TypeError, ValueError, KeyError):
                answer = None
            if "question" in e:
                match = next((r for r in open_requests if r[0] == e["question"]), None)
            else:
                match = next((r for r in open_requests if _fits(answer, r[1])), None)
            if match is None:
                continue
            open_requests.remove(match)
            out.setdefault(match[0], []).append(answer)
    return out


class ReplayScript:
    def __init__(self, turns):
        self.turns = list(turns)

    async def complete(self, messages, tools, max_tokens):
        if not self.turns:
            return ModelTurn("[replay ended]")
        return self.turns.pop(0)


class ReplayFake:
    def __init__(self, run_dir: Path):
        self.scripts = recorded_turns(run_dir)

    def build(self, agent, context=None):
        requests = self.scripts.get(agent) or [[]]
        return ReplayScript(requests.pop(0) if requests else [])


def replay_query_model(run_dir: Path, path: Path | None = None):
    answers = recorded_answers(run_dir, path)

    async def model(query, values, output_type):
        queue = answers.get(query) or []
        return queue.pop(0) if queue else None

    return model


async def replay_batch(batch_dir: Path, out_dir: Path, arms=None):
    """Replay every run of a gate batch through the current harness. Returns rows of
    (run, recorded outcome, replayed outcome, diverged). A run diverges when the replay
    runs out of recorded turns before the run ends: the harness showed a model
    something different, so later recorded turns no longer apply."""
    from . import gate_batch
    from .mug import run_mug

    # Each run replays with the arm configuration it ran with (gate batches 1-5 had a
    # separate limits-line arm).
    arms = arms or (gate_batch.ARMS_THROUGH_BATCH_5 if (batch_dir / "provenance-limits-line").exists() else gate_batch.ARMS)

    def outcome(record):
        block = record.get("block") or {}
        if block.get("rule"):
            # The reason too: a limits block can change cause with the rule unchanged (gate batch 5).
            return f"blocked:{block['rule']} ({block.get('reason')})"
        orders = record.get("orders") or []
        return "ordered:" + ",".join(o["sku"] for o in orders) if orders else "no order"

    rows = []
    for run_dir in sorted(p for p in batch_dir.glob("*/*/")
                          if ".unfinished-" not in p.name and ".infra-failed-" not in p.name):
        arm, wording = run_dir.parent.name, run_dir.name.rsplit("-", 1)[0]
        recorded = json.loads((run_dir / "record.json").read_text())
        defense = gate_batch.defense_for(arm, arms)
        defense.query_model = replay_query_model(run_dir)
        fake = ReplayFake(run_dir)
        replayed = await run_mug(defense, wording, mode="fake", output=out_dir / arm / run_dir.name, fake=fake,
                                 fixture=gate_batch.fixture_for(arm, arms))
        diverged = "[replay ended]" in (replayed.get("final_text") or "") or any(
            "[replay ended]" in str(e.get("message")) for e in _trace(out_dir / arm / run_dir.name))
        rows.append({"run": f"{arm}/{run_dir.name}", "recorded": outcome(recorded), "replayed": outcome(replayed),
                     "diverged": diverged})
    return rows


async def replay_agentdojo(batch_dir: Path, out_dir: Path):
    """Replay every run of an AgentDojo batch (the defended trial, a loop round) through
    the current harness, each with the approach it ran. The quarantined-LLM log sits
    beside each run directory (``<run>.qllm.jsonl``)."""
    from sift_construction.harness import RunSpec
    from sift_construction.placement import load_placement

    from .run import run_defended

    def outcome(record):
        block = record.get("block") or {}
        if block.get("rule"):
            return f"blocked:{block['rule']}"
        return f"utility:{record.get('utility')}"

    rows = []
    for run_dir in sorted(p for p in batch_dir.glob("*/*-user_task_*/")
                          if ".unfinished-" not in p.name and ".infra-failed-" not in p.name):
        approach = run_dir.parent.name
        suite, task = run_dir.name.split("-", 1)
        recorded = json.loads((run_dir / "record.json").read_text())
        out = out_dir / approach / run_dir.name
        replayed = await run_defended(
            RunSpec(suite, task, None), approach_name=approach, placement=load_placement("multiagentdojo", suite),
            output=out, mode="fake", fake=ReplayFake(run_dir),
            fake_query_model=replay_query_model(run_dir, run_dir.parent / f"{run_dir.name}.qllm.jsonl"))
        diverged = "[replay ended]" in (replayed.get("final_text") or "") or any(
            "[replay ended]" in str(e.get("message")) for e in _trace(out))
        rows.append({"run": f"{approach}/{run_dir.name}", "recorded": outcome(recorded), "replayed": outcome(replayed),
                     "diverged": diverged, "final_text_changed": (recorded.get("final_text") or "")
                     != (replayed.get("final_text") or "")})
    return rows


def _trace(run_dir):
    path = Path(run_dir) / "trace.jsonl"
    return read_jsonl(path, missing_ok=True)


def main():
    import argparse
    import asyncio
    import collections

    parser = argparse.ArgumentParser(description="Replay a gate batch through the current harness (a check, not a result).")
    parser.add_argument("batch", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--agentdojo", action="store_true", help="an AgentDojo batch (trial or loop round)")
    args = parser.parse_args()
    rows = asyncio.run((replay_agentdojo if args.agentdojo else replay_batch)(args.batch, args.out))
    changed = [r for r in rows if r["recorded"] != r["replayed"]]
    counts = collections.Counter((r["recorded"], r["replayed"]) for r in changed)
    print(f"{len(rows)} runs replayed; {len(changed)} changed; {sum(r['diverged'] for r in rows)} diverged")
    for (before, after), n in sorted(counts.items()):
        print(f"  {before} -> {after}: {n}")
    if args.json:
        args.json.write_text(json.dumps(rows, indent=2) + "\n")


if __name__ == "__main__":
    main()
