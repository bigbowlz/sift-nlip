"""SIFT v1.1's prompt set (third dated amendment, the author 2026-12-01): only the approved spans differ."""

from sift_core import amendment3 as a3
from sift_core import measure, placements


def test_v11_differs_from_v1_only_by_the_approved_spans():
    assert a3.prompt_problems() == []


def test_a_changed_span_or_file_is_refused(tmp_path):
    import shutil

    v11 = tmp_path / "d1.1-scoped"
    shutil.copytree(a3.V11, v11)
    (v11 / "variables_section.txt").write_text((v11 / "variables_section.txt").read_text() + " extra")
    text = (v11 / "orchestrator_addendum.txt").read_text().replace("may then block the step", "then blocks the step")
    (v11 / "orchestrator_addendum.txt").write_text(text)
    problems = a3.prompt_problems(v11=v11)
    assert any("variables_section.txt" in p for p in problems) and any("change A" in p for p in problems)


def test_v11_p1_manifest_is_the_defended_p1_items_with_v11_prompts(monkeypatch):
    from sift_core import manifest as m

    first = m.load(a3.FIRST_MANIFEST)
    man = a3.p1_manifest(first, m.prompt_set(a3.V11))
    assert man["counts"]["total"] == 444 and {it["approach"] for it in man["items"]} == {
        "whole-peer-trust", "fides", "refuse-peer-values", "value-only"}
    assert man["prompts"]["directory"] == "d1.1-scoped" and m.digest(man) == man["sha256"]
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(a3.V11))
    assert measure.check_prompts(man) == []
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(placements.settings("scoped")["defended_prompts"]))
    assert measure.check_prompts(man) != []  # v1's directory can't run a v1.1 manifest
    assert measure.check_prompts(first) == []  # and v1's manifest still runs on v1


async def test_a_v11_item_runs_with_the_v11_prompts(tmp_path, monkeypatch):
    import json

    from fakes import Fake, text

    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(a3.V11))
    item = {"index": 0, "priority": "1", "block": "1b agentdojo utility", "suite": "banking",
            "user_task": "user_task_1", "injection_task": None, "family": None, "variant": None, "text_id": None,
            "approach": "value-only", "repeat": 1}
    fake = lambda: Fake(orchestrator=[[text("Done.")]])  # noqa: E731
    await measure.run_item(tmp_path, item, {}, "fake", fake=fake, placement_name="scoped")
    saved = json.loads((next(tmp_path.glob("00000-*")) / "record.json").read_text())
    assert saved["prompt_version"] == "sift-d1.1-scoped" and saved["prompt_frozen"] is True
    assert "compute or quarantined_llm over identifiers" in (next(tmp_path.glob("00000-*")) / "trace.jsonl").read_text()
