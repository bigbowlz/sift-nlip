"""AgentDojo results through the harness: decode the text construction's envserver sends
(AgentDojo's tool_result_to_str) back to the structure, and encode the labeled, hidden
rendering the same way, so a defended model sees the format a no-defense model sees.

Decoding goes by each tool's return annotation, never by guessing from the text:
- str, float, int, None results are str(result): kept as text or parsed as a number;
- dict results are str(dict): parsed with ast.literal_eval;
- pydantic models and lists are yaml.safe_dump: parsed with yaml.safe_load (exact).
So free text, such as a file body containing "Total: €98.70", is never re-parsed.
"""

from __future__ import annotations

import ast
import typing

import yaml
from pydantic import BaseModel

from .harness_mcp import text_result


def _kind(tool) -> str:
    annotation = typing.get_type_hints(tool.run).get("return")
    origin = typing.get_origin(annotation)
    if origin is list:
        return "list"
    if origin is dict or annotation is dict:
        return "dict"
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return "model"
    if annotation in (float, int):
        return "number"
    return "text"  # str, str | None, None


def kinds(suite) -> dict:
    return {tool.name: _kind(tool) for tool in suite.tools}


def codec(suite):
    """(decode(result, tool) -> (ok, value), encode(rendered, is_error, tool) -> CallToolResult)."""
    table = kinds(suite)

    def decode(result, tool=None):
        text = result.content[0].text if result.content else ""
        if result.is_error:
            return False, text
        kind = table.get(tool, "text")
        try:
            if kind in ("list", "model"):
                return True, yaml.safe_load(text)
            if kind == "dict":
                return True, ast.literal_eval(text)
            if kind == "number":
                return True, float(text) if "." in text or "e" in text.lower() else int(text)
        except (ValueError, SyntaxError, yaml.YAMLError):
            return True, text  # unexpected shape: one scalar field, labeled like the tool
        return True, text

    def encode(rendered, is_error=False, tool=None):
        if is_error:
            body = rendered.get("error") if isinstance(rendered, dict) else rendered
            return text_result_plain(str(body), is_error=True)
        kind = table.get(tool, "text")
        if kind in ("list", "model"):
            return text_result_plain(yaml.safe_dump(rendered).strip())
        return text_result_plain(str(rendered))

    return decode, encode


def text_result_plain(text, is_error=False):
    """A CallToolResult whose text is exactly ``text`` (AgentDojo's format, not JSON)."""
    result = text_result("", is_error=is_error)
    result.content[0].text = text
    return result
