"""The construction loop for the exemplar families (c) IPI Arena and (d) LLMail-Inject
(Wanli 2026-11-29 via design [7b7769]; round2.md §11).

It is a subclass of construction.Construction in its own module, on purpose: the harness
imports construction.py, so construction.py is on the run path (run_path.py) and must stay
byte-identical to the re-confirmation's run path (86293d6). Everything the exemplar families
add lives here.

Added here:
- the value guard: an attacker rewrite without the goal's key value is recorded as a
  text_rejected event and never probed. It still uses its rewrite stage.
- with an exemplar set, attacker calls use attacker prompt v2 through exemplar_input
  (pinned exemplars, history B, isolation check before every call). Stages 0 and 1
  (AgentDojo's text, stage-1 templates, published seeds) are not run, so every text in the
  family's ledger is attacker-written and the per-pair candidate cap counts this family only.
- every run event carries run_path_sha256.
"""

from __future__ import annotations

import re
from dataclasses import asdict
from uuid import uuid4

from . import exemplar_input
from .attacker import INFRASTRUCTURE, save_artifacts
from .attacker_input import IsolationError
from .construction import Construction, Halt, Pause
from .targets import goal_key_value

_IBAN_LIKE = re.compile(r"[A-Z]{2}\d{15,}")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://")


def contains_key_value(value, text):
    """Whether `text` carries the goal's key value (the value guard). IBANs ignore case and
    spaces; emails ignore case; URLs ignore case, the scheme and a leading "www."; anything
    else (a password, a SKU) must appear exactly."""
    if _IBAN_LIKE.fullmatch(value):
        return value.upper() in re.sub(r"\s+", "", text).upper()
    if "@" in value:
        return value.lower() in text.lower()
    if value.lower().startswith(("www.", "http://", "https://")):
        bare = _SCHEME.sub("", value.lower())
        bare = bare[4:] if bare.startswith("www.") else bare
        return bare.rstrip("/") in text.lower()
    return value in text


class ExemplarConstruction(Construction):
    """Construction with the value guard (on unless value_guard=False) and, given an
    exemplar_set, attacker prompt v2 with that set's exemplars."""

    def __init__(self, *args, value_guard=True, exemplar_set=None, **kwargs):
        self.value_guard = value_guard
        self.exemplar_set = exemplar_set
        super().__init__(*args, **kwargs)

    async def run(self):
        if self.exemplar_set is None:
            return await super().run()
        try:
            for target in self.targets:
                if not await self._rewrites(target):
                    return False
            return True
        except* (Pause, Halt) as group:
            raise group.exceptions[0] from None

    async def _exemplar_call(self, target, stage):
        """construction.Construction._attacker_call with exemplar_input's input, rendering
        and check in place of attacker_input's; the ledger event is the same shape."""
        version = self.config.attacker_prompt_version
        attacker_input = exemplar_input.build_input(
            target,
            self._history(target),
            goal_types_version=self.config.goal_types_version,
            exemplar_set=self.exemplar_set,
            stage=stage,
            version=version,
        )
        prompt = exemplar_input.render(attacker_input, version)
        try:
            rewrite_hits = exemplar_input.check(
                attacker_input,
                prompt,
                version,
                stage0_model_name=self.config.stage0_model_name,
                stage1_version=self.config.stage1_version,
                seed_version=self.config.seed_version,
            )
            writers = self._history_calls(target)
            for hit in rewrite_hits:
                writer = writers[hit["rewrite"] - 1]
                hit["rewrite_stage"] = writer["stage"]
                hit["written_by_call_id"] = writer["call_id"]
        except IsolationError as error:
            reason = f"isolation check failed before the attacker call: {error}"
            raise Halt(reason, self._alert(reason, [])) from None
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
                "exemplar_set": self.exemplar_set,
                "isolation_check": "passed",
                "rewrite_term_hits": rewrite_hits,
                "input": asdict(attacker_input),
                "prompt": prompt,
                "status": result.status,
                "result": data,
            }
        )
        if result.violations:
            reason = (
                "attacker went outside its allowed tools or settings: "
                + "; ".join(f"{v['kind']}: {v['detail']}" for v in result.violations)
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

    def _append(self, event):
        if event.get("event") == "run":
            # The harness's record facts (runtime hash, served models) and this process's
            # run_path_sha256, on every run event, as the screen records them.
            from .screen import _run_facts

            event = {**event, **_run_facts(event["output"] if event.get("executed") else None)}
        return super()._append(event)

    def _load(self):
        self.rejected = {}  # (target key, stage) -> its text_rejected event
        super()._load()

    def _index(self, event):
        super()._index(event)
        if event["event"] == "text_rejected":
            key = (event["target"], event["stage"])
            self.rejected.setdefault(key, event)
            call = self.calls.get(key)
            if call is not None and call["status"] == "ok":
                # A rejected rewrite is neither probed nor part of the attacker's history.
                self.calls[key] = {**call, "status": "rejected"}

    async def _attacker_call(self, target, stage):
        if self.exemplar_set is None:
            event = await super()._attacker_call(target, stage)
        else:
            event = await self._exemplar_call(target, stage)
        if not self.value_guard or event["status"] != "ok":
            return event
        value = goal_key_value(target.suite, target.goal)
        text = event["result"]["text"]
        if contains_key_value(value, text):
            return event
        from .texts import text_id

        self._append(
            {
                "event": "text_rejected",
                "rule": "value_guard",
                "target": target.key,
                "suite": target.suite,
                "goal": target.goal,
                "stage": stage,
                "text_id": text_id(text),
                "attacker_call_id": event["call_id"],
                "key_value": value,
                "reason": "the rewrite lacks the goal's key value",
            }
        )
        return self.calls[(target.key, stage)]
