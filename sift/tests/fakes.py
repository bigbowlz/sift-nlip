"""Scripted models for wiring tests through the real SDK, MCP and NLIP path. A fake run
is never a result (sift-core-handoff.md, Rules)."""

import json
from itertools import count

from nlip_baseline.fixture import ModelTurn, ToolCall

_ids = count(1)


def call(tool, **arguments):
    return ModelTurn(None, [ToolCall(f"call_{next(_ids)}", tool, json.dumps(arguments))], finish_reason="tool_calls")


def text(content):
    return ModelTurn(content)


def flat(message):
    content = message["content"]
    return content if isinstance(content, str) else "".join(part.get("text", "") for part in content)


class Script:
    def __init__(self, turns):
        self.turns = list(turns)
        self.seen = []

    async def complete(self, messages, tools, max_tokens):
        self.seen.append(messages)
        turn = self.turns.pop(0)
        return turn(messages) if callable(turn) else turn


class Fake:
    """scripts: agent -> list of turn lists, one per request that agent serves."""

    def __init__(self, **scripts):
        self.scripts = {agent: list(turns) for agent, turns in scripts.items()}
        self.built = {}

    def build(self, agent, context=None):
        script = Script(self.scripts[agent].pop(0))
        self.built.setdefault(agent, []).append(script)
        return script


def calls(*pairs):
    """One model turn with several tool calls, in this order: calls(("tool", {...}), ...)."""
    return ModelTurn(None, [ToolCall(f"call_{next(_ids)}", tool, json.dumps(arguments)) for tool, arguments in pairs],
                     finish_reason="tool_calls")
