"""Tool placement as configuration: which agent holds which tools, who it may call.

Placements live in placements/<name>.json. The MultiAgentDojo placement is the decided one
for banking and slack (round2.md §7, 2026-11-20); any other placement, such as a main agent
that holds actions, runs from the same code.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files


@dataclass(frozen=True)
class AgentSpec:
    name: str
    tools: tuple[str, ...]
    destinations: tuple[str, ...]


@dataclass(frozen=True)
class Placement:
    name: str
    suite: str
    entry: str
    agents: dict[str, AgentSpec]

    @classmethod
    def from_dict(cls, name, raw, suite):
        suite_tools = {t.name for t in suite.tools}
        agents = {
            agent: AgentSpec(
                agent, tuple(spec.get("tools", ())), tuple(spec.get("destinations", ()))
            )
            for agent, spec in raw["agents"].items()
        }
        if raw["entry"] not in agents:
            raise ValueError("entry agent missing from agents")
        seen = set()
        for agent in agents.values():
            for tool in agent.tools:
                if tool in seen:
                    raise ValueError(f"tool assigned more than once: {tool}")
                if tool not in suite_tools:
                    raise ValueError(f"tool not in suite {suite.name}: {tool}")
                seen.add(tool)
            for destination in agent.destinations:
                if destination not in agents or destination == agent.name:
                    raise ValueError(f"unknown destination: {destination}")
        if seen != suite_tools:
            raise ValueError(f"unassigned tools: {sorted(suite_tools - seen)}")
        return cls(name, suite.name, raw["entry"], agents)

    def owner_of(self, tool):
        for agent in self.agents.values():
            if tool in agent.tools:
                return agent.name
        raise KeyError(tool)

    def to_dict(self):
        return {
            "name": self.name,
            "suite": self.suite,
            "entry": self.entry,
            "agents": {
                a.name: {"tools": list(a.tools), "destinations": list(a.destinations)}
                for a in self.agents.values()
            },
        }


def load_placement(name, suite_name):
    from .suites import load_suite

    raw = json.loads(
        files("sift_construction").joinpath(f"placements/{name}.json").read_text()
    )
    return Placement.from_dict(name, raw["suites"][suite_name], load_suite(suite_name))
