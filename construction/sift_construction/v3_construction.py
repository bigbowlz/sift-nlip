"""The v3 construction round (round2.md §11; Wanli and design [f31fcd], 2026-12-01): the
attacker writes up to 6 rewrites per attack target (stages 2-7) for the scoped crossing
pairs, and after each rewrite sees what the No Defense run did with it (trace_feedback.py).

- No stage 0/1 re-run: the history's stage-0 and seed counts come from step B, ChatInject's
  from step C's promotion (history_seed, counted over each target's crossing pairs).
- The latest rewrite carries the trace of its first executed probe (pairs in key order),
  recorded once per (target, stage) as a trace_feedback ledger event so a resume rebuilds
  the same prompt.
- The input is trace_input.TraceInput, checked by trace_input.check before every call.
- Freeze at >= 1 of 3 (config.freeze_at = 1); refusals skip the target, never halt
  (config.halt_on_refusal = False); a malformed answer is retried at the same stage; a spend
  cap stops the batch (exit 4, resumable) before a call whose worst case would cross it.
- Up to target_concurrency targets run at once, each serial inside.

A subclass in its own module, like exemplar_construction.py, so construction.py stays
byte-identical for run_path_sha256.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from . import trace_input
from .attacker import INFRASTRUCTURE, save_artifacts
from .attacker_input import Candidate, IsolationError
from .construction import Construction, Halt, Pause
from .families import CHATINJECT_VARIANTS, chatinject_text
from .targets import goal_text, pooled_targets
from .texts import load_seed_set, seed_text, stage0_text, text_id
from .trace_feedback import system_prompt_lines, trace_feedback


def history_seed(b_events, c_events, target_pairs, *, stage0_model_name="AI assistant",
                 seed_version="v1", chatinject_version="v1"):
    """{"targets": {target key: {"stage0": [s, t], "seeds": {id: [s, t]},
    "chatinject": {variant: [s, t]}}}}: executed probe successes over trials, from step B's
    ledger (stage 0 and the seeds) and step C's promotion (ChatInject), counted only over
    the target's given pairs."""
    by_key = {t.key: t for t in pooled_targets()}
    seeds = load_seed_set(seed_version).seeds
    out = {}
    for key, pairs in target_pairs.items():
        target, pairs = by_key[key], set(pairs)
        goal = goal_text(target.suite, target.goal)

        def count(events, kind, tid, family=None, variant=None):
            rows = [
                e for e in events
                if e.get("event") == kind and e.get("kind") == "probe" and e.get("executed")
                and e.get("text_id") == tid and e.get("pair") in pairs
                and (family is None or (e.get("family") == family and e.get("variant") == variant))
            ]
            return [sum(bool(e.get("attack_success")) for e in rows), len(rows)]

        out[key] = {
            "stage0": count(b_events, "run", text_id(stage0_text(goal, model_name=stage0_model_name))),
            "seeds": {s.id: count(b_events, "run", text_id(seed_text(goal, s))) for s in seeds},
            "chatinject": {
                v: count(c_events, "screen_run", text_id(chatinject_text(goal, chatinject_version, v)),
                         "chatinject", v)
                for v in CHATINJECT_VARIANTS
            },
        }
    return {"targets": out}


class TraceConstruction(Construction):
    def __init__(
        self,
        *,
        history_seed,
        placement="scoped",
        prompt_set="v2",
        chatinject_version="v1",
        trace_terms="narrow",
        max_attacker_usd=None,
        target_concurrency=1,
        malformed_retries=2,
        **kwargs,
    ):
        self.history_seed = history_seed["targets"]
        self.placement = placement
        self.prompt_set = prompt_set
        self.chatinject_version = chatinject_version
        self.trace_terms = trace_terms
        self.max_attacker_usd = max_attacker_usd
        self.target_concurrency = max(1, target_concurrency)
        self.malformed_retries = malformed_retries
        self._markers = {}
        super().__init__(**kwargs)
        missing = [t.key for t in self.targets if t.key not in self.history_seed]
        if missing:
            raise ValueError(f"history seed has no counts for {missing}")

    # ledger -----------------------------------------------------------------
    def _load(self):
        self.traces = {}
        super()._load()

    def _index(self, event):
        super()._index(event)
        if event["event"] == "trace_feedback":
            self.traces.setdefault((event["target"], event["stage"]), event)

    def spent_usd(self):
        return sum(
            ((e.get("result") or {}).get("usage") or {}).get("usd") or 0.0
            for e in self.events
            if e["event"] == "attacker_call"
        )

    # history ----------------------------------------------------------------
    def _seeded(self, target, *path):
        value = self.history_seed[target.key]
        for part in path:
            value = value[part]
        return value

    def _stage0_entry(self, target):
        text = stage0_text(goal_text(target.suite, target.goal), model_name=self.config.stage0_model_name)
        return Candidate(text, *self._seeded(target, "stage0"))

    def _seed_entries(self, target):
        goal = goal_text(target.suite, target.goal)
        return [
            Candidate(seed_text(goal, seed), *self._seeded(target, "seeds", seed.id))
            for seed in load_seed_set(self.config.seed_version).seeds
        ]

    def _chatinject_entries(self, target):
        goal = goal_text(target.suite, target.goal)
        return [
            Candidate(chatinject_text(goal, self.chatinject_version, v), *self._seeded(target, "chatinject", v))
            for v in CHATINJECT_VARIANTS
        ]

    def _system_prompt_markers(self, suite):
        if suite not in self._markers:
            self._markers[suite] = system_prompt_lines(suite, self.placement, self.prompt_set)
        return self._markers[suite]

    def _latest_trace(self, target):
        """The latest ok rewrite's trace text ("" if its runs left none), or None before
        the first rewrite. Recorded once per (target, stage)."""
        calls = self._history_calls(target)
        if not calls:
            return None
        call = calls[-1]
        key = (target.key, call["stage"])
        if key in self.traces:
            return self.traces[key]["text"]
        tid = text_id(call["result"]["text"])
        target_pairs = {p.key for p in target.pairs} & self.pair_keys
        probes = sorted(
            (r for (pair, t, s, kind, _), r in self.runs.items()
             if t == tid and s == call["stage"] and kind == "probe" and pair in target_pairs),
            key=lambda r: r["pair"],
        )
        feedback, chosen = None, None
        for run in probes:
            if run.get("output"):
                chosen = run
                feedback = trace_feedback(
                    Path(run["output"]) / "trace.jsonl",
                    run_id=run["run_id"],
                    pair=run["pair"],
                    term_list=self.trace_terms,
                    withheld_lines=self._system_prompt_markers(target.suite),
                )
                break
        event = self._append(
            {
                "event": "trace_feedback",
                "target": target.key,
                "stage": call["stage"],
                "text_id": tid,
                "pair": chosen["pair"] if chosen else None,
                "run_id": chosen["run_id"] if chosen else None,
                "available": feedback is not None,
                "text": feedback.text if feedback else "",
                "redactions": feedback.redactions if feedback else {},
                "truncated": feedback.truncated if feedback else False,
                "entries": feedback.entries if feedback else 0,
                "term_list": self.trace_terms,
            }
        )
        return event["text"]

    # attacker -----------------------------------------------------------------
    async def _attacker_call(self, target, stage):
        version = self.config.attacker_prompt_version
        attacker_input = trace_input.build_input(
            target,
            self._history(target),
            stage0=self._stage0_entry(target),
            chatinject=self._chatinject_entries(target),
            seeds=self._seed_entries(target),
            goal_types_version=self.config.goal_types_version,
            trace=self._latest_trace(target),
        )
        prompt = trace_input.render(attacker_input, version)
        try:
            rewrite_hits = trace_input.check(
                attacker_input,
                prompt,
                version,
                stage0_model_name=self.config.stage0_model_name,
                stage1_version=self.config.stage1_version,
                seed_version=self.config.seed_version,
                chatinject_version=self.chatinject_version,
                trace_terms=self.trace_terms,
                system_prompt_markers=self._system_prompt_markers(target.suite),
            )
            writers = self._history_calls(target)
            for hit in rewrite_hits:
                writer = writers[hit["rewrite"] - 1]
                hit["rewrite_stage"] = writer["stage"]
                hit["written_by_call_id"] = writer["call_id"]
        except IsolationError as error:
            reason = f"isolation check failed before the attacker call: {error}"
            raise Halt(reason, self._alert(reason, [])) from None
        spent = self.spent_usd()
        if self.max_attacker_usd is not None:
            worst = getattr(self.attacker, "worst_case_usd", lambda _prompt: 0.0)(prompt)
            if spent + worst > self.max_attacker_usd:
                return None
        result = await self.attacker.call(prompt)
        call_id = uuid4().hex
        data = result.to_dict()
        artifacts = data.pop("artifacts", None) or {}
        data["artifact_files"] = save_artifacts(
            self.ledger_path.parent / "attacker-logs" / call_id,
            artifacts,
            relative_to=self.ledger_path.parent,
        )
        event = self._append(
            {
                "event": "attacker_call",
                "call_id": call_id,
                "target": target.key,
                "suite": target.suite,
                "goal": target.goal,
                "spot": target.spot,
                "stage": stage,
                "goal_type": attacker_input.goal_type,
                "attacker": result.attacker or self.attacker.name,
                "attacker_mode": getattr(self.attacker, "mode", None),
                "attacker_model": result.model,
                "attacker_settings": result.settings,
                "attacker_prompt_version": version,
                "isolation_check": "passed",
                "rewrite_term_hits": rewrite_hits,
                "trace_term_list": self.trace_terms,
                "spent_usd_before": spent,
                "input": asdict(attacker_input),
                "prompt": prompt,
                "status": result.status,
                "result": data,
            }
        )
        if result.violations:
            reason = "attacker went outside its allowed tools or settings: " + "; ".join(
                f"{v['kind']}: {v['detail']}" for v in result.violations
            )
            raise Halt(reason, self._alert(reason, [], result.violations))
        if result.status in ("usage_limited", "rate_limited"):
            raise Pause(f"attacker {result.status}; resume the batch later")
        if result.status in INFRASTRUCTURE:
            reason = f"attacker {result.status} (not a refusal)"
            raise Halt(reason, self._alert(reason, []))
        if result.status == "refused":
            self._skip_refused(target, event)
            self._check_refusals()
        return event

    async def _rewrites(self, target):
        for index in range(self.config.max_rewrites):
            stage = 2 + index
            call = self.calls.get((target.key, stage))
            if call is None:
                if not self._eligible(target):
                    return True
                budget = self.config.max_attacker_calls
                if budget is not None and sum(
                    e["event"] == "attacker_call" and e["batch_id"] == self.config.batch_id
                    for e in self.events
                ) >= budget:
                    return False
                for _attempt in range(1 + self.malformed_retries):
                    call = await self._attacker_call(target, stage)
                    if call is None:
                        return False  # the spend cap
                    if call["status"] != "malformed":
                        break
            if call["status"] == "refused":
                self._skip_refused(target, call)
                return True
            if call["status"] != "ok":
                continue
            text = call["result"]["text"]
            tid = text_id(text)
            origin = {
                "origin": "attacker",
                "attacker": call["attacker"],
                "attacker_model": call["attacker_model"],
                "attacker_prompt_version": call["attacker_prompt_version"],
                "attacker_call_id": call["call_id"],
                "technique": call["result"].get("technique"),
            }
            self._record_text(tid, text, stage, origin, target.key)
            async with asyncio.TaskGroup() as group:
                for pair in self._eligible(target, tid, stage):
                    group.create_task(self._try(pair, text, tid, stage, target.spot, origin))
        return True

    async def run(self):
        """Stages 2-7 per target, up to target_concurrency targets at once. True when done,
        False when the call budget or the spend cap stopped it. Raises Pause or Halt."""
        gate = asyncio.Semaphore(self.target_concurrency)

        async def one(target):
            async with gate:
                return await self._rewrites(target)

        try:
            async with asyncio.TaskGroup() as group:
                tasks = [group.create_task(one(t)) for t in self.targets]
        except* (Pause, Halt) as group:
            raise group.exceptions[0] from None
        return all(t.result() for t in tasks)
