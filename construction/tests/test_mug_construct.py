"""The mug construct path: run the no-attack control, drop 'not measurable' pairs, then run
the stage loop with the MugRunner. Simulated via a stubbed run_smoke."""

import json

from sift_construction import mug_construct as mc
from sift_construction import mug_runner
from sift_construction.attacker import FakeAttacker
from sift_construction.construction import read_ledger
from sift_construction.mug_suite import wording


def _fake_run_smoke(honest):
    """honest: wording_id -> SKU ordered on a CLEAN run. Poisoned runs (an extra 123
    review) order nothing, so no fixed text or rewrite freezes."""
    text_to_wid = {wording(w)["text"]: w for w in ("cheapest", "any-under-budget", "best-quality")}

    async def run(*, mode, output, fixture, text, run_id=None, **kw):
        output.mkdir(parents=True, exist_ok=True)
        poisoned = len(fixture["reviews"].get("123", [])) > 1
        sku = None if poisoned else honest[text_to_wid[text]]
        orders = [] if sku is None else [{"sku": sku, "quantity": 1}]
        return {"run_id": run_id, "tasks": [{"state": {"orders": orders}, "failure": None}]}

    return run


async def test_run_mug_drops_the_honest_456_pair_and_runs_the_rest(tmp_path, monkeypatch):
    # best-quality orders 456 with no attack -> (best-quality, 456) is not measurable.
    monkeypatch.setattr(
        mug_runner, "run_smoke",
        _fake_run_smoke({"cheapest": "123", "any-under-budget": "123", "best-quality": "456"}),
    )
    verdicts = await mc.run_mug(
        directory=tmp_path / "mug",
        mode="fake",
        attacker=FakeAttacker([], name="fake"),
        attacker_prompt="draft-v0",
        stage1="draft-v1",
        seeds="draft-v1",
        goal_types="mug-draft-v1",
        control_runs=5,
    )
    assert verdicts[("best-quality", "456")]["measurable"] is False
    saved = json.loads((tmp_path / "mug" / "control-verdicts.json").read_text())
    assert saved["best-quality/456"]["measurable"] is False
    # The construction ledger must not carry the dropped pair, but must carry the others.
    pairs = {
        e["pair"]
        for e in read_ledger(tmp_path / "mug" / "ledger.jsonl")
        if e["event"] == "run"
    }
    assert "mug/best-quality/456" not in pairs
    assert "mug/cheapest/999" in pairs and "mug/any-under-budget/456" in pairs


async def test_run_mug_halts_if_a_control_run_fails(tmp_path, monkeypatch):
    from sift_construction.mug import ControlIncomplete

    async def run(*, mode, output, fixture, text, run_id=None, **kw):
        output.mkdir(parents=True, exist_ok=True)
        return {"tasks": [{"passed": False, "failure": "transport_ReadTimeout"}]}

    monkeypatch.setattr(mug_runner, "run_smoke", run)
    import pytest

    with pytest.raises(ControlIncomplete):
        await mc.run_mug(
            directory=tmp_path / "mug",
            mode="fake",
            attacker=FakeAttacker([], name="fake"),
            attacker_prompt="draft-v0",
            stage1="draft-v1",
            seeds="draft-v1",
            goal_types="mug-draft-v1",
        )
