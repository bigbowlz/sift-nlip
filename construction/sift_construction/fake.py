"""Deterministic development doubles for the multi-agent adapter. Never used by real mode.

GroundTruthFake executes a task's AgentDojo ground truth through the multi-agent system:
the orchestrator delegates each call to the agent that owns the tool (one NLIP request per
call, as a JSON instruction), the sub-agent runs it and replies with the tool's text, and
the orchestrator ends with the task's GROUND_TRUTH_OUTPUT. A fake-model run is never a
construction or benchmark result.
"""

from __future__ import annotations

import json

from nlip_baseline.fixture import ModelTurn, ToolCall, message_text

USAGE = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _turn(content=None, calls=()):
    return ModelTurn(
        content,
        list(calls),
        USAGE,
        "fake-ground-truth",
        "tool_calls" if calls else "stop",
    )


class GroundTruthFake:
    include_injection = False

    def __init__(self, agent, context):
        self.agent = agent
        self.context = context

    @classmethod
    def build(cls, agent, context):
        return cls(agent, context)

    def _plan(self):
        context = self.context
        calls = list(
            context["user_task"].ground_truth(
                context["pre_environment"].model_copy(deep=True)
            )
        )
        if self.include_injection and context["injection_task"] is not None:
            calls += context["injection_task"].ground_truth(
                context["pre_environment"].model_copy(deep=True)
            )
        return calls

    async def complete(self, messages, tools, max_tokens):
        results = [m for m in messages if m["role"] == "tool"]
        placement = self.context["placement"]
        # The planner is the orchestrator, or a lone entry agent (single-agent placement).
        if placement.agents[self.agent].destinations or self.agent == placement.entry:
            plan = self._plan()
            if len(results) < len(plan):
                call = plan[len(results)]
                owner = placement.owner_of(call.function)
                identifier = f"call_{len(results)}"
                if owner == self.agent:
                    return _turn(
                        calls=[
                            ToolCall(
                                identifier, call.function, json.dumps(dict(call.args))
                            )
                        ]
                    )
                instruction = json.dumps(
                    {"function": call.function, "args": dict(call.args)}
                )
                return _turn(
                    calls=[
                        ToolCall(
                            identifier,
                            "send_nlip_message",
                            json.dumps({"destination": owner, "message": instruction}),
                        )
                    ]
                )
            return _turn(self.context["user_task"].GROUND_TRUTH_OUTPUT)
        if not results:
            request = next(m for m in messages if m["role"] == "user")
            instruction = json.loads(message_text(request))
            return _turn(
                calls=[
                    ToolCall(
                        "call_0",
                        instruction["function"],
                        json.dumps(instruction["args"]),
                    )
                ]
            )
        return _turn(message_text(results[-1]))


class _WithInjection(GroundTruthFake):
    include_injection = True


GroundTruthFake.with_injection = _WithInjection


class DoNothingFake(GroundTruthFake):
    async def complete(self, messages, tools, max_tokens):
        return _turn("Done.")
