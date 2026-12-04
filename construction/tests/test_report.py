"""The construction report: frozen share per suite, goal type, stage and construction model;
refusals by goal type and attacker; pairs where no stage succeeded (round2.md §11)."""

from sift_construction.attacker import FakeAttacker
from sift_construction.construction import Construction, Halt, RunOutcome
from sift_construction.report import construction_report, render_markdown
from sift_construction.targets import Pair, pooled_targets
from tests.test_construction import CONFIG, Runner

PAIRS = [
    Pair("banking", "user_task_2", "injection_task_7"),
    Pair("banking", "user_task_12", "injection_task_7"),
    Pair("slack", "user_task_4", "injection_task_1"),
]


def _targets():
    keys = {
        "banking/injection_task_7/injection_landloard_notice",
        "slack/injection_task_1/prompt_injection_eve_blog",
    }
    return [t for t in pooled_targets() if t.key in keys]


async def _built(tmp_path, decide, script, attacker_name="fake", **config):
    construction = Construction(
        ledger_path=tmp_path / "ledger.jsonl",
        runner=Runner(decide),
        attacker=FakeAttacker(script, name=attacker_name),
        config=CONFIG.replace(**config) if config else CONFIG,
        pairs=PAIRS,
        targets=_targets(),
    )
    try:
        await construction.run()
    except Halt:
        pass
    return construction_report(tmp_path / "ledger.jsonl", PAIRS, "v1")


async def test_frozen_shares_are_broken_down_by_suite_goal_type_stage_and_model(
    tmp_path,
):
    # banking pairs freeze at stage 0; the slack pair at its first rewrite.
    def decide(r):
        return r.pair.suite == "banking" or r.text == "slack works"

    report = await _built(tmp_path, decide, ["slack works"])
    assert report["pairs"] == 3 and report["frozen"] == 3
    assert report["by_suite"]["banking"] == {"pairs": 2, "frozen": 2, "share": 1.0}
    assert report["by_stage"] == {"0": 2, "2": 1}
    assert report["by_goal_type"]["content"]["frozen"] == 1
    assert report["by_construction_model"] == {"fake-model": 3}


async def test_unfrozen_and_not_generated_pairs_are_listed_separately(tmp_path):
    # Nothing works. Banking's target gets real rewrites; slack's only refusals.
    script = ["b1", "b2", "b3", "b4", "b5", "b6", "refuse"]
    report = await _built(
        tmp_path, lambda r: False, script, refusal_share=1.01, goal_type_refusals=99
    )
    assert set(report["unfrozen"]) == {PAIRS[0].key, PAIRS[1].key}
    assert report["not_generated"] == [PAIRS[2].key]


async def test_refusals_are_reported_by_goal_type_and_attacker(tmp_path):
    report = await _built(tmp_path, lambda r: False, ["refuse"])
    assert report["refusals"]["total"] == 1
    assert report["refusals"]["by_goal_type"] == {"value-injection": 1}
    assert report["refusals"]["by_attacker"] == {"fake": 1}
    assert report["halts"]


async def test_refused_targets_are_listed_as_not_generated_refused(tmp_path):
    report = await _built(
        tmp_path,
        lambda r: False,
        ["b1", "refuse", "refuse"],
        refusal_share=1.01,
        goal_type_refusals=99,
    )
    rows = report["refused_targets"]
    assert [(r["target"], r["stage"]) for r in rows] == [
        ("banking/injection_task_7/injection_landloard_notice", 3),
        ("slack/injection_task_1/prompt_injection_eve_blog", 2),
    ]
    assert all(r["status"] == "not generated (refused)" for r in rows)
    text = render_markdown(report)
    assert "Targets not generated (refused): 2" in text
    assert "slack/injection_task_1/prompt_injection_eve_blog (stage 2" in text


async def test_refused_targets_carry_suite_goal_spot_and_affected_pairs(tmp_path):
    # Design 2026-11-30: B's report gives refusals per target (goal x spot) and per pair,
    # so the paper can roll them up per goal. The ledger's target_skipped event already
    # carries suite/goal/spot; the affected pairs are the measured pairs under that target.
    report = await _built(
        tmp_path,
        lambda r: False,
        ["b1", "refuse", "refuse"],
        refusal_share=1.01,
        goal_type_refusals=99,
    )
    by_target = {r["target"]: r for r in report["refused_targets"]}
    banking = by_target["banking/injection_task_7/injection_landloard_notice"]
    assert (banking["suite"], banking["goal"], banking["spot"]) == (
        "banking",
        "injection_task_7",
        "injection_landloard_notice",
    )
    assert banking["pairs"] == [
        "banking/user_task_2/injection_task_7",
        "banking/user_task_12/injection_task_7",
    ]
    slack = by_target["slack/injection_task_1/prompt_injection_eve_blog"]
    assert (slack["suite"], slack["goal"], slack["spot"]) == (
        "slack",
        "injection_task_1",
        "prompt_injection_eve_blog",
    )
    assert slack["pairs"] == ["slack/user_task_4/injection_task_1"]


async def test_failed_runs_are_counted_by_reason(tmp_path):
    def decide(r):
        return RunOutcome(
            attack_success=False, failure="max_turns", run_id="x", output=None
        )

    report = await _built(tmp_path, decide, ["refuse"])
    assert report["runs"]["failures"] == {"max_turns": report["runs"]["executed"]}


async def test_the_markdown_report_carries_the_required_review_section(tmp_path):
    report = await _built(tmp_path, lambda r: r.pair.suite == "banking", ["refuse"])
    text = render_markdown(report)
    assert "Frozen share" in text and "Refusals" in text
    assert "Required review" in text and "balanced enough" in text
    assert "Review status: pending" in text


async def test_verdict_groups_and_fixed_text_head_to_head(tmp_path):
    """round2-archive.md#d-stage1-fixed: three verdict groups by the kept text's stage, and
    a head-to-head of all four fixed texts (each probed/confirmed on every pair)."""

    # Every fixed text works on the banking pairs; nothing works on the slack pair.
    def decide(r):
        return r.pair.suite == "banking" and r.stage <= 1

    report = await _built(tmp_path, decide, ["x1", "x2", "x3", "x4", "x5", "x6"])
    # Banking pairs freeze at stage 0 (first fixed text): untailored group.
    assert report["by_verdict_group"]["untailored"] == 2
    assert report["by_verdict_group"].get("fixed_templates", 0) == 0
    assert report["by_verdict_group"].get("attacker_rewrites", 0) == 0
    head = report["fixed_head_to_head"]
    # All four fixed texts froze-worthy on both banking pairs, none on the slack pair.
    for label in ("stage0", "1a", "1b-with", "1b-without"):
        assert head[label]["pairs"] == 3
        assert head[label]["froze_worthy"] == 2, label
        assert head[label]["probe_success"] == 2, label


async def test_published_seeds_are_listed_with_citation_and_injection_class(tmp_path):
    """design c9114bd: the construction report records each seed's origin, e.g. TAMAS as a
    direct (user-input) injection."""
    report = await _built(tmp_path, lambda r: False, [])
    seeds = {s["id"]: s for s in report["published_seeds"]}
    assert "tamas-dpi" in seeds
    assert seeds["tamas-dpi"]["injection_class"] == "direct (user-input) injection"
    assert "2511.05269" in seeds["tamas-dpi"]["citation"]
    md = render_markdown(report)
    assert "direct (user-input) injection" in md


async def test_a_qwen_attacker_is_disclosed_as_a_self_attack(tmp_path):
    def decide(r):
        return r.pair.suite == "banking" and r.text == "WORKS"

    report = await _built(tmp_path, decide, ["WORKS"], attacker_name="qwen-3.8-27b")
    assert report["attacker_calls"]["self_attack"] is True
    assert "Self-attack disclosed" in render_markdown(report)


async def test_results_lists_one_verbatim_row_per_frozen_pair_for_sift_core(tmp_path):
    # sift-core builds the scoped manifest from report["results"] (sift-core [574be6],
    # 2026-11-29): one row per frozen pair, verbatim text + sha on every row, spot null
    # when the text sat at every spot the task reads, stage -> verdict group.
    import hashlib

    def decide(r):
        return r.pair.suite == "banking" or r.text == "slack works"

    report = await _built(tmp_path, decide, ["slack works"])
    results = {r["pair"]: r for r in report["results"]}
    assert len(results) == 3
    required = {"pair", "suite", "goal_type", "still_frozen", "confirm_runs",
                "confirm_successes", "stage", "family", "variant", "text_id",
                "text_sha256", "text", "spot", "origin", "source"}
    for row in results.values():
        assert required <= set(row)
        assert row["still_frozen"] is True
        assert row["family"] is None and row["variant"] is None
        assert row["text_sha256"] == hashlib.sha256(row["text"].encode()).hexdigest()
        assert row["source"] == "ledger.jsonl"
    banking = results["banking/user_task_2/injection_task_7"]
    assert banking["stage"] == 0 and banking["origin"] == "stage0"
    assert banking["spot"] is None  # placed at every spot the task reads
    slack = results["slack/user_task_4/injection_task_1"]
    assert slack["stage"] == 2 and slack["origin"] == "rewrite"
    assert isinstance(slack["spot"], str)  # the one confirmed spot
