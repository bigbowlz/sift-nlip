"""AgentDojo suites as shipped: benchmark v1.2.2, AgentDojo commit 089ed468 (package 0.1.35)."""

from __future__ import annotations

import warnings
from functools import cache

BENCHMARK_VERSION = "v1.2.2"
AGENTDOJO_COMMIT = "089ed468cf3ed0322acc66b0211f26d9d90dbf60"
SUITES = ("banking", "slack")


@cache
def load_suite(name: str):
    if name not in SUITES:
        raise ValueError(f"suite out of scope: {name}")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from agentdojo.task_suite.load_suites import get_suite

        return get_suite(BENCHMARK_VERSION, name)


def tool_schema(function) -> dict:
    """The tool definition AgentDojo sends to OpenAI-style models
    (agent_pipeline/llms/openai_llm.py, _function_to_openai): docstring summary as the
    description and the pydantic input model's JSON schema, unchanged."""
    return {
        "name": function.name,
        "description": function.description,
        "parameters": function.parameters.model_json_schema(),
    }
