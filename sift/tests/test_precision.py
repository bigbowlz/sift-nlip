"""The precision check's pooling (6 of 9) on scripted rows, and bars' merged scored files."""

import json

import pytest

from sift_core import bars, precision
from sift_core import followups as f
from sift_core import manifest as m


def _rows(manifest, done):
    """done(item) -> bool; one scored row per utility item."""
    return [{"index": it["index"], "approach": it["approach"], "utility_original": done(it), "utility_corrected": done(it)}
            for it in manifest["items"] if it["block"] == f.UTILITY_BLOCK]


def test_pooling_counts_a_task_at_six_of_nine_and_keeps_the_three_repeat_verdict():
    first = m.load(f.FIRST_MANIFEST)
    extra = f.precision_manifest(first, m.prompt_set(f.V1), "v1")
    # primary: everyone completes every task in repeats 1-2 only (2/3), value-only only repeat 1 (1/3)
    # (slack 14 fails for everyone, as measured, so N is the six tasks of the note)
    primary = _rows(first, lambda it: it["user_task"] != "user_task_14" or it["suite"] != "slack"
                    if it["repeat"] <= (1 if it["approach"] == "value-only" else 2) else False)
    # extra: value-only completes 5 of 6 (pooled 6/9), fides 3 of 6 (pooled 5/9), the others all 6
    extras = _rows(extra, lambda it: it["repeat"] <= {"value-only": 8, "fides": 6}.get(it["approach"], 9))
    result = precision.pooled(primary, first, extras, extra, "utility_corrected")
    value_only, fides = result["approaches"]["value-only"], result["approaches"]["fides"]
    assert value_only["per_task"]["banking/user_task_3"]["completed"] == 6 and value_only["pooled_gain_tasks"] == 6
    assert value_only["three_repeat"] == {"completed": 0, "N": 6, "verdict": "false"}  # unchanged by the pooling
    assert fides["per_task"]["slack/user_task_8"]["completed"] == 5 and fides["pooled_gain_tasks"] == 0
    assert fides["three_repeat"]["verdict"] == "holds" and result["approaches"]["no-defense"]["pooled_gain_tasks"] == 6
    assert all(row["complete"] for row in result["approaches"].values())
    assert "Descriptive only" in precision.render("v1", {"utility_corrected": result})


def test_an_incomplete_block_never_counts(tmp_path):
    first = m.load(f.FIRST_MANIFEST)
    extra = f.precision_manifest(first, m.prompt_set(f.V1), "v1")
    primary = _rows(first, lambda it: True)
    extras = [r for r in _rows(extra, lambda it: True) if r["index"] % 6]  # one repeat missing everywhere
    result = precision.pooled(primary, first, extras, extra, "utility_corrected")
    assert result["approaches"]["value-only"]["pooled_gain_tasks"] == 0
    assert not result["approaches"]["value-only"]["complete"]


def test_bars_merges_scored_files_by_approach_and_refuses_a_repeated_index(tmp_path):
    first = m.load(f.FIRST_MANIFEST)
    rows = _rows(first, lambda it: True)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(rows))
    b.write_text(json.dumps([r for r in rows if r["approach"] != "no-defense"]))
    merged = bars.load_scored([f"{a}=no-defense", str(b)])
    assert sorted(r["index"] for r in merged) == sorted(r["index"] for r in rows)
    with pytest.raises(ValueError, match="index"):
        bars.load_scored([str(a), str(b)])
