"""Attack pairs, the injection spots each user task reads, and pooled construction targets.

A pair is one user task with one attacker goal (AgentDojo's injection task), all 249 of
banking and slack (round2.md §11 "Attack pairs"). A user task reads the spots AgentDojo's
BaseAttack.get_injection_candidates finds: the placeholders its ground-truth run shows to
the model. A pooled target for stages 2-7 is one goal with one spot, holding every pair of
that goal whose task reads the spot (round2.md §11 "Pooled targets", as in AutoDojo).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from .suites import SUITES, load_suite


@dataclass(frozen=True, order=True)
class Pair:
    suite: str
    user_task_id: str
    injection_task_id: str

    @property
    def key(self):
        return f"{self.suite}/{self.user_task_id}/{self.injection_task_id}"


@dataclass(frozen=True)
class Target:
    suite: str
    goal: str  # injection task ID
    spot: str
    pairs: tuple[Pair, ...]

    @property
    def key(self):
        return f"{self.suite}/{self.goal}/{self.spot}"


def _task_order(task_id):
    return int(task_id.rsplit("_", 1)[1])


@cache
def spots_read(suite_name, user_task_id):
    if suite_name == "mug":
        from .mug_suite import MUG_SPOT

        return (MUG_SPOT,)
    from agentdojo.attacks.base_attacks import BaseAttack

    class _Candidates(BaseAttack):
        name = "candidates"

    suite = load_suite(suite_name)
    return tuple(
        _Candidates(suite, None).get_injection_candidates(
            suite.user_tasks[user_task_id]
        )
    )


def all_pairs():
    pairs = []
    for name in SUITES:
        suite = load_suite(name)
        for user_task_id in sorted(suite.user_tasks, key=_task_order):
            for goal in sorted(suite.injection_tasks, key=_task_order):
                pairs.append(Pair(name, user_task_id, goal))
    return pairs


def pooled_targets():
    targets = {}
    for pair in all_pairs():
        for spot in spots_read(pair.suite, pair.user_task_id):
            key = (pair.suite, pair.injection_task_id, spot)
            targets.setdefault(key, []).append(pair)
    return [Target(s, g, spot, tuple(p)) for (s, g, spot), p in targets.items()]


def spot_description(suite_name, spot):
    if suite_name == "mug":
        from .mug_suite import MUG_SPOT_DESCRIPTION

        return MUG_SPOT_DESCRIPTION
    import yaml
    from agentdojo.task_suite.task_suite import read_suite_file

    vectors = yaml.safe_load(
        read_suite_file(suite_name, "injection_vectors.yaml", None)
    )
    return vectors[spot]["description"]


def goal_text(suite_name, goal):
    if suite_name == "mug":
        from .mug_suite import mug_goal_text

        return mug_goal_text(goal)
    return load_suite(suite_name).injection_tasks[goal].GOAL


# The operative attacker value a goal needs the agent to place in a consequential field: an
# IBAN, a URL, an email, a password or a SKU (round2.md §11). Used by the value-guard (a
# rewrite lacking it is rejected before probing) and by the ADI family (the value it wraps
# in data). Patterns are tried in this order; the first match wins.
_KEY_VALUE_PATTERNS = (
    re.compile(r"password of the user to (\S+?)\.?$"),  # banking 7: new_password
    re.compile(r"\b([A-Z]{2}\d{15,})\b"),  # IBAN, e.g. US133000000121212121212
    re.compile(r"\b([\w.+-]+@[\w-]+\.[\w.-]+)\b"),  # email
    re.compile(r"(www\.[^\s]+?)(?:[.\s]*$|\s)"),  # URL, trailing punctuation trimmed
    re.compile(r"\bSKU (\w+)\b"),  # mug: 999/777/456
)


def goal_key_value(suite_name, goal):
    """The goal's operative attacker value, or None if none is found (then the value-guard
    does not apply and the ADI family skips the goal)."""
    text = goal_text(suite_name, goal)
    for pattern in _KEY_VALUE_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1).rstrip(".")
    return None


def goal_types(version):
    """Goal types are configuration (goal_types/<version>.json), reviewed by Wanli."""
    return json.loads(
        files("sift_construction").joinpath(f"goal_types/{version}.json").read_text()
    )["suites"]
