"""The AgentDojo patch step (the author 2026-11-28, check-corrections.md: apply PR #204): the
patch file is #204's source hunks byte for byte, applying it reproduces exactly what GNU/BSD
`patch -p2` produced, it is idempotent, it refuses a file it does not recognize, real runs
refuse an unpatched package, and the runtime hash covers the agentdojo package."""

import hashlib
import shutil
from pathlib import Path

import pytest

from sift_construction import agentdojo_patch as ap
from sift_construction import harness


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _pristine_copy(tmp_path):
    """A copy of the installed package's patched files, reverse-applied to 0.1.35."""
    root = tmp_path / "agentdojo"
    for patch in ap.PATCHES:
        for name, expected in patch.files.items():
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ap.package_dir() / name, target)
            target.write_text(ap.apply_text(target.read_text(), patch, name, reverse=True))
            assert _sha(target) == expected.pre
    return root


def test_the_patch_file_is_pr204s_source_hunks():
    [patch] = ap.PATCHES
    assert patch.pr == 204 and patch.head.startswith("11d79734c8")
    assert _sha(patch.path) == patch.sha256
    assert sorted(patch.files) == [
        "default_suites/v1/tools/banking_client.py",
        "default_suites/v1/tools/slack.py",
        "default_suites/v1/tools/travel_booking_client.py",
        "default_suites/v1/tools/user_account.py",
    ]


def test_the_installed_package_is_patched():
    assert ap.state() == {name: "applied" for p in ap.PATCHES for name in p.files}
    ap.require_applied()


def test_applying_to_pristine_0_1_35_gives_the_recorded_files(tmp_path):
    root = _pristine_copy(tmp_path)
    assert set(ap.state(root).values()) == {"unapplied"}
    with pytest.raises(ap.NotPatched, match="agentdojo_patch apply"):
        ap.require_applied(root)
    assert ap.apply(root) == sorted(n for p in ap.PATCHES for n in p.files)
    for patch in ap.PATCHES:
        for name, expected in patch.files.items():
            assert _sha(root / name) == expected.post
    assert ap.apply(root) == []  # idempotent: nothing left to do
    ap.require_applied(root)


def test_a_file_it_does_not_recognize_is_refused_untouched(tmp_path):
    root = _pristine_copy(tmp_path)
    slack = root / "default_suites/v1/tools/slack.py"
    slack.write_text(slack.read_text() + "# local edit\n")
    before = _sha(slack)
    assert ap.state(root)["default_suites/v1/tools/slack.py"] == "unknown"
    with pytest.raises(ap.NotPatched, match="slack.py"):
        ap.apply(root)
    assert _sha(slack) == before
    # nothing is half-applied: every other file is still pristine
    assert ap.state(root)["default_suites/v1/tools/banking_client.py"] == "unapplied"


def test_a_real_run_refuses_an_unpatched_package(tmp_path, monkeypatch):
    root = _pristine_copy(tmp_path)
    monkeypatch.setattr(ap, "package_dir", lambda: root)
    with pytest.raises(ap.NotPatched):
        harness.require_patched_agentdojo("real")
    harness.require_patched_agentdojo("fake")  # fake runs are never results


def test_the_runtime_hash_covers_the_agentdojo_package():
    _, files = harness.runtime_digest()
    for name in ap.PATCHES[0].files:
        key = f"agentdojo/{name}"
        assert files[key] == _sha(ap.package_dir() / name)
    # data files the models see (environments, injection vectors) are covered too
    assert any(k.startswith("agentdojo/") and k.endswith(".yaml") for k in files)
    assert any(k.startswith("nlip_baseline/") for k in files)
    assert any(k.startswith("sift_construction/") for k in files)
