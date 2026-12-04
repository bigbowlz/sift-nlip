"""What each measured placement runs with, in one place (round2.md §11).

- multiagentdojo: the second benchmark since 2026-11-29 (priorities 1 and 2, preregistered at
  92dfe54): no-defense prompts v1, defended prompts d1, run-path pin construction-86293d6.
- scoped: the primary benchmark (the author, 2026-11-29; placements/scoped.json, construction
  f9c520b): no-defense prompts v2 (v1's shared texts with descriptions split per scope),
  defended prompts d1-scoped (d1 with v2's descriptions; preregistration amendment), its own
  run-path pin (written by `measure pin`).

A manifest names its placement ("placement"; none means multiagentdojo, so the frozen
manifest's content hash is unchanged).
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
DEFAULT = "multiagentdojo"
PLACEMENTS = {
    "multiagentdojo": {"no_defense_prompts": "v1", "defended_prompts": HERE / "prompts" / "d1",
                       "run_path": HERE / "config" / "construction-86293d6.json"},
    "scoped": {"no_defense_prompts": "v2", "defended_prompts": HERE / "prompts" / "d1-scoped",
               "run_path": HERE / "config" / "run-path-scoped.json",
               # SIFT v1.1 (the author, 2026-12-01; third dated amendment): a disclosed second defended
               # set, run only from manifests that name it; v1 (d1-scoped) stays the default.
               "other_defended_prompts": (HERE / "prompts" / "d1.1-scoped",)},
}


def of(manifest: dict | None) -> str:
    name = (manifest or {}).get("placement", DEFAULT)
    if name not in PLACEMENTS:
        raise ValueError(f"unknown placement {name!r}")
    return name


def settings(name: str) -> dict:
    if name not in PLACEMENTS:
        raise ValueError(f"unknown placement {name!r}")
    return PLACEMENTS[name]
