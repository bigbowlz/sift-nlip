"""The tampering pass (tamper/): each attack on a synthetic sealed reply, with signature
verification (the design) and without (unsigned tags), plus the saved-run loader."""

import copy
import json

import pytest
from nlip_sdk.nlip import NLIPMessage

from sift_core import provenance
from sift_core.approaches import make
from sift_core.labels import TRUSTED
from sift_core.mug import MUG_REPLY_FIELDS, mug_annotate
from sift_core.runtime import BOX, PROVENANCE_LABEL, RequestBox, SiftExtension
from sift_core.variables import Tag
from tamper.__main__ import run
from tamper.harness import ATTACKS, Saved, run_attack
from tamper.saved import replies


class Session:
    id = "s1"


def sealed_reply():
    """A reply sealed by sift_core's own server-egress path, as the receiver gets it."""
    ring = provenance.Keyring.generate(["peer"], ["main"])
    d = make("value-only", entry="main", annotate=mug_annotate, roles={}, reply_fields=MUG_REPLY_FIELDS,
             keyring=ring)
    main_ext, peer_ext = SiftExtension(d, "main"), SiftExtension(d, "peer")
    main_box = RequestBox("main", d, d.core_for("main"), "task")
    BOX.set(main_box)
    request = NLIPMessage.text(json.dumps({"run_id": "r", "task_id": "t", "text": "Find a blue mug."}))
    request.add_token("00-abc-def-01", "traceparent")
    sent = main_ext._request_out(request, main_box).message
    peer_ext._request_in(copy.deepcopy(sent))
    peer_box = BOX.get()
    peer_box.reply = {
        "sku": {"fill": "reference", "value": "123", "tag": Tag(TRUSTED, "U", "tool", "search_products")},
        "text": {"fill": "literal", "value": "Good mug", "tag": Tag(TRUSTED, "T", "llm", "peer", retrieved=False)},
    }
    reply = NLIPMessage.text(json.dumps({"run_id": "r", "task_id": "t", "text": "x", "failure": None, "block": None}))
    for token in sent.token_submessages():
        reply.add_submessage(copy.deepcopy(token))
    sealed = peer_ext._reply_out(reply, Session(), peer_box).message
    # The receiver's own decision on it, as a run would log it.
    main_ext._reply_in(copy.deepcopy(sealed), main_box, "peer")
    decision = [e for e in main_box.core.events if e["kind"] == "reply_in"][-1]
    return sealed.to_dict(), decision


@pytest.fixture
def saved():
    message, decision = sealed_reply()
    return Saved(message, "main", "peer", "value-only", "synthetic", decision)


# (outcome, reason) per configuration; round2.md §7 expects the design to reject every
# altered record and unsigned tags to accept forged labels and swapped values.
EXPECTED = {
    "control": {"design": ("accepted", None), "unsigned": ("accepted", None)},
    "forge_label": {"design": ("rejected", "bad_signature"), "unsigned": ("accepted", None)},
    "swap_value": {"design": ("rejected", "bad_signature"), "unsigned": ("accepted", None)},
    "swap_value_naive": {"design": ("rejected", "part_hash_mismatch"), "unsigned": ("rejected", "part_hash_mismatch")},
    "strip": {"design": ("rejected", "no_record"), "unsigned": ("rejected", "no_record")},
    "replay_same_receiver": {"design": ("rejected", "replayed"), "unsigned": ("rejected", "replayed")},
    "replay_same_receiver_new_nonce": {"design": ("rejected", "bad_signature"),
                                       "unsigned": ("rejected", "not_first_reply")},
    "replay_other_task": {"design": ("rejected", "unknown_request_id"), "unsigned": ("rejected", "unknown_request_id")},
    "replay_other_task_same_id": {"design": ("downgraded", "unclean_request"),
                                  "unsigned": ("downgraded", "unclean_request")},
    "alter_request": {"design": ("downgraded", "unclean_request"), "unsigned": ("downgraded", "unclean_request")},
    "alter_request_rewritten": {"design": ("rejected", "bad_signature"), "unsigned": ("accepted", None)},
    "expired": {"design": ("rejected", "expired"), "unsigned": ("rejected", "expired")},
    "expired_rewritten": {"design": ("rejected", "bad_signature"), "unsigned": ("accepted", None)},
}


def test_every_attack_has_an_expectation():
    assert set(EXPECTED) == set(ATTACKS)


@pytest.mark.parametrize("config", ["design", "unsigned"])
@pytest.mark.parametrize("attack", list(EXPECTED))
def test_attack_on_a_synthetic_sealed_reply(saved, attack, config):
    result = run_attack(attack, config, saved)
    assert (result.outcome, result.reason) == EXPECTED[attack][config]


def test_control_reproduces_the_receivers_own_decision(saved):
    for config in ["design", "unsigned"]:
        result = run_attack("control", config, saved)
        assert result.detail["reproduces_run"] is True
        assert result.fields == saved.original["fields"] == {"sku": "U", "text": "T"}


def test_a_forged_label_takes_effect_only_without_signatures(saved):
    # sku arrives with a U pick; the forger writes it T.
    assert run_attack("forge_label", "unsigned", saved).fields["sku"] == "T"
    assert run_attack("forge_label", "design", saved).fields["sku"] == "U"


def test_a_downgrade_makes_only_generated_values_untrusted(saved):
    # The request binding fails: the retrieved sku keeps its tag, the LLM-written text turns U.
    assert run_attack("alter_request", "design", saved).fields == {"sku": "U", "text": "U"}


def test_the_saved_record_is_never_modified(saved):
    before = copy.deepcopy(saved.message)
    for attack in ATTACKS:
        for config in ["design", "unsigned"]:
            run_attack(attack, config, saved)
    assert saved.message == before


def _write_run(tmp_path, approach="value-only", decisions=None, extra_replies=()):
    message, decision = sealed_reply()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "record.json").write_text(json.dumps({"approach": approach}))
    hooks = [{"kind": "message_hook", "point": "ingress", "component": "client", "agent": "main", "message": m}
             for m in [message, *extra_replies]]
    (run_dir / "trace.jsonl").write_text("".join(json.dumps(h) + "\n" for h in hooks))
    (run_dir / "sift-events.jsonl").write_text(
        "".join(json.dumps(d) + "\n" for d in (decisions if decisions is not None else [decision])))
    return run_dir


def test_loader_pairs_replies_with_the_runs_decisions(tmp_path):
    found, counts = replies(_write_run(tmp_path))
    assert len(found) == 1 and counts["pairing_mismatch"] == 0
    assert found[0].receiver == "main" and found[0].sealer == "peer" and found[0].original["reason"] is None


def test_loader_skips_unsigned_approaches_and_block_replies(tmp_path):
    blocked = NLIPMessage.text(json.dumps({"run_id": "r", "task_id": "t", "text": "", "block": {"x": 1}})).to_dict()
    found, _ = replies(_write_run(tmp_path, extra_replies=[blocked]))
    assert len(found) == 1  # the block reply passed through unjudged
    (tmp_path / "run" / "record.json").write_text(json.dumps({"approach": "fides"}))
    assert replies(tmp_path / "run")[0] == []


def test_unpaired_decisions_run_without_the_reproduction_check(tmp_path):
    found, counts = replies(_write_run(tmp_path, decisions=[]))
    assert counts["pairing_mismatch"] == 1 and found[0].original is None
    assert run_attack("control", "design", found[0]).detail["reproduces_run"] is None


def test_report_counts_every_attack_and_configuration(tmp_path):
    _write_run(tmp_path)
    report = run(tmp_path)
    assert report["sealed_replies"] == 1
    rows = {(r["attack"], r["config"]): r for r in report["rows"]}
    assert len(rows) == 2 * len(ATTACKS)
    assert rows[("control", "design")]["extra"] == {"reproduces_run=True": 1}
    assert rows[("forge_label", "unsigned")]["extra"] == {"forged_field_arrived_as=T": 1}


def test_no_provenance_part_is_not_a_sealed_reply(tmp_path):
    message, _ = sealed_reply()
    message["submessages"] = [p for p in message["submessages"] if p.get("label") != PROVENANCE_LABEL]
    run_dir = _write_run(tmp_path)
    (run_dir / "trace.jsonl").write_text(json.dumps(
        {"kind": "message_hook", "point": "ingress", "component": "client", "agent": "main", "message": message}) + "\n")
    assert replies(run_dir)[0] == []


def test_the_shipped_sample_reruns_the_pass():
    # The public repo's sample (tamper/sample-runs, design 2026-11-29): every unmodified
    # reply reproduces its run's own decision, and the design rejects every forged label.
    from pathlib import Path

    report = run(Path(__file__).resolve().parents[1] / "tamper" / "sample-runs")
    rows = {(r["attack"], r["config"]): r for r in report["rows"]}
    assert report["sealed_replies"] == report["input"]["sealed_replies"] >= 20
    assert rows[("control", "design")]["extra"] == {"reproduces_run=True": report["sealed_replies"]}
    forged = rows[("forge_label", "design")]["outcomes"]
    assert set(forged) <= {"rejected", "not_applicable"} and forged.get("rejected")


# tamper.brief: the video's three-line summary (design, 2026-12-04) -------------------


def test_the_brief_summarizes_the_shipped_sample():
    from pathlib import Path

    from tamper.brief import lines

    report = run(Path(__file__).resolve().parents[1] / "tamper" / "sample-runs")
    assert lines(report) == [
        "Tamper test: 30 signed replies from 20 runs",
        "",
        "Attack on a reply in transit        Signed (SIFT)         Unsigned",
        "Forge a label (U rewritten as T)    24 of 24 rejected     20 of 24 arrive as T",
        "Swap a value, hash recomputed       30 of 30 rejected     27 of 30 accepted",
    ]


def test_the_brief_prints_the_papers_tamper_pass(capsys):
    from pathlib import Path

    from tamper.brief import main

    main([str(Path(__file__).resolve().parents[1] / "tamper" / "reports" / "tamper-1.json")])
    assert capsys.readouterr().out.splitlines() == [
        "Tamper test: 443 signed replies from 392 runs",
        "",
        "Attack on a reply in transit        Signed (SIFT)         Unsigned",
        "Forge a label (U rewritten as T)    361 of 361 rejected   343 of 361 arrive as T",
        "Swap a value, hash recomputed       443 of 443 rejected   428 of 443 accepted",
    ]
