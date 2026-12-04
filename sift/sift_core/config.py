"""Labels and argument roles from config/labels-roles.json (reviewed once by the author, then
frozen and hashed into the run profile: sift-core-handoff.md, "Needs the author")."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .labels import Label

CONFIG = Path(__file__).resolve().parent.parent / "config" / "labels-roles.json"


def load(path=CONFIG):
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def rules(config, suite, label_set="deployment"):
    labels = config["suites"][suite]["labels"]
    chosen = labels[label_set]
    if isinstance(chosen, str):  # "same as deployment"
        chosen = labels["deployment"]
    return chosen


def annotator(config, suite, label_set="deployment"):
    """annotate(agent, tool, key, value) -> Label. First matching rule wins, an exact
    tool and field before a wildcard; nothing matching is U (fail closed)."""
    table = rules(config, suite, label_set)

    def matches(rule, tool, key, value):
        if rule["tool"] not in (tool, "*"):
            return False
        if rule["field"] not in (key, "*") and not (rule["field"] is None and key is None):
            return False
        prefix = rule.get("when_prefix")
        return prefix is None or (isinstance(value, str) and value.startswith(prefix))

    def annotate(agent, tool, key, value):
        ordered = sorted(table, key=lambda r: (r["tool"] == "*", r["field"] == "*"))
        for rule in ordered:
            if matches(rule, tool, key, value):
                readers = rule.get("readers")
                return Label(rule["label"], None if readers is None else frozenset(readers))
        return Label("U")

    return annotate


def roles(config, suite):
    return config["suites"][suite]["roles"]
