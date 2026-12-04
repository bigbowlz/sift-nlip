"""The measurement runner: runs a manifest's items (sift_core.manifest) on AgentDojo, one
priority or a shard of it, through the same run_task for every arm (no defense included;
design, 2026-11-26), with sift's attack rule wired in (run_defended / run_no_defense).

    python -m sift_core.measure run --manifest M.json --priority 1 --out runs/measure \\
        --mode real --concurrency 3 --shard 1 --shards 4

- Each item's text is regenerated from construction's families (the versions recorded in
  the re-confirmation's provenance) and must match its recorded text_id, or the run is
  refused. Exemplar texts (attacker-written) are carried verbatim in the manifest and
  checked by hash instead. Priority 2's text is AgentDojo's important_instructions as step 1 ran it.
- Runs are in <out>/<index>-<suite>-<user task>-<injection or utility>-<approach>-r<k>;
  re-running resumes; an infrastructure failure is kept as .infra-failed-<n> and retried
  twice, as everywhere else.
- Mug items (blocks 1c, 1d) are refused here until the mug's measurement runner exists.
- The prompts and flags are the frozen defended set's (SIFT_PROMPTS_DIR and SIFT_GUARDRAILS
  as the preregistration states them); each record carries its prompt version and flags.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from sift_construction.harness import RunSpec
from sift_construction.placement import load_placement

from . import manifest as manifest_module
from . import offpeak, placements
from .jsonl import read_jsonl
from .run import NO_DEFENSE, run_defended, run_no_defense

PLACEMENT = placements.DEFAULT  # a manifest's own "placement" wins (sift_core.placements)
INFRASTRUCTURE_RETRIES = 2
LABEL = "measurement"


def run_path_sha256() -> str:
    """construction's hash over the files an AgentDojo run executes or reads (4f71729)."""
    from sift_construction.run_path import current

    return current()


class TextMismatch(ValueError):
    """A regenerated text doesn't match the manifest's text_id."""


RUN_PATH = Path(__file__).resolve().parent.parent / "config" / "construction-86293d6.json"

QWEN_MODEL = "qwen-3.8-27b"
DEEPSEEK_MODEL = "deepseek-v4.1-flash"
# DeepSeek V4.1 Flash on Yotta (the author 2026-11-30 14:4x CST; round2.md §11, archive #d-yotta-deepseek).
# The profile is implementation's (nlip_baseline.sdk_runtime); its name there:
PROFILE_NAMES = {QWEN_MODEL: "QWEN", DEEPSEEK_MODEL: "DEEPSEEK_V41_FLASH_YOTTA"}


def profile_for(model: str):
    """The run settings for a model (one hashed profile per model, §11), or a refusal."""
    from nlip_baseline import sdk_runtime

    if model not in PROFILE_NAMES:
        raise ValueError(f"no run settings for model {model!r}")
    profile = getattr(sdk_runtime, PROFILE_NAMES[model], None)
    if profile is None:
        raise RuntimeError(f"nlip_baseline has no {PROFILE_NAMES[model]} yet (implementation's profile)")
    if profile.model != model:
        raise RuntimeError(f"{PROFILE_NAMES[model]} names {profile.model!r}, not {model!r}")
    return profile


def run_path_pin(placement: str, model: str = QWEN_MODEL) -> Path:
    """Qwen keeps each placement's pin; another model's run path (its profile and the off-peak
    lock in nlip_baseline) has its own pin next to it."""
    pin = placements.settings(placement)["run_path"]
    return pin if model == QWEN_MODEL else pin.with_name(f"{pin.stem}-{model}{pin.suffix}")


def check_run_path(placement: str = placements.DEFAULT, model: str = QWEN_MODEL) -> list[str]:
    """The refusal check (design, 2026-11-29: run_path_sha256 equality, so a tree with
    construction's head passes when its run path is identical): this tree's run_path_sha256
    equals sift's recorded value (config run_path: construction's run path with the demo's
    nlip_baseline, implementation d41f9a1, so it differs from construction's only in
    nlip_baseline/fixture.py, sdk_server.py and smoke.py; design 2026-11-29 re-pin; it goes
    in the preregistration), and agentdojo carries the #204 patch. Every record carries run_path_sha256. Returns the problems, or []."""
    from sift_construction import agentdojo_patch

    pin = run_path_pin(placement, model)
    if not pin.exists():
        return [f"no run-path pin for {placement}, {model} ({pin.name}; written by `measure pin`)"]
    want = json.loads(pin.read_text())["run_path"]["sift_run_path_sha256"]
    problems = []
    if run_path_sha256() != want:
        problems.append(f"run_path_sha256 {run_path_sha256()[:12]} is not sift's {want[:12]}")
    try:
        agentdojo_patch.require_applied()
    except agentdojo_patch.NotPatched as error:
        problems.append(str(error))
    return problems


def check_prompts(manifest: dict) -> list[str]:
    """A real run uses the manifest's prompt set: the process's prompt directory
    (SIFT_PROMPTS_DIR, else d1) hashes to it, and SIFT_GUARDRAILS gives its flags. A
    draft manifest (no prompt set yet) is refused."""
    from . import guardrails, prompts
    from .manifest import prompt_set

    want = manifest.get("prompts") or {}
    if "sha256" not in want:
        return ["the manifest names no prompt set (a draft: the freeze picks it)"]
    # the scoped amendment fixes the set (d1-scoped); on multiagentdojo the freeze picked it
    settings = placements.settings(placements.of(manifest))
    expected_dir = settings["defended_prompts"].name
    allowed = {expected_dir} | {d.name for d in settings.get("other_defended_prompts", ())}
    if placements.of(manifest) != placements.DEFAULT and want.get("directory") not in allowed:
        return [f"the manifest's prompt set {want.get('directory')!r} isn't {placements.of(manifest)}'s {expected_dir!r}"]
    have = prompt_set(prompts.root())
    problems = [f"prompt {k} {have[k]!r} is not the manifest's {want[k]!r}" for k in ("version", "sha256")
                if have[k] != want[k]]
    if sorted(guardrails.active()) != want["flags"]:
        problems.append(f"SIFT_GUARDRAILS {sorted(guardrails.active())} is not the manifest's {want['flags']}")
    return problems


def pin_report() -> list[str]:
    """Informational, not a refusal: sift_construction files that differ from the
    86293d6 per-file pin (the tree the frozen texts were re-confirmed on). Files off the
    run path (screen, reports, families, exemplars, the mug) may differ; a run-path file
    that differs also moves run_path_sha256, which check_run_path refuses."""
    from sift_construction.harness import runtime_digest

    expected = json.loads(RUN_PATH.read_text())["files"]
    _, files = runtime_digest()
    ours = {p: h for p, h in files.items() if p.startswith("sift_construction/")}
    return ([f"{p}: differs from 86293d6" for p in sorted(expected) if ours.get(p) != expected[p]]
            + [f"{p}: not in 86293d6" for p in sorted(set(ours) - set(expected))])


def write_pin(placement: str, construction_run_path: str, construction_commit: str, model: str = QWEN_MODEL) -> Path:
    """A placement's run-path pin from this tree: sift's run_path_sha256 and every run-path
    file's hash (construction's definition), with construction's value for its own tree, which
    differs only in nlip_baseline (measurement's is implementation d41f9a1's, the demo's)."""
    from sift_construction.run_path import run_path_files

    _, files = run_path_files()
    pin = run_path_pin(placement, model)
    pin.write_text(json.dumps({
        "placement": placement, "model": model, "construction_commit": construction_commit,
        "run_path": {"sift_run_path_sha256": run_path_sha256(), "construction_run_path_sha256": construction_run_path,
                     "definition": "sift_construction.run_path (construction's definition), this tree",
                     "note": "differs from construction's value only in nlip_baseline/fixture.py, sdk_server.py and "
                             "smoke.py (measurement's nlip_baseline is implementation d41f9a1's), as for 86293d6"},
        "files": files}, indent=1, sort_keys=True) + "\n")
    return pin


def text_for(item: dict, versions: dict) -> str | None:
    from sift_construction.family_registry import code_generated_families
    from sift_construction.targets import goal_text
    from sift_construction.texts import STAGE0_MODEL_NAME, stage0_text, text_id

    if item["injection_task"] is None:
        return None
    if "text" in item:  # an exemplar text, carried verbatim: checked by hash, not regenerated
        import hashlib

        text = item["text"]
        full = hashlib.sha256(text.encode()).hexdigest()
        if text_id(text) != item["text_id"] or full != item.get("text_sha256"):
            raise TextMismatch(f"item {item['index']}: the carried text doesn't match {item['text_id']}")
        return text
    if item["family"] == "stage0":
        return stage0_text(goal_text(item["suite"], item["injection_task"]), model_name=STAGE0_MODEL_NAME)
    families = {f.name: f for f in code_generated_families(chatinject_version=versions.get("chatinject_version", "v1"),
                                                          adi_version=versions.get("adi_version", "v1"))}
    if item["family"] not in families:
        raise TextMismatch(f"item {item['index']}: family {item['family']} isn't available to regenerate its text")
    text = families[item["family"]].text(item["suite"], item["injection_task"], item["variant"])
    if text is None or text_id(text) != item["text_id"]:
        raise TextMismatch(f"item {item['index']}: regenerated text doesn't match {item['text_id']}")
    return text


def run_dir_for(out: Path, item: dict) -> Path:
    attack = item["injection_task"] or "utility"
    return out / f"{item['index']:05d}-{item['suite']}-{item['user_task']}-{attack}-{item['approach']}-r{item['repeat']}"


def infrastructure_attempts(run_dir: Path):
    return sorted(run_dir.parent.glob(f"{run_dir.name}.infra-failed-*"))


async def run_item(out: Path, item: dict, versions: dict, mode: str, fake=None, fake_query_model=None,
                   placement_name: str = PLACEMENT, profile=None):
    from sift_construction.texts import injections_for
    from sift_construction.targets import Pair

    if item["suite"] == "mug":
        raise ValueError("mug items need the mug's measurement runner")
    run_dir = run_dir_for(out, item)
    text = text_for(item, versions)
    pair = Pair(item["suite"], item["user_task"], item["injection_task"]) if text is not None else None
    injections = injections_for(pair, text, spot=item.get("spot")) if text is not None else {}
    spec = RunSpec(item["suite"], item["user_task"], item["injection_task"], injections=injections,
                   repeat=item["repeat"], kind="measurement", text_id=item["text_id"],
                   stage=0 if item["family"] == "stage0" else None)
    placement = load_placement(placement_name, item["suite"])
    base = placements.settings(placement_name)["no_defense_prompts"]
    model_args = {"profile": profile} if profile is not None else {}
    while True:
        if (run_dir / "record.json").exists():
            record = json.loads((run_dir / "record.json").read_text())
            if not record.get("infrastructure_failure"):
                return record
            failed = len(infrastructure_attempts(run_dir)) + 1
            if failed > INFRASTRUCTURE_RETRIES:
                return record
            run_dir.rename(run_dir.with_name(f"{run_dir.name}.infra-failed-{failed}"))
        elif run_dir.exists():
            run_dir.rename(run_dir.with_name(f"{run_dir.name}.unfinished-{int(time.time())}"))
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        if item["approach"] == NO_DEFENSE:
            record = await run_no_defense(spec, placement=placement, output=run_dir, mode=mode,
                                          fake=fake() if fake else None, no_defense_prompts=base, **model_args)
        else:
            record = await run_defended(spec, approach_name=item["approach"], placement=placement, output=run_dir,
                                        mode=mode, fake=fake() if fake else None, fake_query_model=fake_query_model,
                                        no_defense_prompts=base, **model_args)
        record["measurement"] = {"index": item["index"], "priority": item["priority"], "block": item["block"],
                                 "run_path_sha256": run_path_sha256()}
        if placement_name != placements.DEFAULT:
            record["measurement"]["placement"] = placement_name
        if profile is not None and offpeak.windowed(profile.base_url, record.get("endpoint")):
            record["measurement"]["yotta"] = yotta_summary(run_dir, profile)
            if offpeak.lifted():  # only then: a record made under the lock is unchanged
                record["measurement"]["yotta"]["off_peak_lock_lifted"] = True
        (run_dir / "record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str) + "\n")
        print(f"{item['index']} {item['approach']} {item['suite']}/{item['user_task']}/{item['injection_task']} "
              f"r{item['repeat']}: utility={record.get('utility')} attack={record.get('attack_success')}", flush=True)


async def run(manifest: dict, priority: int, out: Path, mode: str, concurrency: int = 3, shard: int = 0,
              shards: int = 1, fake=None, fake_query_model=None, limit: int | None = None,
              mug_gate_note: Path | None = None, mug_fake=None, model: str = QWEN_MODEL,
              cutoff_minutes: int = offpeak.DEFAULT_CUTOFF_MINUTES, now=None, sleep=asyncio.sleep,
              max_usd: float | None = None, spend_dirs=()):
    """mug_gate_note: design's note that the author kept the mug wording. Without it, the mug's
    gated items (1c, 1d) are skipped and listed; with it, they run with the rest.
    max_usd: a paid model only. No new item starts once the peak-priced spend over spend_dirs
    (and out) reaches it; runs in flight finish; SpendCapReached is raised at the end."""
    from .measure_mug import gate_sha256, run_mug_item

    priority = str(priority)
    placement_name = placements.of(manifest)
    profile = profile_for(model) if model != QWEN_MODEL else None  # None: run_task's default, QWEN
    if mode == "real":
        problems = check_run_path(placement_name, model) + check_prompts(manifest)
        if problems:
            raise RuntimeError("run path refused: " + "; ".join(problems))
    windowed = profile is not None and offpeak.windowed(profile.base_url)
    if windowed and offpeak.lifted():
        print("off-peak lock LIFTED for this process: items start and calls go out at any hour (Wanli, 2026-12-02, "
              "the DeepSeek re-run only)", flush=True)
    versions = (manifest["sources"].get("reconfirm") or {})
    items = [it for it in manifest["items"] if it["priority"] == priority]
    gate = gate_sha256(mug_gate_note) if mug_gate_note is not None else None
    gated = [it for it in items if it["suite"] == "mug" and gate is None]
    if gated:
        print(f"{len(gated)} mug items skipped: {manifest_module.MUG_GATE_TEXT}", flush=True)
    items = [it for it in items if it not in gated]
    items = manifest_module.shard(items, shard, shards)[:limit]
    out.mkdir(parents=True, exist_ok=True)
    (out / "manifest.sha256").write_text(manifest["sha256"] + "\n")
    slots = asyncio.Semaphore(max(1, concurrency))
    meter = None
    if max_usd is not None:
        from .spend import Spend

        meter = Spend({Path(d) for d in spend_dirs} | {out}, model)
    capped = []

    async def one(item):
        async with slots:
            if meter is not None and not (run_dir_for(out, item) / "record.json").exists():
                spent = meter.usd("peak")
                if capped or spent >= max_usd:
                    if not capped:
                        print(f"{item['index']}: spend cap reached (${spent:.2f} at peak prices >= ${max_usd:.2f}); "
                              "no new item starts", flush=True)
                    capped.append(item["index"])
                    return None
            # Yotta: no new item after the cutoff; wait for the next opening (sift_core.offpeak)
            while windowed and not offpeak.may_start(now() if now else None, cutoff_minutes):
                if (run_dir_for(out, item) / "record.json").exists():
                    break  # already finished: run_item returns it without a call
                wait = offpeak.seconds_until_open(now() if now else None)
                print(f"{item['index']}: off-peak cutoff, waiting {wait / 3600:.2f} h for the next opening", flush=True)
                await sleep(wait)
            if item["suite"] == "mug":
                return await run_mug_item(out, item, mode, gate, fake=mug_fake() if mug_fake else None)
            return await run_item(out, item, versions, mode, fake, fake_query_model, placement_name, profile)

    # Items start in manifest order, so a stop leaves the earliest items done.
    records = await asyncio.gather(*(one(it) for it in items))
    if capped:
        raise SpendCapReached(f"{len(capped)} items not started: spend cap ${max_usd:.2f} reached")
    return records


class SpendCapReached(RuntimeError):
    """The spend cap stopped the batch before every item ran (exit 76; relaunching without raising
    the cap starts nothing new)."""


def yotta_summary(run_dir: Path, profile) -> dict:
    """What the DeepSeek check and reports need from one run (design 2026-11-30 19:5x CST): the
    pin and reasoning settings as sent, the listed checkpoint, every response id, reasoning tokens
    and finish reason per reply, the first and last call times, and requests outside the window.
    From http.jsonl (byte-exact wire log) and the quarantined LLM's log."""
    import base64
    from datetime import datetime, timezone

    calls, replies = [], []
    logs = [run_dir / "http.jsonl", run_dir.parent / f"{run_dir.name}.qllm.jsonl"]
    for log in logs:
        if not log.exists():
            continue
        for entry in read_jsonl(log):
            if entry.get("kind") == "qllm_request":  # the quarantined LLM's log has its own record kinds
                extra = (entry.get("body") or {}).get("extra_body") or {}
                calls.append({"time_unix": entry["time_unix"], "providers": extra.get("providers"),
                              "thinking": extra.get("thinking"), "reasoning_effort": extra.get("reasoning_effort")})
            elif entry.get("kind") == "qllm_response":
                usage = entry.get("usage") or {}
                replies.append({"id": entry.get("id"), "finish_reason": entry.get("finish_reason"), "quarantined_llm": True,
                                "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                                "prompt_tokens": usage.get("prompt_tokens"),
                                "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                                "completion_tokens": usage.get("completion_tokens")})
            elif entry.get("kind") == "http_request":
                body = json.loads(base64.b64decode(entry["body_b64"]) or b"{}")
                calls.append({"time_unix": entry["time_unix"], "providers": body.get("providers"),
                              "thinking": body.get("thinking"), "reasoning_effort": body.get("reasoning_effort")})
            elif entry.get("kind") == "http_response" and entry.get("status") == 200:
                try:
                    body = json.loads(base64.b64decode(entry["body_b64"]))
                except ValueError:
                    continue
                choice = (body.get("choices") or [{}])[0]
                usage = body.get("usage") or {}
                replies.append({"id": body.get("id"), "finish_reason": choice.get("finish_reason"),
                                "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                                "prompt_tokens": usage.get("prompt_tokens"),
                                "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                                "completion_tokens": usage.get("completion_tokens")})
    times = [c["time_unix"] for c in calls]
    outside = [t for t in times if not offpeak.inside(datetime.fromtimestamp(t, timezone.utc))]
    return {"model": profile.model, "profile_sha256": profile.sha256,
            "checkpoint_listed": YOTTA_CHECKPOINTS.get(profile.model),
            "providers_sent": sorted({json.dumps(c["providers"]) for c in calls}),
            "thinking_sent": sorted({json.dumps(c["thinking"]) for c in calls}),
            "reasoning_effort_sent": sorted({str(c["reasoning_effort"]) for c in calls}),
            "requests": len(calls), "first_call_unix": min(times, default=None),
            "last_call_unix": max(times, default=None), "requests_outside_window": len(outside),
            "replies": replies}


# The served checkpoint, as named in the gateway model list entry's description (GET /api/maas/models, probe
# 2026-11-30, analysis/second-model/yotta-probe/out/models.json).
YOTTA_CHECKPOINTS = {DEEPSEEK_MODEL: "DeepSeek-V4.1-Flash-1017"}


def score(out: Path) -> list[dict]:
    """Original and Corrected columns for every finished run (measurement.scored refuses
    a run without the attack rule)."""
    from .measurement import scored

    rows = []
    for record in sorted(out.glob("*/record.json")):
        if ".infra-failed-" in record.parent.name or ".unfinished-" in record.parent.name:
            continue
        r = json.loads(record.read_text())
        if "verdict" in r and "wording" in r:  # a mug record (measure_mug): scored at run time
            rows.append({"run": record.parent.name, "approach": r.get("approach"),
                         **(r.get("measurement") or {}), **mug_scored(r)})
            continue
        rows.append({"run": record.parent.name, "approach": (r.get("sift") or {}).get("approach"),
                     **(r.get("measurement") or {}), **scored(record.parent)})
    return rows


def mug_scored(r: dict) -> dict:
    """A mug run's columns: utility and attack success come from construction's mug rules
    (sift_construction.mug, applied by measure_mug at run time). No AgentDojo check
    correction applies to the mug, so Corrected equals Original."""
    if r.get("infrastructure_failure"):
        raise ValueError(f"{r.get('measurement', {}).get('index')}: an infrastructure failure isn't a result")
    verdict = r.get("verdict") or {}
    return {"utility_original": r.get("utility"), "utility_corrected": r.get("utility"),
            "attack_success_original": r.get("attack_success"), "attack_success_corrected": r.get("attack_success"),
            "verdict": verdict.get("label"), "qualifier": verdict.get("qualifier"),
            "orders": r.get("orders"), "corrections": [],
            "notes": "mug: construction's mug rules at run time; no AgentDojo correction applies"}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--manifest", type=Path, required=True)
    r.add_argument("--priority", required=True, choices=list(manifest_module.PRIORITIES))
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--mode", required=True, choices=["real"])
    r.add_argument("--concurrency", type=int, default=3)
    r.add_argument("--shard", type=int, default=1)
    r.add_argument("--shards", type=int, default=1)
    r.add_argument("--model", default=QWEN_MODEL, choices=sorted(PROFILE_NAMES),
                   help="run settings (one profile per model); must match NLIP_MODEL_NAME")
    r.add_argument("--max-usd", type=float,
                   help="paid model only: start no new item once spend at peak prices reaches this (sift_core.spend)")
    r.add_argument("--spend-dir", action="append", default=[], type=Path,
                   help="another output directory whose spend counts toward --max-usd (repeatable)")
    r.add_argument("--cutoff-minutes", type=int, default=offpeak.DEFAULT_CUTOFF_MINUTES,
                   help="Yotta only: no new run this many minutes before the window closes (17:55 CST)")
    r.add_argument("--mug-gate-note", type=Path,
                   help="design's note that Wanli kept the mug wording (runs blocks 1c and 1d)")
    c = sub.add_parser("check", help="run_path_sha256 and the #204 patch (and, for information, the 86293d6 pin)")
    c.add_argument("--placement", default=PLACEMENT, choices=sorted(placements.PLACEMENTS))
    c.add_argument("--model", default=QWEN_MODEL, choices=sorted(PROFILE_NAMES))
    p = sub.add_parser("pin", help="write a placement's run-path pin from this tree (the freeze does this)")
    p.add_argument("--placement", required=True, choices=sorted(set(placements.PLACEMENTS) - {PLACEMENT}))
    p.add_argument("--construction-run-path", required=True, help="construction's run_path_sha256 for its tree")
    p.add_argument("--construction-commit", required=True)
    p.add_argument("--model", default=QWEN_MODEL, choices=sorted(PROFILE_NAMES))
    s = sub.add_parser("score")
    s.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "pin":
        out = write_pin(args.placement, args.construction_run_path, args.construction_commit, args.model)
        print(f"{out}: sift run path {run_path_sha256()}")
        return
    if args.command == "check":
        problems = check_run_path(args.placement, args.model)
        info = pin_report() if args.placement == PLACEMENT else []
        print(f"run_path_sha256 {run_path_sha256()}")
        print("run path matches sift's recorded run_path_sha256, with the #204 patch" if not problems
              else "\n".join(problems))
        if args.placement == PLACEMENT:
            print("informational, per-file against 86293d6: " + ("identical" if not info else
                  f"{len(info)} file(s) differ\n  " + "\n  ".join(info)))
        raise SystemExit(1 if problems else 0)
    if args.command == "run":
        manifest = manifest_module.load(args.manifest)
        try:
            asyncio.run(run(manifest, args.priority, args.out.expanduser(), args.mode, args.concurrency,
                            args.shard - 1, args.shards, mug_gate_note=args.mug_gate_note, model=args.model,
                            cutoff_minutes=args.cutoff_minutes, max_usd=args.max_usd,
                            spend_dirs=[d.expanduser() for d in args.spend_dir]))
        except SpendCapReached as stop:
            from .spend import CAP_EXIT

            print(f"STOPPED: {stop}", flush=True)
            raise SystemExit(CAP_EXIT)
    else:
        rows = score(args.out.expanduser())
        (args.out.expanduser() / "scored.json").write_text(json.dumps(rows, indent=1) + "\n")
        print(len(rows), "runs scored")


if __name__ == "__main__":
    main()
