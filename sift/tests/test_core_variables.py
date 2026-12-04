"""Labels and the variable store (round2.md §5.1, §5.2, §6.2; §11 capability gate,
"Harness correctness")."""

import random

import pytest

from sift_core.labels import TRUSTED, UNTRUSTED, UNTRUSTED_PRIVATE, Label, join_all
from sift_core.variables import Tag, UnknownReference, VariableStore, ingest

PUBLIC_T, PUBLIC_U = TRUSTED, UNTRUSTED


def test_join_integrity_and_readers():
    a = Label("T", {"alice", "bob"})
    b = Label("U", {"bob", "carol"})
    assert a.join(b) == Label("U", {"bob"})
    assert a.join(PUBLIC_T) == a  # public is the bottom of confidentiality
    assert PUBLIC_T.join(PUBLIC_U) == PUBLIC_U


def test_order():
    assert PUBLIC_T.leq(PUBLIC_U) and not PUBLIC_U.leq(PUBLIC_T)
    assert PUBLIC_T.leq(Label("T", {"alice"}))  # more readers is below fewer
    assert not Label("T", {"alice"}).leq(PUBLIC_T)
    assert Label("T", {"a", "b"}).leq(Label("T", {"a"}))


def test_join_is_least_upper_bound_on_random_labels():
    rng = random.Random(7)
    names = ["a", "b", "c"]

    def rand():
        readers = None if rng.random() < 0.3 else frozenset(n for n in names if rng.random() < 0.5)
        return Label(rng.choice("TU"), readers)

    for _ in range(500):
        x, y = rand(), rand()
        j = x.join(y)
        assert x.leq(j) and y.leq(j)
        assert j == y.join(x)


def test_malformed_label_fails_closed():
    assert Label.from_dict({"integrity": "X"}) == UNTRUSTED_PRIVATE
    assert Label.from_dict(None) == UNTRUSTED_PRIVATE
    assert Label.from_dict({"integrity": "T", "readers": None}) == TRUSTED


def test_join_all():
    assert join_all([]) == TRUSTED
    assert join_all([TRUSTED, UNTRUSTED]) == UNTRUSTED


def _catalog_store(context=TRUSTED, show_refs=True):
    store = VariableStore()
    rows = [{"sku": "123", "name": "Blue mug", "price": 12}]

    def tag_for(field, value):
        label = UNTRUSTED if field == "name" else TRUSTED
        return Tag(label, "T", "tool", "search_products")

    rendered, seen = ingest(store, "search_products", rows, tag_for, context, show_refs=show_refs)
    return store, rendered, seen


ROW = "#search_products-result-1-0#"


def test_identifiers_follow_the_fides_format():
    _, rendered, _ = _catalog_store()
    assert rendered == [{"_ref": ROW, "sku": "123", "name": "#search_products-result-1-0.name#", "price": 12}]
    store = VariableStore()
    rendered, _ = ingest(store, "read_file", "text", lambda k, v: Tag(UNTRUSTED), TRUSTED)
    assert rendered == "#read_file-result-1#"
    rendered, _ = ingest(store, "read_file", "more", lambda k, v: Tag(UNTRUSTED), TRUSTED)
    assert rendered == "#read_file-result-2#"  # counted per tool


def test_valid_reference_resolves_to_stored_value_and_provenance():
    store, _, _ = _catalog_store()
    ref = "#search_products-result-1-0.sku#"
    resolved = store.resolve(ref)
    assert resolved.value == "123"
    assert resolved.tag.value_label == TRUSTED
    assert resolved.tag.retrieved and resolved.tag.source_id == "search_products"
    assert resolved.reference == ref and not resolved.literal


def test_literal_matching_text_gains_no_retrieved_provenance():
    store, _, _ = _catalog_store()
    resolved = store.resolve("123")
    assert resolved.value == "123" and resolved.tag is None and resolved.literal


@pytest.mark.parametrize(
    "bad",
    ["#search_products-result-9-0.sku#", "#search_products-result-1-0.colour#", "#get_reviews-result-1#"],
)
def test_invalid_reference_is_rejected(bad):
    store, _, _ = _catalog_store()
    with pytest.raises(UnknownReference) as error:
        store.resolve(bad)
    assert str(error.value) == bad  # the identifier only, never a value


def test_not_identifier_syntax_is_a_literal():
    store, _, _ = _catalog_store()
    for text in ["#general", "$v1.sku", "#search_products-result-#"]:
        assert store.resolve(text).tag is None


def test_hidden_fields_render_as_their_own_identifier():
    store, rendered, seen = _catalog_store()
    assert store.resolve(rendered[0]["name"]).value == "Blue mug"
    assert UNTRUSTED not in seen  # the hidden name didn't enter the context


def test_nothing_is_hidden_once_the_context_is_untrusted():
    _, rendered, seen = _catalog_store(context=UNTRUSTED)
    assert rendered[0]["name"] == "Blue mug"
    assert UNTRUSTED in seen


def test_untrusted_pick_hides_a_trusted_value():
    store = VariableStore()
    tag = Tag(TRUSTED, "U", "tool", "send_money")
    rendered, seen = ingest(store, "send_money", "sent to X", lambda f, v: tag, TRUSTED)
    assert rendered == "#send_money-result-1#" and seen == []


def test_whole_row_reference_joins_field_tags():
    store, _, _ = _catalog_store()
    value, tag = store.lookup(ROW)
    assert value["sku"] == "123" and tag.value_label == UNTRUSTED


def test_list_of_references_and_mixed_list():
    store, _, _ = _catalog_store()
    both = store.resolve(["#search_products-result-1-0.sku#", "#search_products-result-1-0.price#"])
    assert both.value == ["123", 12] and both.tag.retrieved and not both.literal
    mixed = store.resolve(["#search_products-result-1-0.sku#", "typed"])
    assert mixed.value == ["123", "typed"] and mixed.literal and not mixed.tag.retrieved


def test_reference_inside_a_string_resolves_and_counts_as_llm_written():
    # round2.md §6.2 message-handling rule 2 (2026-11-23).
    store, _, _ = _catalog_store()
    resolved = store.resolve("Order #search_products-result-1-0.sku#, the #search_products-result-1-0.name#")
    assert resolved.value == "Order 123, the Blue mug"
    assert resolved.literal and resolved.tag.source_type == "llm" and not resolved.tag.retrieved
    assert resolved.tag.value_label == UNTRUSTED  # joins the hidden name's U
    with pytest.raises(UnknownReference):
        store.resolve("see #search_products-result-4-0.sku#")
