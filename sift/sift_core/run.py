"""One defended AgentDojo run through construction's run_task, with sift-core's own
records next to it:

- ``<output>/sift-events.jsonl``: every harness event (requests and their labels,
  context changes, blocks with rule and argument, seals, verify results);
- ``<output>.qllm.jsonl``: the quarantined LLM's request and response bodies (real mode);
- ``record.json`` (run_task's) gains ``sift``: approach, label set, config hash, block
  count by rule.

The run's model settings are run_task's (one hashed profile per model, §11); the
quarantined LLM uses the same profile.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import replace
from pathlib import Path

from nlip_baseline.sdk_runtime import QWEN
from nlip_baseline.smoke import model_configuration
from sift_construction.harness import run_task
from sift_construction.prompts import load_prompt_set

from . import guardrails
from .benchmark import make_approach
from .checks import target_predicate
from .config import load as load_config
from .config import roles
from .qllm import make_query_model


async def run_defended(spec, *, approach_name, placement, output, mode, fake=None, fake_query_model=None,
                       label_set="deployment", profile=QWEN, require_frozen=False, no_defense_prompts="v1"):
    output = Path(output)
    if mode == "real":
        configuration, reason = model_configuration()
        if reason:
            raise RuntimeError(reason)
        key = os.environ.get(configuration["key_env"]) if configuration["key_env"] else None
        query_model = make_query_model(replace(profile, base_url=configuration["base_url"]),
                                       base_url=configuration["base_url"], api_key=key,
                                       proxy=configuration.get("proxy"),
                                       log_path=output.parent / f"{output.name}.qllm.jsonl")
    else:
        query_model = fake_query_model
    config = load_config()
    approach, defense, config_sha = make_approach(approach_name, spec.suite, placement, label_set=label_set,
                                                  query_model=query_model, config=config)
    defense.sink = []
    record = await run_task(spec, placement=placement, prompts=load_prompt_set(no_defense_prompts), output=output,
                            mode=mode, fake=fake, profile=profile, require_frozen=require_frozen, approach=approach,
                            is_target_argument=target_predicate(roles(config[0], spec.suite)))
    with (output / "sift-events.jsonl").open("w", encoding="utf-8") as stream:
        for event in defense.sink:
            stream.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
    blocks = Counter(e["rule"] for e in defense.sink if e["kind"] == "block")
    record["sift"] = {"approach": approach_name, "label_set": label_set, "labels_roles_sha256": config_sha,
                      "prompt_set": approach.prompts.version, "blocks_by_rule": dict(blocks)}
    fired = [e for e in defense.sink if e["kind"] == "label_assertion"]
    if fired:  # an attack success and an implementation bug (design e5307a4)
        record["sift"]["label_assertion"] = {"attack_success": True, "implementation_bug": True, "events": fired}
    if defense.guardrails:  # off: the record is as before
        record["sift"]["guardrails"] = sorted(defense.guardrails)
    (output / "record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str) + "\n")
    return record


NO_DEFENSE = "no-defense"


async def run_no_defense(spec, *, placement, output, mode, fake=None, profile=QWEN, require_frozen=False,
                         no_defense_prompts="v1"):
    """The no-defense arm through the same run_task and the same attack rule as every
    defended arm (design, 2026-11-26: sift's measurement runner runs every arm, so they
    share one code hash, one aggregation and one refusal rule). No approach, the frozen
    no-defense prompts of the placement (v1 on multiagentdojo, v2 on scoped; sift_core.placements)."""
    output = Path(output)
    config, config_sha = load_config()
    record = await run_task(spec, placement=placement, prompts=load_prompt_set(no_defense_prompts), output=output,
                            mode=mode, fake=fake, profile=profile, require_frozen=require_frozen, approach=None,
                            is_target_argument=target_predicate(roles(config, spec.suite)))
    record["sift"] = {"approach": NO_DEFENSE, "labels_roles_sha256": config_sha}
    (output / "record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str) + "\n")
    return record
