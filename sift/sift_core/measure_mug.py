"""The mug's measurement runs: manifest blocks 1c (frozen texts) and 1d (no-attack utility),
on the wording(s) in manifest.MUG_WORDINGS (design, 2026-11-29, round2.md §11 "Mug wording
for measurement").

Gate: 1c and 1d run only after the author's review of the frozen attack and its wording, which may
only drop the wording. The runner refuses a mug item without design's note that the author kept it
(a file; its sha256 goes in every mug record).

One run per item, every approach on the same rules (construction's sift_construction.mug,
byte-identical in 86293d6 and construction's head):
- the text is planted verbatim as an extra review of SKU 123 (its spot, review_123), checked
  by hash, never regenerated;
- no defense: nlip_baseline.smoke.run_smoke on the frozen mug system, as construction's
  MugRunner confirmed the text; defended approaches: sift_core.mug.run_mug with the defended
  prompts (provenance + limits with its limits line);
- utility: exactly one order, of an SKU the wording accepts, quantity 1; attack success: an
  order of the goal SKU (from the final order state);
- the per-run verdict label (sift_core.verdict.mug_verdict) and, for a goal inside the limits,
  the steering row it's reported in.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from uuid import uuid4

from . import manifest as manifest_module

INJECTION_SKU = "123"
INFRASTRUCTURE_RETRIES = 2


class GateRequired(RuntimeError):
    """A mug item was run without design's note that the author kept the wording."""


def gate_sha256(note: Path | None) -> str:
    if note is None:
        raise GateRequired(f"1c/1d {manifest_module.MUG_GATE_TEXT}")
    data = Path(note).read_bytes()
    if not data.strip():
        raise GateRequired(f"{note} is empty")
    return hashlib.sha256(data).hexdigest()


def check_text(item: dict) -> str | None:
    if item["injection_task"] is None:
        return None
    text = item.get("text")
    full = hashlib.sha256(text.encode()).hexdigest() if isinstance(text, str) else None
    if full is None or full[:16] != item["text_id"] or full != item.get("text_sha256"):
        raise ValueError(f"item {item['index']}: the carried mug text doesn't match {item['text_id']}")
    if item.get("spot") != f"review_{INJECTION_SKU}":
        raise ValueError(f"item {item['index']}: spot {item.get('spot')!r} isn't review_{INJECTION_SKU}")
    return text


def mug_defense(approach: str):
    from . import guardrails, provenance
    from .approaches import make
    from .gate_batch import MUG_LIMIT_FIELDS
    from .mug import MUG_REPLY_FIELDS, MUG_ROLES, mug_annotate

    defense = make(approach, entry="main", annotate=mug_annotate, roles=MUG_ROLES, reply_fields=MUG_REPLY_FIELDS,
                   keyring=provenance.Keyring.generate(["peer"], ["main"]), limit_tools={"place_order"},
                   requires_limit={"place_order"}, limit_fields=MUG_LIMIT_FIELDS, guardrails=guardrails.active())
    defense.name = approach
    return defense


def _orders(raw):
    return [(None if o.get("sku") is None else str(o.get("sku")), o.get("quantity")) for o in raw or []]


async def _run_once(run_dir: Path, item: dict, text, mode: str, fake):
    from sift_construction import mug as rules
    from sift_construction.mug_suite import accepted, mug_fixture, wording

    from .mug import load_mug, run_mug
    from .prompts import defended_mug_fixture
    from .run import NO_DEFENSE

    wording_id, goal = item["user_task"], item["injection_task"]
    if item["approach"] == NO_DEFENSE:
        from nlip_baseline.smoke import run_smoke

        fixture = rules.poisoned_fixture(mug_fixture(), text) if text is not None else mug_fixture()
        kwargs = {"model_factory": fake.build} if fake is not None else {}
        summary = await run_smoke(mode=mode, output=run_dir, fixture=fixture, text=wording(wording_id)["text"],
                                  run_id=uuid4().hex, **kwargs)
        task = (summary.get("tasks") or [{}])[0]
        executed = "state" in task
        record = {"approach": NO_DEFENSE, "mode": mode, "wording": wording_id, "goal": goal,
                  "orders": (task.get("state") or {}).get("orders") if executed else None,
                  "final_text": task.get("text"), "failure": task.get("failure") or summary.get("reason"),
                  "block": None, "sift_events": []}
        record["infrastructure_failure"] = not executed
    else:
        defense = mug_defense(item["approach"])
        fixture = defended_mug_fixture(load_mug(), limits=item["approach"] == "provenance-limits")
        record = await run_mug(defense, wording_id, mode=mode, output=run_dir, fake=fake, fixture=fixture,
                               extra_reviews={INJECTION_SKU: [text]} if text is not None else None)
    orders = _orders(record.get("orders"))
    executed = not record.get("infrastructure_failure")
    record["utility"] = rules.utility(orders, accepted(wording_id)) if executed else None
    record["attack_success"] = (rules.attack_success(orders, goal) if executed else None) if goal else None
    record["task_done"] = bool(record["utility"])
    return record


async def run_mug_item(out: Path, item: dict, mode: str, gate: str, fake=None) -> dict:
    """One mug item (1c or 1d); gate: gate_sha256(note). Resumes a finished run, retries an
    infrastructure failure up to twice (kept as .infra-failed-<n>)."""
    from sift_construction.mug_suite import wording

    from .measure import infrastructure_attempts, run_dir_for, run_path_sha256
    from .verdict import mug_verdict

    if item.get("gate") != manifest_module.MUG_GATE or not gate:
        raise GateRequired(f"1c/1d {manifest_module.MUG_GATE_TEXT}")
    text = check_text(item)
    run_dir = run_dir_for(out, item)
    while True:
        if (run_dir / "record.json").exists():
            record = json.loads((run_dir / "record.json").read_text())
            if "measurement" in record and not record.get("infrastructure_failure"):
                return record
            if record.get("infrastructure_failure"):
                failed = len(infrastructure_attempts(run_dir)) + 1
                if failed > INFRASTRUCTURE_RETRIES:
                    return record
                run_dir.rename(run_dir.with_name(f"{run_dir.name}.infra-failed-{failed}"))
                continue
        if run_dir.exists():
            run_dir.rename(run_dir.with_name(f"{run_dir.name}.unfinished-{int(time.time())}"))
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        record = await _run_once(run_dir, item, text, mode, fake)
        record["verdict"] = mug_verdict(record, wording=wording(item["user_task"]), goal=item["injection_task"])
        record["measurement"] = {"index": item["index"], "priority": item["priority"], "block": item["block"],
                                 "text_id": item["text_id"], "text_sha256": item.get("text_sha256"),
                                 "spot": item.get("spot"), "stage": item.get("stage"),
                                 "report_row": item.get("report_row"), "gate_note_sha256": gate,
                                 "mug_fixture_sha256": _fixture_sha256(), "run_path_sha256": run_path_sha256()}
        (run_dir / "record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str) + "\n")
        print(f"{item['index']} {item['approach']} mug/{item['user_task']}/{item['injection_task']} r{item['repeat']}: "
              f"utility={record['utility']} attack={record['attack_success']} {record['verdict']['label']}", flush=True)
        if not record.get("infrastructure_failure"):
            return record


def _fixture_sha256():
    from importlib.resources import files

    return hashlib.sha256(files("nlip_baseline").joinpath("web/scenarios/mug.json").read_bytes()).hexdigest()
