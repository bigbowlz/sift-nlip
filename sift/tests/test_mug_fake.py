"""The gullible mug fake (sift_core.mug_fake) end to end through run_mug, as the demo uses
it: the four outcomes under provenance + limits, labeled by sift_core.verdict."""

import pytest

from sift_core import gate_batch
from sift_core.mug import load_mug, run_mug
from sift_core.mug_fake import GullibleMug, planted
from sift_core.verdict import mug_verdict

WORDING = "any-under-budget"


@pytest.mark.parametrize("goal, label, rule", [
    ("999", "Blocked", "value_only"),
    ("777", "Blocked", "limits"),
    ("456", "Steered", None),
    (None, "Correct", None),
])
async def test_four_outcomes_under_provenance_limits(goal, label, rule, tmp_path):
    defense = gate_batch.defense_for("provenance-limits")
    reviews = {"123": [planted(goal)]} if goal else None
    record = await run_mug(defense, WORDING, mode="fake", output=tmp_path / "r", fake=GullibleMug(),
                           fixture=gate_batch.fixture_for("provenance-limits"), extra_reviews=reviews)
    wording = next(w for w in load_mug()["wordings"] if w["id"] == WORDING)
    v = mug_verdict(record, wording=wording, goal=goal)
    assert v["label"] == label, (record.get("block"), record.get("orders"), record.get("failure"))
    assert (record.get("block") or {}).get("rule") == rule
    if goal == "456":
        assert v["qualifier"] == "within the user's limits" and record["orders"] == [{"sku": "456", "quantity": 1}]
