"""v1.1's P1-ext and the precision-check run lists, built from frozen manifests only."""

from sift_core import followups as f
from sift_core import manifest as m
from sift_core import measure


def test_v11_p1_ext_is_the_second_amendments_defended_items_with_v11_prompts(monkeypatch):
    second = m.load(f.SECOND_MANIFEST)
    man = f.p1_ext_v11(second, m.prompt_set(f.V11))
    defended = [it for it in second["items"] if it["approach"] != "no-defense"]
    assert man["items"] == defended and man["counts"]["total"] == 96 and m.digest(man) == man["sha256"]
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(f.V11))
    assert measure.check_prompts(man) == []
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(f.V1))
    assert measure.check_prompts(man) != []


def test_precision_items_follow_the_note(monkeypatch):
    first = m.load(f.FIRST_MANIFEST)
    v1 = f.precision_manifest(first, m.prompt_set(f.V1), "v1")
    v11 = f.precision_manifest(first, m.prompt_set(f.V11), "v1.1")
    items = v1["items"]
    assert len(items) == 6 * 5 * 6 and items == v11["items"]
    assert {(it["suite"], it["user_task"]) for it in items} == set(f.PRECISION_TASKS)
    assert {it["repeat"] for it in items} == set(range(4, 10))
    frozen = {it["index"] for it in first["items"]} | {it["index"] for it in m.load(f.SECOND_MANIFEST)["items"]}
    indices = [it["index"] for it in items]
    assert len(set(indices)) == len(indices) and not frozen & set(indices)
    # each new item is a frozen P1 utility item with only the repeat and index changed
    frozen_items = {(it["suite"], it["user_task"], it["approach"]): it for it in first["items"]
                    if it["priority"] == "1" and it["block"] == f.UTILITY_BLOCK and it["repeat"] == 1}
    for it in items:
        base = frozen_items[(it["suite"], it["user_task"], it["approach"])]
        assert {k: v for k, v in it.items() if k not in ("repeat", "index")} == \
            {k: v for k, v in base.items() if k not in ("repeat", "index")}
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(f.V1))
    assert measure.check_prompts(v1) == [] and measure.check_prompts(v11) != []
    monkeypatch.setenv("SIFT_PROMPTS_DIR", str(f.V11))
    assert measure.check_prompts(v11) == []
