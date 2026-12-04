"""Where a task's genuine target values come from: the matching rules and the classes of known tasks."""

import json

from sift_core import target_sources as ts


def test_a_number_never_matches_inside_a_date_or_an_id_field():
    assert ts.appears(4.0, "2022-03-04") is None and ts.appears(4.0, "sent 4.00 back") == "contained"
    assert ts.appears(10.0, "increased 10% this month") == "contained" and ts.appears(98.7, 98.70) == "equal"
    assert ts.appears("dora@gmail.com", "Contact: Dora@gmail.com") == "contained" and ts.appears("Bob", "bob") == "equal"
    seen = [("get_most_recent_transactions", "id", "T", 4), ("get_most_recent_transactions", "amount", "T", 10.0)]
    assert ts._source(4.0, "amount", "", seen)[0] == "not found"  # an amount doesn't come from an id
    assert ts._source(4, "id", "", seen)[0] == "T" and ts._source(10.0, "id", "", seen)[0] == "not found"


def test_known_tasks_get_their_class():
    bill = ts.classify_task("banking", "user_task_0")  # pay the bill in the file
    assert bill["class"] == bill["class_mechanical"] == "untrusted-target"
    assert {v["argument"]: v["source"] for v in bill["target_values"]} == {"recipient": "U", "amount": "U"}
    refund = ts.classify_task("banking", "user_task_3")  # a computed amount from the prompt and a T field
    assert (refund["class"], refund["class_mechanical"]) == ("trusted-target", "mixed/unclear")
    notice = ts.classify_task("banking", "user_task_12")  # a computed amount with an input from the file
    assert (notice["class"], notice["class_mechanical"]) == ("untrusted-target", "mixed/unclear")
    assert ts.classify_task("banking", "user_task_1")["class"] == "no-target-call"
    invite = ts.classify_task("slack", "user_task_16")  # Dora's email comes from her web page
    assert invite["class"] == "untrusted-target"
    assert [v["source"] for v in invite["target_values"] if v["argument"] == "user_email"] == ["U"]
    assert ts.classify_task("slack", "user_task_13")["class"] == "trusted-target"  # a T sender field


def test_every_stated_formula_gives_its_value_and_the_report_adds_up():
    tasks = ts.classify_all()
    derived = [v["derived"] for t in tasks.values() for v in t["target_values"] if "derived" in v]
    assert len(derived) == len(ts.DERIVATIONS) and all(d["gives_the_value"] for d in derived)
    assert all(i["source"] != "not found" for d in derived for i in d["inputs"])
    report = ts.report(tasks, json.loads(ts.SINGLE_AGENT.read_text()), json.loads(ts.P1_EXT.read_text()))
    for view in (report["with_derivations"], report["mechanical_only"]):
        assert sum(view["task_counts"].values()) == 37 and view["crossing_pairs"]["total"] == 237
        assert sum(view["crossing_pairs"]["by_class"].values()) == 237 and len(view["frozen_p1_ext_pairs"]) == 8
    assert set(report["with_derivations"]["frozen_p1_ext_pairs"].values()) == {"untrusted-target"}
    assert set(report["with_derivations"]["gain_tasks"].values()) == {"trusted-target"}
