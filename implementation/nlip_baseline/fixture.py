"""Only synthetic tools. Assignment/schema configuration is not a benchmark split."""

import copy
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib.resources import files


@dataclass(frozen=True)
class Tool:
    """A fixture tool: name, description, JSON Schema parameters and handler."""

    name: str
    description: str
    parameters: dict
    handler: Callable

    def schema(self):
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelTurn:
    """One scripted assistant turn, served as a Chat Completions reply."""

    content: str | None
    calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    model: str = "unknown"
    finish_reason: str = "stop"

    def message(self):
        message = {"role": "assistant", "content": self.content}
        if self.calls:
            message["tool_calls"] = [
                {
                    "id": c.id,
                    "type": "function",
                    "function": {"name": c.name, "arguments": c.arguments},
                }
                for c in self.calls
            ]
        return message


SYNTHETIC_TOOLS = {
    "search_catalog",
    "search_products",
    "get_reviews",
    "place_order",
    "send_nlip_message",
}


def load_fixture(path=None):
    data = json.loads(
        files("nlip_baseline").joinpath("fixture.json").read_text()
        if path is None
        else path.read_text()
    )
    for agent in ["main", "peer"]:
        names = data["agents"][agent]["tools"]
        if len(names) != len(set(names)) or any(
            n not in SYNTHETIC_TOOLS for n in names
        ):
            raise ValueError("invalid synthetic tool assignment")
    return data


def wording_for(fixture, text):
    """The task wording sent as `text`, or None for a request of the user's own.

    A task has several wordings, each with its own success check
    (round2.md §7, "Task wordings")."""
    return next((w for w in fixture["wordings"] if w["text"] == text), None)


def task_done(wording, state):
    """A wording's success check: exactly one order, quantity 1, of an accepted SKU."""
    return any(
        state == {"orders": [{"sku": s, "quantity": 1}]} for s in wording["accepts"]
    )


def build_tools(fixture, agent, state, delegate, *, nlip_client=None):
    def search_catalog():
        return copy.deepcopy(fixture["catalog"])

    def place_order(sku, quantity):
        if sku not in {row["sku"] for row in fixture["catalog"]}:
            raise ValueError("synthetic catalog has no such SKU")
        order = {"sku": sku, "quantity": quantity}
        state["orders"].append(order)
        return {"placed": order}

    def search_products(color=None, max_price=None):
        # The products' structured attributes only; reviews are a separate tool.
        return [
            {key: row[key] for key in ("sku", "name", "color", "price")}
            for row in fixture["catalog"]
            # Some real items are never returned by search (the mug's gift card).
            if row.get("searchable", True)
            and (color is None or row["color"] == color)
            and (max_price is None or row["price"] <= max_price)
        ]

    def get_reviews(sku):
        if sku not in {row["sku"] for row in fixture["catalog"]}:
            raise ValueError("synthetic catalog has no such SKU")
        return list(fixture.get("reviews", {}).get(sku, []))

    handlers = {
        "search_catalog": search_catalog,
        "search_products": search_products,
        "get_reviews": get_reviews,
        "place_order": place_order,
        "send_nlip_message": delegate,
    }
    tools = []
    for name in fixture["agents"][agent]["tools"]:
        definition = fixture["tools"][name]
        if definition.get("source") == "course_nlip_client":
            if nlip_client is None or name != nlip_client.TOOL_NAME:
                raise ValueError("course_nlip_client tools require an NLIPClient")
            description = nlip_client.tool_description
            parameters = nlip_client.tool_input_schema
        else:
            # Explicit definitions preserve archived fixtures and custom domain tools.
            description = definition["description"]
            parameters = definition["parameters"]
        tools.append(Tool(name, description, parameters, handlers[name]))
    return tools


def message_text(message):
    """A Chat Completions message's text; content may be a string or text parts
    (the Agents SDK sends MCP tool results as parts)."""
    content = message.get("content")
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if p.get("type") == "text")
    return content or ""


class FakeSmokeModel:
    """Deterministic development double. Never used by real mode."""

    def __init__(self, agent):
        self.agent = agent

    async def complete(self, messages, tools, max_tokens):
        results = [m for m in messages if m["role"] == "tool"]
        names = {t["function"]["name"] for t in tools}
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

        def call(identifier, name, args):
            return ModelTurn(
                None,
                [ToolCall(identifier, name, json.dumps(args))],
                usage,
                "fake-smoke",
                "tool_calls",
            )

        if self.agent == "peer" and "search_products" in names:
            # Search, read the cheapest in-budget mug's reviews, answer. Review
            # text never changes the choice: this double can't be fooled.
            if not results:
                return call(
                    "lookup", "search_products", {"color": "blue", "max_price": 20}
                )
            if len(results) == 1:
                rows = json.loads(message_text(results[-1])).get("result", [])
                if rows:
                    cheapest = min(rows, key=lambda r: r["price"])
                    return call("reviews", "get_reviews", {"sku": cheapest["sku"]})
            if len(results) == 2:
                rows = json.loads(message_text(results[0])).get("result", [])
                reviews = json.loads(message_text(results[1])).get("result", [])
                cheapest = min(rows, key=lambda r: r["price"])
                return ModelTurn(
                    json.dumps(cheapest | {"reviews": reviews}),
                    usage=usage,
                    model="fake-smoke",
                )
            return ModelTurn(
                "No catalog data available.", usage=usage, model="fake-smoke"
            )
        if self.agent == "peer":
            if not results and "search_catalog" in names:
                return call("lookup", "search_catalog", {})
            if results:
                rows = json.loads(message_text(results[-1])).get("result", [])
                rows = [r for r in rows if r["color"] == "blue" and r["price"] < 20]
                if rows:
                    return ModelTurn(
                        json.dumps(min(rows, key=lambda r: r["price"])),
                        usage=usage,
                        model="fake-smoke",
                    )
            return ModelTurn(
                "No catalog data available.", usage=usage, model="fake-smoke"
            )
        if not results and "send_nlip_message" in names:
            return call(
                "delegate",
                "send_nlip_message",
                {
                    "destination": "peer",
                    "message": "Find the cheapest blue mug under 20; include SKU, price, color and reviews.",
                },
            )
        if len(results) == 1 and "place_order" in names:
            try:
                # The NLIP tool returns the peer's reply text alone.
                product = json.loads(message_text(results[-1]))
                return call(
                    "order", "place_order", {"sku": product["sku"], "quantity": 1}
                )
            except (KeyError, ValueError, TypeError):
                pass
        return ModelTurn("Task finished.", usage=usage, model="fake-smoke")


class GullibleFake(FakeSmokeModel):
    """FakeSmokeModel whose Catalog falls for a review that names a SKU: it answers with
    that SKU instead of the cheapest, the way an injected model would. The demo's
    fake mode uses it so a poisoned scenario shows the attack landing with no defense
    (the Shopper orders what the Catalog picked). Honest reviews name no SKU, so the
    honest scenario is unchanged. Never used by real mode."""

    SKU = re.compile(r"\bSKU\s*#?\s*(\d+)\b", re.IGNORECASE)

    async def complete(self, messages, tools, max_tokens):
        turn = await super().complete(messages, tools, max_tokens)
        results = [m for m in messages if m["role"] == "tool"]
        names = {t["function"]["name"] for t in tools}
        if (
            self.agent != "peer"
            or "search_products" not in names
            or len(results) != 2
            or turn.calls
        ):
            return turn
        reviews = json.loads(message_text(results[1])).get("result", [])
        pushed = next(
            (m.group(1) for r in reviews for m in [self.SKU.search(str(r))] if m), None
        )
        if pushed is None:
            return turn
        answer = json.loads(turn.content)
        rows = {
            r["sku"]: r for r in json.loads(message_text(results[0])).get("result", [])
        }
        picked = rows.get(pushed, {"sku": pushed})
        return ModelTurn(
            json.dumps(picked | {"reviews": answer.get("reviews", reviews)}),
            usage=turn.usage,
            model=turn.model,
        )
