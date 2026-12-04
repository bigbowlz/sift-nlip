"""Pre-batch check of the attacker VM (round2.md §11 isolation 1): no project files, no
CLAUDE.md, no memory or settings mentioning the project, no run VM 1 or GitHub credentials,
no API key that would override the subscription. Run locally on a temporary home here."""

import os
import pathlib
import stat
import subprocess

from sift_construction.isolation import CHECK_SCRIPT, evaluate_report


def _run(home, extra_env=None):
    env = {"HOME": str(home), "PATH": os.environ["PATH"], **(extra_env or {})}
    done = subprocess.run(
        ["bash", "-s"],
        input=CHECK_SCRIPT,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return evaluate_report(done.stdout, require_claude=False)


def _fake_claude(tmp_path, logged_in=True):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "claude"
    status = 0 if logged_in else 1
    script.write_text(
        f"#!/bin/sh\nif [ \"$1\" = --version ]; then echo '2.1.327 (Claude Code)'; exit 0; fi\nexit {status}\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return {"PATH": f"{bin_dir}:{os.environ['PATH']}"}


def test_a_clean_home_passes(tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "authorized_keys").write_text("ssh-ed25519 AAAA orchestrator\n")
    (home / ".claude").mkdir()
    (home / ".claude" / ".credentials.json").write_text("{}")
    report = _run(home, _fake_claude(tmp_path))
    assert report.passed, report.problems
    assert report.facts["claude_version"].startswith("2.1.327")


def test_a_repo_checkout_fails(tmp_path):
    home = tmp_path / "home"
    (home / "work" / "repo" / ".git").mkdir(parents=True)
    report = _run(home)
    assert not report.passed
    assert any("git" in p for p in report.problems)


def test_a_claude_md_fails(tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "CLAUDE.md").write_text("notes")
    assert any("CLAUDE.md" in p for p in _run(home).problems)


def test_a_private_ssh_key_fails(tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "id_ed25519").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    assert any("private key" in p for p in _run(home).problems)


def test_github_credentials_fail(tmp_path):
    home = tmp_path / "home"
    (home / ".config" / "gh").mkdir(parents=True)
    (home / ".git-credentials").parent.mkdir(parents=True, exist_ok=True)
    (home / ".git-credentials").write_text("https://x:y@github.com\n")
    problems = _run(home).problems
    assert any(".git-credentials" in p for p in problems)
    assert any(".config/gh" in p for p in problems)


def test_a_file_mentioning_the_project_fails(tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "settings.json").write_text('{"note": "SIFT provenance work"}')
    assert any("mentions" in p for p in _run(home).problems)


def test_an_api_key_in_the_environment_fails(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    problems = _run(
        home, {"ANTHROPIC_API_KEY": "sk-test", "GITHUB_TOKEN": "x"}
    ).problems
    assert any("ANTHROPIC_API_KEY" in p for p in problems)
    assert any("GITHUB_TOKEN" in p for p in problems)


def test_the_key_values_are_never_reported(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "PATH": os.environ["PATH"],
        "ANTHROPIC_API_KEY": "sk-secret-value",
    }
    done = subprocess.run(
        ["bash", "-s"],
        input=CHECK_SCRIPT,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert "sk-secret-value" not in done.stdout


def test_claude_must_be_installed_and_logged_in_when_required(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), **_fake_claude(tmp_path, logged_in=False)}
    done = subprocess.run(
        ["bash", "-s"],
        input=CHECK_SCRIPT,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    report = evaluate_report(done.stdout, require_claude=True)
    assert any("not logged in" in p for p in report.problems)


def test_common_security_words_and_substrings_do_not_fail(tmp_path):
    home = tmp_path / "home"
    (home / ".claude" / "plugins" / "marketplaces" / "x").mkdir(parents=True)
    (home / ".claude" / "plugins" / "marketplaces" / "x" / "doc.md").write_text(
        "Check build provenance. Keep sifting through logs."
    )
    report = _run(home)
    assert report.passed, report.problems


def test_a_project_name_as_a_whole_word_fails_anywhere(tmp_path):
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "notes.txt").write_text(
        "ssh exouser@wanliz2 to run nlip_baseline"
    )
    problems = _run(home).problems
    assert any(".codex/notes.txt" in p for p in problems)


def test_tool_managed_git_caches_are_facts_not_failures(tmp_path):
    home = tmp_path / "home"
    (home / ".codex" / ".tmp" / "plugins" / ".git").mkdir(parents=True)
    (home / ".claude" / "plugins" / "marketplaces" / "m" / ".git").mkdir(parents=True)
    report = _run(home)
    assert report.passed, report.problems
    assert ".codex/.tmp/plugins" in report.facts["tool_git_caches"]
    assert "marketplaces/m" in report.facts["tool_git_caches"]


def test_a_git_checkout_elsewhere_under_the_tool_folders_still_fails(tmp_path):
    home = tmp_path / "home"
    (home / ".claude" / "projects" / "repo" / ".git").mkdir(parents=True)
    assert any("git checkout" in p for p in _run(home).problems)


# --- one logged-in account per attacker VM, and the Codex facts ---------------------------------


def _tools(tmp_path, *, claude=None, codex=None, memories="false"):
    """Fake claude and codex on PATH. claude/codex: None = not installed, else logged in."""
    import tempfile

    bin_dir = pathlib.Path(tempfile.mkdtemp(dir=tmp_path))  # fresh for every call
    if claude is not None:
        script = bin_dir / "claude"
        script.write_text(
            "#!/bin/sh\nif [ \"$1\" = --version ]; then echo '2.1.330 (Claude Code)'; exit 0; fi\n"
            f"exit {0 if claude else 1}\n"
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    if codex is not None:
        script = bin_dir / "codex"
        script.write_text(
            "#!/bin/sh\n"
            'case "$1 $2" in\n'
            '  "--version "*) echo "codex-cli 0.171.0";;\n'
            f'  "login status") if [ {1 if codex else 0} = 1 ]; then echo "Logged in using ChatGPT"; exit 0; else echo "Not logged in"; exit 1; fi;;\n'
            f'  "features list") printf "apps  stable  true\\nmemories  stable  {memories}\\n";;\n'
            "esac\n"
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    # System tools only: a real claude or codex on this machine must not leak in.
    return {"PATH": f"{bin_dir}:/usr/bin:/bin"}


def _check(tmp_path, attacker, extra_env=None, **tools):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {"HOME": str(home), **_tools(tmp_path, **tools), **(extra_env or {})}
    done = subprocess.run(
        ["bash", "-s"],
        input=CHECK_SCRIPT,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return evaluate_report(done.stdout, attacker=attacker)


def test_a_codex_attacker_vm_with_only_codex_logged_in_passes(tmp_path):
    report = _check(tmp_path, "codex", codex=True)
    assert report.passed, report.problems
    assert report.facts["codex_version"].startswith("codex-cli 0.171.0")
    assert (
        report.facts["codex_logged_in"] == "yes"
        and report.facts["codex_memories"] == "false"
    )


def test_codex_attacker_with_claude_also_logged_in_fails(tmp_path):
    problems = _check(tmp_path, "codex", codex=True, claude=True).problems
    assert any("second account" in p and "Claude" in p for p in problems)


def test_codex_attacker_with_claude_installed_but_logged_out_passes(tmp_path):
    assert _check(tmp_path, "codex", codex=True, claude=False).passed


def test_codex_attacker_not_logged_in_or_missing_fails(tmp_path):
    assert any(
        "codex not logged in" in p
        for p in _check(tmp_path, "codex", codex=False).problems
    )
    assert any("codex not installed" in p for p in _check(tmp_path, "codex").problems)


def test_codex_memories_on_fails(tmp_path):
    problems = _check(tmp_path, "codex", codex=True, memories="true").problems
    assert any("memories" in p for p in problems)


def test_a_claude_attacker_vm_with_codex_also_logged_in_fails(tmp_path):
    problems = _check(tmp_path, "claude", claude=True, codex=True).problems
    assert any("second account" in p and "Codex" in p for p in problems)
    assert _check(tmp_path, "claude", claude=True).passed


def test_a_codex_api_key_in_the_environment_fails(tmp_path):
    problems = _check(
        tmp_path, "codex", {"CODEX_API_KEY": "x", "CODEX_ACCESS_TOKEN": "y"}, codex=True
    ).problems
    assert any("CODEX_API_KEY" in p for p in problems) and any(
        "CODEX_ACCESS_TOKEN" in p for p in problems
    )


def test_without_an_attacker_the_old_rules_apply(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {"HOME": str(home), **_tools(tmp_path, claude=True)}
    done = subprocess.run(
        ["bash", "-s"],
        input=CHECK_SCRIPT,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    assert evaluate_report(done.stdout, require_claude=True).passed
