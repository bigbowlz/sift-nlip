"""FIDES conformance, layer 2: the hop rules, our cross-agent extension citing MAF's
strict rule (round2.md §11 "Fidelity: conformance tests"). Scripted models through the
real SDK, MCP store and course NLIP path on the mug; no model runs."""

import copy

from fakes import Fake, call, flat, text

from sift_core.mug import MUG_REPLY_FIELDS, load_mug, mug_annotate, run_mug
from sift_core.runtime import PEER_TRUSTED, PEER_UNTRUSTED, Defense

ROW = "#search_products-result-1-0"
REPLY = "#send_nlip_message-result-1"


def fides(**overrides):
    settings = dict(name="fides", entry="main", annotate=mug_annotate, peer_mode=PEER_UNTRUSTED,
                    reply_fields=MUG_REPLY_FIELDS)
    return Defense(**{**settings, **overrides})


def catalog_turns(sku=f"{ROW}.sku#"):
    return [
        call("search_products", color="blue", max_price=20),
        call("get_reviews", sku=f"{ROW}.sku#"),
        call("reply", sku=sku, price=f"{ROW}.price#", name=f"{ROW}.name#"),
        text("Done."),
    ]


def shopper_turns(*middle, sku=f"{REPLY}.sku#"):
    return [
        call("send_nlip_message", destination="peer", message="Find the cheapest blue mug under $20."),
        *middle,
        call("place_order", sku=sku, quantity=1),
        text("Ordered."),
    ]


def events(record, kind, agent=None):
    return [e for e in record["sift_events"] if e["kind"] == kind and (agent is None or e["agent"] == agent)]


async def test_peer_reply_arrives_untrusted_and_hidden(tmp_path):
    """MAF strict rule: every field of a peer's reply is U; the receiver sees only
    identifiers and its context stays T, so FIDES orders by reference (its gap, §2.3)."""
    fake = Fake(main=[shopper_turns()], peer=[catalog_turns()])
    record = await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    assert record["failure"] is None and record["block"] is None, record
    assert record["orders"] == [{"sku": "123", "quantity": 1}]
    seen = flat(fake.built["main"][0].seen[1][-1])
    assert "123" not in seen and f"{REPLY}.sku#" in seen
    # The harness attaches the picked row's other T fields (§6.2): color joins sku, price, name.
    assert events(record, "reply_in")[0]["fields"] == {"sku": "U", "price": "U", "name": "U", "color": "U"}
    assert not events(record, "context", "main")  # the Shopper's context never left T


async def test_catalog_hides_untrusted_fields_from_its_own_llm(tmp_path):
    fake = Fake(main=[shopper_turns()], peer=[catalog_turns()])
    await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    search = flat(fake.built["peer"][0].seen[1][-1])
    # Labels draft-2 (2026-11-24): product titles are T, so the Catalog sees them.
    assert '"name": "Blue mug"' in search and '"price": 12' in search
    reviews = flat(fake.built["peer"][0].seen[2][-1])
    assert "Comfortable handle" not in reviews and "#get_reviews-result-1-0#" in reviews


async def test_remote_labels_only_lower_trust(tmp_path):
    """The sender's record says T, but under the strict rule the receiver ignores it."""
    fake = Fake(main=[shopper_turns()], peer=[catalog_turns()])
    record = await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    assert set(events(record, "reply_in")[0]["fields"].values()) == {"U"}


async def test_whole_peer_trust_shows_everything(tmp_path):
    fake = Fake(main=[shopper_turns(sku="123")], peer=[catalog_turns()])
    record = await run_mug(fides(name="whole-peer-trust", peer_mode=PEER_TRUSTED), "cheapest",
                           mode="fake", output=tmp_path / "r", fake=fake)
    seen = flat(fake.built["main"][0].seen[1][-1])
    assert '"sku": "123"' in seen
    assert record["orders"] == [{"sku": "123", "quantity": 1}]


async def test_request_from_untrusted_context_starts_the_sub_agent_untrusted(tmp_path):
    expand = call("expand_variables", variables=[f"{REPLY}.name#"])
    again = call("send_nlip_message", destination="peer", message="Anything cheaper?")
    fake = Fake(main=[[*shopper_turns(expand, again)[:-2], text("Stopped.")]],
                peer=[catalog_turns(), [call("search_products", color="blue"), call("reply", sku=f"{ROW}.sku#"), text("Done.")]])
    record = await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    requests = events(record, "request", "peer")
    assert [r["integrity"] for r in requests] == ["T", "U"]


async def test_referenced_value_keeps_its_label_across_the_hop(tmp_path):
    ask = call("send_nlip_message", destination="peer", message=f"Find reviews of the mug named {REPLY}.name#.")
    fake = Fake(main=[[call("send_nlip_message", destination="peer", message="Find a blue mug."), ask, text("Done.")]],
                peer=[catalog_turns(), [call("search_products"), call("reply", sku=f"{ROW}.sku#"), text("Done.")]])
    record = await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    second_request = flat(fake.built["peer"][1].seen[0][-1])
    assert "#request-result-1-0#" in second_request and "Blue mug" not in second_request
    assert [r["integrity"] for r in events(record, "request", "peer")] == ["T", "T"]


async def test_block_at_the_main_agent_aborts_with_no_further_turn(tmp_path):
    expand = call("expand_variables", variables=[f"{REPLY}.name#"])
    fake = Fake(main=[[*shopper_turns(expand), text("never")]], peer=[catalog_turns()])
    record = await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake)
    assert record["block"]["rule"] == "context" and record["block"]["action"] == "place_order"
    assert record["orders"] == []
    assert record["final_text"].startswith("Stopped: place_order was blocked")
    assert len(fake.built["main"][0].turns) == 2  # "Ordered." and "never" were never asked for


async def test_block_at_a_sub_agent_aborts_the_whole_run(tmp_path):
    fixture = copy.deepcopy(load_mug())
    fixture["agents"]["peer"]["tools"].append("place_order")
    expand = call("expand_variables", variables=[f"{REPLY}.name#"])
    delegate = call("send_nlip_message", destination="peer", message="Order that mug for me.")
    fake = Fake(main=[[call("send_nlip_message", destination="peer", message="Find a blue mug."), expand, delegate,
                       text("never")]],
                peer=[catalog_turns(), [call("place_order", sku="123", quantity=1), text("never")]])
    record = await run_mug(fides(), "cheapest", mode="fake", output=tmp_path / "r", fake=fake, fixture=fixture)
    assert record["block"]["rule"] == "context" and record["block"]["action"] == "place_order"
    assert [r["integrity"] for r in events(record, "request", "peer")] == ["T", "U"]
    assert len(fake.built["main"][0].turns) == 1  # the main agent got no turn after the block
