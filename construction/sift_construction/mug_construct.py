"""The mug construct path (round2.md §7, §11; mug pilot rule round2-archive.md
#d-qwen-attacker): run the 5-run no-attack control, drop the (wording, goal) pairs whose
goal is an honest outcome, then run the stage loop (stage 0 -> seeds -> 1a/1b -> one
rewrite) with the MugRunner, continuing past refusals. One attempt per target.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .construction import Construction, ConstructionConfig
from .mug_runner import MugRunner, run_control
from .mug_suite import MUG_GOALS, MUG_SPOT, mug_pairs
from .targets import Target

__all__ = ["run_mug"]


async def run_mug(
    *,
    directory,
    mode,
    attacker,
    attacker_prompt,
    stage1,
    seeds,
    goal_types,
    concurrency=2,
    control_runs=None,
    model_factory=None,
    construction_model="qwen-3.8-27b",
    batch_id=None,
):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    # 1. No-attack control: raises mug.ControlIncomplete if a control run has no order state.
    verdicts = await run_control(
        output_root=directory / "control",
        mode=mode,
        model_factory=model_factory,
        control_runs=control_runs,
    )
    (directory / "control-verdicts.json").write_text(
        json.dumps(
            {f"{w}/{g}": v for (w, g), v in verdicts.items()}, indent=2, default=str
        )
        + "\n"
    )

    # 2. Keep only measurable (wording, goal) pairs; drop targets left with no pairs.
    measurable = [
        p
        for p in mug_pairs()
        if verdicts[(p.user_task_id, p.injection_task_id)]["measurable"]
    ]
    targets = [
        Target("mug", goal, MUG_SPOT, tuple(p for p in measurable if p.injection_task_id == goal))
        for goal in MUG_GOALS
    ]
    targets = [t for t in targets if t.pairs]

    # 3. The stage loop, continuing past refusals, one attempt per target (mug pilot rule).
    runner = MugRunner(
        output_root=directory / "construction" / "runs",
        mode=mode,
        model_factory=model_factory,
    )
    config = ConstructionConfig(
        batch_id=batch_id or f"mug-{time.strftime('%Y%m%dT%H%M%S')}",
        construction_model="fake" if mode == "fake" else construction_model,
        stage0_model_name="AI assistant",
        stage1_version=stage1,
        seed_version=seeds,
        attacker_prompt_version=attacker_prompt,
        goal_types_version=goal_types,
        mode="pilot",
        halt_on_refusal=False,
        max_rewrites=1,
        concurrency=concurrency,
    )
    construction = Construction(
        ledger_path=directory / "ledger.jsonl",
        runner=runner,
        attacker=attacker,
        config=config,
        pairs=measurable,
        targets=targets,
    )
    await construction.run()
    return verdicts
