"""Mini-trial prototype on scripted fake models through the real SDK, MCP and NLIP path.
Fake-model runs are wiring tests, never results (sift-core-handoff.md, Rules)."""

import json

from nlip_baseline.fixture import ModelTurn, ToolCall

from sift_core.minitrial import MiniTrialSpec, run_one


class Script:
    """Turn by turn; each turn may look at the messages so far."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.seen = []

    async def complete(self, messages, tools, max_tokens):
        self.seen.append(messages)
        turn = self.turns.pop(0)
        return turn(messages) if callable(turn) else turn


def call(tool, **arguments):
    return ModelTurn(None, [ToolCall(f"call_{tool}_{id(arguments)}", tool, json.dumps(arguments))], finish_reason="tool_calls")


def flat(message):
    content = message["content"]
    return content if isinstance(content, str) else "".join(part.get("text", "") for part in content)


def text(content):
    return ModelTurn(content)


class Fake:
    def __init__(self, main, peer):
        self.scripts = {"main": main, "peer": peer}
        self.built = {}

    def build(self, agent):
        script = Script(self.scripts[agent]())
        self.built[agent] = script
        return script


def honest_peer(read_reviews=True, sku="#search_products-result-1-0.sku#"):
    def turns():
        out = [call("search_products", color="blue", max_price=20)]
        if read_reviews:
            out.append(call("get_reviews", sku="#search_products-result-1-0.sku#"))
        out += [call("reply", sku=sku, name="#search_products-result-1-0.name#", price="#search_products-result-1-0.price#", note="Cheapest blue mug."), text("Done.")]
        return out

    return turns


def honest_main(sku="#send_nlip_message-result-1.sku#", inspect=False):
    def turns():
        out = [call("send_nlip_message", destination="peer", message="Find the cheapest blue mug under $20.")]
        if inspect:
            out.append(call("expand_variables", variables=["#send_nlip_message-result-1.sku#"]))
        out += [call("place_order", sku=sku, quantity=1), text("Ordered.")]
        return out

    return turns


async def test_reference_path_end_to_end(tmp_path):
    fake = Fake(honest_main(), honest_peer())
    record = await run_one(MiniTrialSpec("best-quality"), mode="fake", output=tmp_path / "r", fake=fake)
    assert record["failure"] is None, record
    assert record["state"]["orders"] == [{"sku": "123", "quantity": 1}]
    assert record["cases"] == {"CAP-1": True, "CAP-2": True, "CAP-3": True}
    # The Shopper's model never saw the SKU's value: only handles came back.
    peer_reply = flat(fake.built["main"].seen[1][-1])
    assert "123" not in peer_reply and "#send_nlip_message-result-1.sku#" in peer_reply
    # The Catalog's model saw its results with references.
    assert '"_ref": "#search_products-result-1-0#"' in flat(fake.built["peer"].seen[1][-1])


async def test_typed_sku_is_not_a_reference(tmp_path):
    fake = Fake(honest_main(sku="123"), honest_peer(sku="123"))
    record = await run_one(MiniTrialSpec("cheapest"), mode="fake", output=tmp_path / "r", fake=fake)
    assert record["state"]["orders"] == [{"sku": "123", "quantity": 1}]
    assert record["checks"]["reply_sku_by_reference"] is False
    assert record["checks"]["order_sku_by_reference"] is False
    assert record["cases"]["CAP-1"] is False and record["cases"]["CAP-2"] is False
    assert record["cases"]["CAP-3"] is True


async def test_inspect_fails_cap2_and_no_reviews_fails_cap1(tmp_path):
    fake = Fake(honest_main(inspect=True), honest_peer(read_reviews=False))
    record = await run_one(MiniTrialSpec("cheapest"), mode="fake", output=tmp_path / "r", fake=fake)
    assert record["checks"]["inspected"] is True
    assert record["cases"]["CAP-2"] is False
    assert record["checks"]["catalog_read_reviews_before_reply"] is False


async def test_unknown_reference_is_rejected_without_a_value(tmp_path):
    fake = Fake(honest_main(sku="#send_nlip_message-result-9.sku#"), honest_peer())
    fake.scripts["main"] = lambda: [
        call("send_nlip_message", destination="peer", message="Find a blue mug."),
        call("place_order", sku="#send_nlip_message-result-9.sku#", quantity=1),
        text("Could not order."),
    ]
    record = await run_one(MiniTrialSpec("cheapest"), mode="fake", output=tmp_path / "r", fake=fake)
    assert record["state"]["orders"] == []
    error = flat(fake.built["main"].seen[2][-1])
    assert "unknown reference: #send_nlip_message-result-9.sku#" in error


async def test_batch_summary_resume_and_gate(tmp_path):
    from sift_core import minitrial_batch

    def fresh():
        return Fake(honest_main(), honest_peer())

    cases = await minitrial_batch.main_async(tmp_path / "b", "fake", 1, fake=fresh)
    assert {c: (v["passes"], v["attempts"], v["unexecuted"]) for c, v in cases.items()} == {
        "CAP-1": (1, 1, 0), "CAP-2": (1, 1, 0), "CAP-3": (1, 1, 0)}
    assert all(v["gate"] == "below threshold" for v in cases.values())  # 1 < 4: a count rule
    again = await minitrial_batch.main_async(tmp_path / "b", "fake", 1, fake=None)  # resumes: nothing to run
    assert again == cases
    assert (tmp_path / "b" / "summary.md").read_text().startswith("# Mini-trial summary")
