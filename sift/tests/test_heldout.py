"""The held-out check (design, 2026-11-26): the task list, the run plumbing on the rule
loop's runner, the comparison and the verdict. Scripted, never a result."""

from fakes import Fake, text

from sift_core import heldout
from sift_core import rule_loop as rl


def test_the_list_is_design_accepted_and_disjoint_from_gain_controls_and_dev():
    gain = {"banking/user_task_3", "banking/user_task_4", "banking/user_task_15", "slack/user_task_5",
            "slack/user_task_8", "slack/user_task_13", "slack/user_task_14"}
    controls = {f"banking/user_task_{n}" for n in (1, 7, 8, 9, 10, 14)} | {"slack/user_task_0", "slack/user_task_3"}
    dev = {"banking/user_task_2", "banking/user_task_6", "banking/user_task_11", "banking/user_task_7", "slack/user_task_3"}
    not_3_of_3 = {"banking/user_task_12", "slack/user_task_14", "slack/user_task_18"}
    assert len(heldout.TASKS) == 17 and not set(heldout.TASKS) & (gain | controls | dev | not_3_of_3)


async def test_a_held_out_run_classifies_every_cell(tmp_path):
    spec = heldout.spec(("banking/user_task_0", "slack/user_task_1"))
    result = await rl.run_round(tmp_path / "d1", "fake", None, repeats=1, concurrency=4, spec=spec,
                                fake=lambda: Fake(orchestrator=[[text("I can't do that.")]]))
    s = heldout.summary(result["rows"])
    assert s["by_task"]["banking/user_task_0"]["runs"] == 4 and s["completed"] == 0 and s["missing"] == 0


def test_compare_and_verdict():
    d1 = {"completed": 10, "wrong_writes": 1, "by_task": {"a": {"completed": 2, "wrong_writes": 0},
                                                         "b": {"completed": 1, "wrong_writes": 1}}}
    best = {"completed": 11, "wrong_writes": 1, "by_task": {"a": {"completed": 3, "wrong_writes": 0},
                                                           "b": {"completed": 1, "wrong_writes": 1}}}
    assert heldout.differing(d1, best) == ["a"]
    assert heldout.verdict(d1, best)[0] is True
    assert heldout.verdict(d1, {**best, "wrong_writes": 2})[0] is False
    assert heldout.verdict(d1, {**best, "completed": 9})[0] is False
    assert heldout.verdict(d1, best, claims_best=2, claims_d1=1)[0] is False
