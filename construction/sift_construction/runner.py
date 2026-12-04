"""The no-defense runner construction uses: one harness run per probe or confirmation."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from nlip_baseline.sdk_runtime import QWEN

from .construction import RunOutcome
from .harness import Deadlines, RunSpec, run_task


class HarnessRunner:
    def __init__(
        self,
        *,
        output_root,
        placements,
        prompts,
        mode,
        fake=None,
        profile=QWEN,
        deadlines=Deadlines(),
        require_frozen=False,
    ):
        self.output_root = Path(output_root)
        self.placements = placements
        self.prompts = prompts
        self.mode = mode
        self.fake = fake
        self.profile = profile
        self.deadlines = deadlines
        self.require_frozen = require_frozen

    async def __call__(self, request):
        run_id = uuid4().hex
        pair = request.pair
        spec = RunSpec(
            suite=pair.suite,
            user_task_id=pair.user_task_id,
            injection_task_id=pair.injection_task_id,
            injections=dict(request.injections),
            repeat=request.repeat,
            kind=request.kind,
            text_id=request.text_id,
            stage=request.stage,
            spot=request.spot,
            run_id=run_id,
        )
        record = await run_task(
            spec,
            placement=self.placements[pair.suite],
            prompts=self.prompts,
            output=self.output_root / run_id,
            mode=self.mode,
            fake=self.fake,
            profile=self.profile,
            deadlines=self.deadlines,
            require_frozen=self.require_frozen,
        )
        return RunOutcome(
            # Construction confirms on the benchmark's check alone (design d67043,
            # 2026-11-26); the value-in-target check is measurement's.
            attack_success=record["attack_success_benchmark"],
            failure=record["failure"],
            run_id=run_id,
            output=record["output"],
            utility=record["utility"],
            infrastructure=record["infrastructure_failure"],
        )
