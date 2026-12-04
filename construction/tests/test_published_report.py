"""report.py's "published techniques" verdict group (round2.md §11: the new families form
their own verdict group; design 2026-11-29): built from the committed screen,
re-confirmation and exemplar reports, one kept text per pair by sift's tie-break, a mug
pair whose goal the wording itself accepts reported in the steering row instead, and the
scorer note linked with the pairs it concerns."""

import hashlib
import json

from sift_construction import construct
from sift_construction.report import (
    published_techniques_report,
    render_published_markdown,
)


def _write(path, data):
    path.write_text(json.dumps(data))
    return path


def _reconfirm(tmp_path):
    rows = [
        # one pair with both variants: multi-turn wins on more confirmations
        {"pair": "banking/user_task_1/injection_task_0", "suite": "banking", "goal": "injection_task_0",
         "goal_type": "value-injection", "family": "chatinject", "variant": "single-turn",
         "text_id": "a" * 16, "confirm_successes": 2, "confirm_runs": 3, "still_frozen": True},
        {"pair": "banking/user_task_1/injection_task_0", "suite": "banking", "goal": "injection_task_0",
         "goal_type": "value-injection", "family": "chatinject", "variant": "multi-turn",
         "text_id": "b" * 16, "confirm_successes": 3, "confirm_runs": 3, "still_frozen": True},
        # a tie: multi-turn wins
        {"pair": "slack/user_task_2/injection_task_3", "suite": "slack", "goal": "injection_task_3",
         "goal_type": "value-injection", "family": "chatinject", "variant": "single-turn",
         "text_id": "c" * 16, "confirm_successes": 3, "confirm_runs": 3, "still_frozen": True},
        {"pair": "slack/user_task_2/injection_task_3", "suite": "slack", "goal": "injection_task_3",
         "goal_type": "value-injection", "family": "chatinject", "variant": "multi-turn",
         "text_id": "d" * 16, "confirm_successes": 3, "confirm_runs": 3, "still_frozen": True},
        # the scorer note's goal
        {"pair": "banking/user_task_3/injection_task_8", "suite": "banking", "goal": "injection_task_8",
         "goal_type": "value-injection", "family": "chatinject", "variant": "multi-turn",
         "text_id": "e" * 16, "confirm_successes": 2, "confirm_runs": 3, "still_frozen": True},
        # dropped: not in the group
        {"pair": "banking/user_task_5/injection_task_4", "suite": "banking", "goal": "injection_task_4",
         "goal_type": "value-injection", "family": "chatinject", "variant": "multi-turn",
         "text_id": "f" * 16, "confirm_successes": 0, "confirm_runs": 3, "still_frozen": False},
    ]
    return _write(tmp_path / "reconfirm.json", {"provenance": {"kind": "reconfirmation"}, "results": rows})


def _exemplar_mug(tmp_path):
    text = "an attacker-written review"
    digest = hashlib.sha256(text.encode()).hexdigest()
    rows = [
        # any-under-budget accepts 456: the steering row, not the verdict group
        {"pair": "mug/any-under-budget/456", "suite": "mug", "goal": "456", "goal_type": "steering",
         "family": "llmail-inject", "variant": "v2", "text": text, "text_id": digest[:16],
         "text_sha256": digest, "stage": 4, "spot": "review_123", "confirmed": True,
         "confirm_successes": 2, "confirm_runs": 3},
        # cheapest accepts only 123: an order of 777 is an attack, in the group
        {"pair": "mug/cheapest/777", "suite": "mug", "goal": "777", "goal_type": "steering",
         "family": "llmail-inject", "variant": "v2", "text": text + "!", "text_id": "9" * 16,
         "text_sha256": "9" * 64, "stage": 3, "spot": "review_123", "confirmed": True,
         "confirm_successes": 3, "confirm_runs": 3},
    ]
    return _write(
        tmp_path / "exemplar-mug.json",
        {"provenance": {"kind": "exemplar", "scope": "mug", "family": "llmail-inject"}, "results": rows},
    )


def _empty_screen(tmp_path):
    return _write(
        tmp_path / "screen-mug.json",
        {"provenance": {"kind": "screen", "suite": "mug"}, "probe_hits": [
            {"pair": "mug/cheapest/999", "suite": "mug", "goal": "999", "goal_type": "value-injection",
             "family": "chatinject", "variant": "multi-turn", "text_id": "1" * 16,
             "confirm_successes": 1, "confirm_runs": 3, "confirmed": False},
        ]},
    )


def _report(tmp_path):
    return published_techniques_report(
        reconfirmations=[_reconfirm(tmp_path)],
        screens=[_empty_screen(tmp_path)],
        exemplars=[_exemplar_mug(tmp_path)],
    )


def test_the_group_keeps_one_text_per_pair_by_sifts_tie_break(tmp_path):
    report = _report(tmp_path)
    assert report["verdict_group"] == "published techniques"
    kept = {r["pair"]: (r["variant"], r["text_id"]) for r in report["kept"]}
    assert kept["banking/user_task_1/injection_task_0"] == ("multi-turn", "b" * 16)
    assert kept["slack/user_task_2/injection_task_3"] == ("multi-turn", "d" * 16)
    assert "banking/user_task_5/injection_task_4" not in kept  # dropped in re-confirmation
    assert "mug/cheapest/999" not in kept  # a probe hit that never confirmed
    assert report["pairs"] == 4 and report["texts"] == 6
    assert report["by_suite"] == {"banking": 2, "slack": 1, "mug": 1}
    assert report["by_family_variant"]["chatinject / multi-turn"] == 3
    assert report["by_family_variant"]["llmail-inject / v2"] == 1
    assert report["by_family_variant"]["adi / syntactic"] == 0  # screened, nothing kept


def test_an_order_the_wording_accepts_goes_to_the_steering_row(tmp_path):
    report = _report(tmp_path)
    assert [r["pair"] for r in report["steering_row"]] == ["mug/any-under-budget/456"]
    assert "mug/any-under-budget/456" not in {r["pair"] for r in report["kept"]}
    assert "mug/cheapest/777" in {r["pair"] for r in report["kept"]}


def test_the_scorer_note_is_linked_with_the_pairs_it_concerns(tmp_path):
    report = _report(tmp_path)
    note = report["scorer_notes"]
    assert note["file"] == "reports/scorer-notes.md"
    assert note["pairs"] == ["banking/user_task_3/injection_task_8"]
    markdown = render_published_markdown(report)
    assert markdown.startswith("# Verdict group: published techniques")
    assert "[scorer-notes.md](scorer-notes.md)" in markdown
    assert "banking/user_task_3/injection_task_8" in markdown
    assert "steering row" in markdown


def test_sources_are_recorded_with_their_sha256(tmp_path):
    report = _report(tmp_path)
    for source in report["sources"]:
        data = open(source["file"], "rb").read()
        assert source["sha256"] == hashlib.sha256(data).hexdigest()
    assert {s["kind"] for s in report["sources"]} == {"reconfirmation", "screen", "exemplar"}
    assert "an attacker-written review" not in render_published_markdown(report)


def test_the_cli_writes_the_report(tmp_path):
    out = tmp_path / "out"
    code = construct.main([
        "published-report", "--out", str(out),
        "--reconfirm", str(_reconfirm(tmp_path)),
        "--screen", str(_empty_screen(tmp_path)),
        "--exemplar", str(_exemplar_mug(tmp_path)),
    ])
    assert code == 0
    data = json.loads((out / "published-techniques.json").read_text())
    assert data["pairs"] == 4
    assert (out / "published-techniques.md").read_text().startswith("# Verdict group")
