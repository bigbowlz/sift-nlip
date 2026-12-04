"""The defended AgentDojo trial wrapper (design 893af21): scripted, never a result."""

from test_agentdojo_traces import answers, multi_agent_turns

from sift_core import trial


async def test_trial_runs_through_run_task_and_summarizes(tmp_path):
    summary = await trial.main_async(tmp_path / "t", "fake", approaches=["fides"], tasks=[("banking", "user_task_0")],
                                     fake=multi_agent_turns,
                                     fake_query_model=answers("UK12345678901234567890", 98.7))
    row = summary["runs"]["fides/banking-user_task_0"]
    assert summary["label"] == "trial, not results"
    assert row["completed"] is True and row["blocks"] == [] and row["failure"] is None
    assert row["replies"] >= 1 and row["quarantined_llm_calls"] == 2 and row["infrastructure_failed_attempts"] == 0
    assert "trial, not results" in (tmp_path / "t" / "summary.md").read_text()
    again = await trial.main_async(tmp_path / "t", "fake", approaches=["fides"], tasks=[("banking", "user_task_0")],
                                   fake=lambda: None)  # resumes: the finished run isn't redone
    assert again["runs"] == summary["runs"]


def test_trial_scope_matches_design():
    # round2.md §7, §10: provenance + limits reuses value-only's runs on AgentDojo; unsigned
    # tags runs only in label attacks.
    assert trial.APPROACHES == ("fides", "whole-peer-trust", "refuse-peer-values", "value-only")
    assert trial.PLACEMENT == "multiagentdojo" and len(trial.TASKS) == 5
