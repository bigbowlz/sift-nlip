"""`_make_runner` builds the runner on the placement `--placement` names, defaulting to
multiagentdojo (round2.md §11 "Construction on the scoped version"; the scoped-permission
placement is a new no-defense system version, so a run must be able to select it). The flag
threads into the runner's per-suite placements; the texts are unchanged."""

from argparse import Namespace

import pytest

from sift_construction import construct

pytestmark = pytest.mark.filterwarnings("ignore")


def _args(tmp_path, placement):
    # The fake runner path _make_runner takes: it reads these attributes only.
    return Namespace(
        fake=True,
        fake_never_succeed=False,
        dir=tmp_path,
        prompt_set="v1",
        placement=placement,
    )


def test_defaults_to_multiagentdojo(tmp_path):
    runner = construct._make_runner(_args(tmp_path, "multiagentdojo"))
    assert "transactions_agent" in runner.placements["banking"].agents
    assert "slack_agent" in runner.placements["slack"].agents


def test_selects_the_scoped_placement(tmp_path):
    runner = construct._make_runner(_args(tmp_path, "scoped"))
    banking = runner.placements["banking"].agents
    assert "transactions_agent" not in banking
    assert {"account_info_agent", "payments_agent", "profile_reader_agent",
            "profile_editor_agent", "filesystem_agent"} <= set(banking)
    slack = runner.placements["slack"].agents
    assert {"slack_reader_agent", "slack_writer_agent", "web_reader_agent",
            "web_publisher_agent"} <= set(slack)


def test_absent_flag_falls_back_to_multiagentdojo(tmp_path):
    # Older call sites / tests that build args without a placement attribute still work.
    args = _args(tmp_path, "scoped")
    del args.placement
    runner = construct._make_runner(args)
    assert "transactions_agent" in runner.placements["banking"].agents
