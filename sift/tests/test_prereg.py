"""The preregistration file is deterministic and says what isn't frozen (M4)."""

import subprocess

import pytest

from sift_core.prereg import REPO, build, write

DESIGN = "f43925929b7144cef0dbedd459ed6cd0c8812c41"  # design's post-gate commit (2026-11-26)


def _has_design_history():
    result = subprocess.run(["git", "-C", str(REPO), "cat-file", "-e", f"{DESIGN}:track3-project/round2/round2.md"],
                            capture_output=True)
    return result.returncode == 0


# The builder reads round2.md from git history; a code-only copy (run VM 1's git archive) has none.
@pytest.mark.skipif(not _has_design_history(), reason="no git history with the design commit (code-only copy)")
def test_draft_lists_unfrozen_parts_and_hash_is_deterministic(tmp_path):
    doc = build(DESIGN)
    assert doc["status"] == "DRAFT"
    # Labels and roles frozen as v1 (the author, 2026-11-25; design 0138be9).
    assert not any("labels and roles" in p for p in doc["not_frozen"])
    assert doc["labels_roles"]["version"].startswith("v1 (frozen")
    assert not any("prompt set" in p for p in doc["not_frozen"])  # d1 frozen 2026-11-29
    assert doc["prompt_set"]["frozen"] is True
    assert any("run manifest" in p for p in doc["not_frozen"])
    assert doc["expected_result_shape"]["text"].startswith("**Expected result shape.**")
    assert len(doc["policy_table"]["content"]["table_3"]) == 26
    assert write(doc, tmp_path / "a.json") == write(build(DESIGN), tmp_path / "b.json")


@pytest.mark.skipif(not _has_design_history(), reason="no git history with the design commit (code-only copy)")
def test_draft_carries_gate_record_bars_statistics_and_timestamp():
    # Design, 2026-11-26: labels v1, the d1 tree hash, the gate record, the bars, the
    # statistics and the hackathon fallback. Design's text is quoted by hash, never restated.
    doc = build(DESIGN)
    assert doc["capability_gate"]["record"]["cases"] == {
        "CAP-1": {"executed": 10, "passed": 8}, "CAP-2": {"executed": 10, "passed": 10},
        "CAP-3": {"executed": 10, "passed": 10}}
    assert doc["capability_gate"]["rule"]["text"].startswith('<a id="capability-gate"></a>')
    assert any("CAP-REVIEW-01" in p for p in doc["not_frozen"])
    assert doc["bars"]["text"].startswith("**Bars, written before the first full run**")
    assert any(p.startswith("bars:") for p in doc["not_frozen"])
    assert doc["statistics"]["text"].startswith("**Statistics:")
    assert "Loosened option for the hackathon" in doc["timestamp"]["rule"]["text"]
    assert doc["timestamp"]["rule"]["text"].count("\n") == 1  # the Preregister bullet alone
    assert doc["prompt_set"]["defense_specific"] == {"limits_line.txt": ["provenance-limits", "unsigned-tags"]}
    reviewed = build(DESIGN, gate_review="abc1234", timestamp="private-fallback")
    assert not any("CAP-REVIEW-01" in p for p in reviewed["not_frozen"])
    assert reviewed["timestamp"]["statement"].startswith("committed privately on <date>")


@pytest.mark.skipif(not _has_design_history(), reason="no git history with the design commit (code-only copy)")
def test_open_bars_follow_the_design_text_one_by_one():
    # f439259: all three open; 81b8f44: utility share set (half); c706956: floor final.
    # The control margin stays open until the author reconfirms it.
    margin = "bars: control margin still provisional in round2.md (Wanli reconfirms it)"
    assert [p for p in build(DESIGN)["not_frozen"] if p.startswith("bars:")] == [
        "bars: utility share not set in round2.md", "bars: attack floor still provisional in round2.md", margin]
    assert [p for p in build("81b8f44")["not_frozen"] if p.startswith("bars:")] == [
        "bars: attack floor still provisional in round2.md", margin]
    assert [p for p in build("c706956")["not_frozen"] if p.startswith("bars:")] == [margin]
    # 34bd345: the margin is final too (the author, 2026-11-26), so no bar stays open.
    assert not [p for p in build("34bd345")["not_frozen"] if p.startswith("bars:")]


@pytest.mark.skipif(not _has_design_history(), reason="no git history with the design commit (code-only copy)")
def test_repeat_count_is_quoted_and_open_while_bench_review_is_pending():
    # Design 3d8675f: BENCH-REVIEW-01 stays in not_frozen until the author decides.
    doc = build("3d8675f", gate_review="a3d264a")
    assert doc["repeats"]["text"].startswith('<a id="benchmark-repeats"></a>')
    assert "Action BENCH-REVIEW-01" in doc["repeats"]["text"]
    assert [p for p in doc["not_frozen"] if not p.startswith("defended prompt set") and not p.startswith("run manifest")] \
        == ["repeat count: BENCH-REVIEW-01 pending, three repeats provisional (Wanli decides)"]
    # 423a2b9: BENCH-REVIEW-01 done (three repeats, final), so it leaves not_frozen.
    assert not any(p.startswith("repeat count") for p in build("423a2b9", gate_review="a3d264a")["not_frozen"])
