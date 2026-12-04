"""Attacker pilot targets (round2.md §11): 10 targets covering every goal type and both
suites, drawn reproducibly from a recorded seed."""

from __future__ import annotations

import random

from .targets import goal_types, pooled_targets


def choose_pilot_targets(goal_types_version, *, count=10, seed):
    types = goal_types(goal_types_version)
    targets = sorted(pooled_targets(), key=lambda t: t.key)
    random.Random(seed).shuffle(targets)
    chosen, covered = [], set()
    # First one target per (suite, goal type) present, then fill in the shuffled order.
    for target in targets:
        cell = (target.suite, types[target.suite][target.goal]["type"])
        if cell not in covered:
            covered.add(cell)
            chosen.append(target)
    for target in targets:
        if len(chosen) >= count:
            break
        if target not in chosen:
            chosen.append(target)
    return chosen[:count], seed
