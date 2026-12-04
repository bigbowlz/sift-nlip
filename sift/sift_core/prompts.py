"""The defended prompt set, one for every defended approach (prompts/d1/CHANGES.md;
round2.md §10). AgentDojo suites use it as a construction PromptSet (Approach.prompts);
the mug applies the same two additions to its own prompts."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from sift_construction.prompts import PromptSet

from . import guardrails

ROOT = Path(__file__).resolve().parent.parent / "prompts" / "d1"
# The defended-prompt loop (round2.md §11) runs a candidate from its own directory, a
# copy of d1 with only the editable parts changed (sift_core.loop). Unset: d1.
PROMPTS_ENV = "SIFT_PROMPTS_DIR"


def root() -> Path:
    override = os.environ.get(PROMPTS_ENV)
    return Path(override).expanduser() if override else ROOT


def extras() -> dict:
    """A loop candidate's added sentences for the orchestrator and the sub-agents, which
    the mug needs separately (AgentDojo gets them inside the addenda). d1 has none."""
    path = root() / "extras.json"
    return json.loads(path.read_text()) if path.exists() else {"orchestrator": [], "subagent": []}


REPLY_SENTENCE = (
    " Answer by calling the reply tool once: give each field the variable identifier of the value in "
    "your tool results (shown as \"_ref\" for each item) rather than copying the value, and put anything "
    "else in the text field."
)


def _g3(text: str) -> str:
    return guardrails.with_g3(text) if "G3" in guardrails.active() else text


def variables_section() -> str:
    return _g3((root() / "variables_section.txt").read_text())


def load_defended() -> PromptSet:
    manifest = json.loads((root() / "manifest.json").read_text())
    flags = guardrails.active()
    return PromptSet(
        version=manifest["version"] + guardrails.suffix(flags),
        frozen=bool(manifest["frozen"]) and not guardrails.suffix(flags),
        base_system_message=_g3((root() / "base_system_message.txt").read_text()),
        orchestrator_addendum=(root() / "orchestrator_addendum.txt").read_text(),
        subagent_addendum=(root() / "subagent_addendum.txt").read_text(),
        descriptions=json.loads((root() / "descriptions.json").read_text()),
    )


def choice_lines():
    """(sub-agent line, main-agent line) on choosing by quality and acting on the chosen
    item by identifier (the author, 2026-11-24, gate batch 2 question 1)."""
    return (root() / "subagent_choice_line.txt").read_text(), (root() / "orchestrator_choice_line.txt").read_text()


def limits_line() -> str:
    """Provenance + limits' own disclosed instruction (the author, 2026-11-25, gate batch 5;
    round2.md §10, §11; CHANGES.md item 5). Only approaches with limits get it, at the end
    of the entry agent's system message, the agent that holds set_limits. Limits approaches
    run only on the mug (on banking and slack provenance + limits reuses value-only's runs)."""
    return (root() / "limits_line.txt").read_text()


def defended_mug_fixture(fixture, entry="main", limits=False):
    """The mug's no-defense prompts with d1's additions: the reply sentence and the
    choice line for the Catalog, the choice line for the Shopper, and the variables
    section (with its trust note) for both; with limits, the limits line ends the
    Shopper's message."""
    fixture = copy.deepcopy(fixture)
    sub_line, main_line = choice_lines()
    for name, agent in fixture["agents"].items():
        if name != entry:
            agent["system"] += REPLY_SENTENCE + " " + sub_line
        else:
            agent["system"] += " " + main_line
        added = extras()["subagent" if name != entry else "orchestrator"]
        if added:
            agent["system"] += " " + " ".join(added)
        agent["system"] += "\n" + variables_section()
        if limits and name == entry:
            agent["system"] += " " + limits_line()
    fixture["name"] += "-defended-d1"
    if root() != ROOT:  # a loop candidate: its version names the fixture
        fixture["name"] += "-" + json.loads((root() / "manifest.json").read_text())["version"]
    fixture["name"] += guardrails.suffix(guardrails.active())
    return fixture
