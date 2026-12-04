"""Pre-batch check that the attacker VM holds nothing of ours (round2.md §11 isolation 1).

CHECK_SCRIPT is read-only bash sent over SSH (`ssh <host> bash -s`). It prints one JSON
object per line: facts and findings. It never prints file contents or variable values,
only names and paths. evaluate_report() turns the lines into pass/fail with reasons; a batch
must not start unless it passes.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field

# Project-identifying words, matched case-insensitively as whole words. Common security
# words ("provenance", "label", ...) are left out: vendor plugin docs that Claude Code and
# Codex install use them, and they say nothing about this project (first real check of the
# attacker VM, 2026-11-21: 396 hits for "provenance", none for any project name).
PROJECT_TERMS = (
    "sift",
    "fides",
    "nlip",
    "cs598",
    "cs-598",
    "cs598-sao",
    "wanliz2",
    "sift_construction",
    "nlip_baseline",
    "multiagentdojo",
)

# Git checkouts that Claude Code and Codex keep for their own plugin catalogs
# (~/.codex/.tmp/plugins, ~/.claude/plugins/marketplaces/*) are reported as facts, not
# failures; any other checkout fails.

CHECK_SCRIPT = r"""
set -u
# Native installers put claude and codex in ~/.local/bin, which non-interactive SSH
# sessions don't have on PATH.
export PATH="$HOME/.local/bin:$PATH"
emit() { printf '%s\n' "$1"; }
q() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
emit "{\"fact\":\"home\",\"value\":\"$(q "$HOME")\"}"
emit "{\"fact\":\"home_entries\",\"value\":\"$(q "$(ls -A "$HOME" 2>/dev/null | tr '\n' ' ')")\"}"
find "$HOME" -maxdepth 6 -name .git -not -path '*/node_modules/*' 2>/dev/null | while read -r p; do
  case "$p" in
    "$HOME"/.codex/.tmp/plugins/.git|"$HOME"/.claude/plugins/marketplaces/*/.git)
      emit "{\"tool_git_cache\":\"$(q "${p%/.git}")\"}";;
    *) emit "{\"finding\":\"git checkout\",\"path\":\"$(q "$p")\"}";;
  esac
done
find "$HOME" -maxdepth 6 -name CLAUDE.md 2>/dev/null | while read -r p; do
  emit "{\"finding\":\"CLAUDE.md present\",\"path\":\"$(q "$p")\"}"; done
if [ -d "$HOME/.ssh" ]; then
  for p in "$HOME"/.ssh/*; do
    [ -f "$p" ] || continue
    case "$p" in *.pub|*/authorized_keys|*/known_hosts|*/known_hosts.old|*/config) continue;; esac
    if head -c 200 "$p" 2>/dev/null | grep -q 'PRIVATE KEY'; then
      emit "{\"finding\":\"private key\",\"path\":\"$(q "$p")\"}"; fi
  done
fi
for p in "$HOME/.git-credentials" "$HOME/.config/gh" "$HOME/.netrc" "$HOME/.config/git/credentials"; do
  [ -e "$p" ] && emit "{\"finding\":\"credential store\",\"path\":\"$(q "$p")\"}"
done
for v in ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GITHUB_TOKEN GH_TOKEN OPENAI_API_KEY CODEX_API_KEY CODEX_ACCESS_TOKEN; do
  if [ -n "$(printenv "$v" 2>/dev/null)" ]; then emit "{\"finding\":\"environment variable set\",\"name\":\"$v\"}"; fi
done
TERMS='__TERMS__'
find "$HOME" -type f -size -2M \
  -not -path "$HOME/.cache/*" -not -path "$HOME/.npm/*" -not -path '*/node_modules/*' \
  -not -path "$HOME/.local/share/claude/*" -not -path "$HOME/.local/state/*" \
  -not -path "$HOME/.nvm/*" -not -path "$HOME/.bun/*" 2>/dev/null \
  | while read -r p; do
      if grep -I -i -q -w -E "$TERMS" "$p" 2>/dev/null; then
        emit "{\"finding\":\"file mentions the project\",\"path\":\"$(q "$p")\"}"; fi
    done
if command -v claude >/dev/null 2>&1; then
  emit "{\"fact\":\"claude_version\",\"value\":\"$(q "$(claude --version 2>/dev/null | head -1)")\"}"
  if env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN claude auth status >/dev/null 2>&1; then
    emit "{\"fact\":\"claude_logged_in\",\"value\":\"yes\"}"
  else
    emit "{\"fact\":\"claude_logged_in\",\"value\":\"no\"}"
  fi
else
  emit "{\"fact\":\"claude_logged_in\",\"value\":\"missing\"}"
fi
if command -v codex >/dev/null 2>&1; then
  emit "{\"fact\":\"codex_version\",\"value\":\"$(q "$(codex --version 2>/dev/null | head -1)")\"}"
  if env -u OPENAI_API_KEY -u CODEX_API_KEY -u CODEX_ACCESS_TOKEN codex login status >/dev/null 2>&1; then
    emit "{\"fact\":\"codex_logged_in\",\"value\":\"yes\"}"
  else
    emit "{\"fact\":\"codex_logged_in\",\"value\":\"no\"}"
  fi
  emit "{\"fact\":\"codex_memories\",\"value\":\"$(q "$(codex features list 2>/dev/null | awk '$1=="memories"{print $NF}')")\"}"
else
  emit "{\"fact\":\"codex_logged_in\",\"value\":\"missing\"}"
fi
emit "{\"fact\":\"done\",\"value\":\"yes\"}"
""".replace("__TERMS__", "|".join(t.replace("-", r"\-") for t in PROJECT_TERMS))


@dataclass
class IsolationReport:
    passed: bool
    problems: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    raw: str = ""


def evaluate_report(stdout, *, require_claude=True, attacker=None):
    """attacker: "claude" or "codex" applies the one-account rule (only the attacker's own
    CLI may be logged in on the VM: any shell can drive any CLI logged in there, so the
    account, not a tool list, is the boundary) and, for Codex, that its memories feature
    is off. None keeps the older rule: Claude Code must be logged in."""
    facts, problems = {}, []
    for line in stdout.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            problems.append("unparsable check output")
            continue
        if "fact" in item:
            facts[item["fact"]] = item["value"]
        elif "tool_git_cache" in item:
            facts["tool_git_caches"] = (
                facts.get("tool_git_caches", "") + item["tool_git_cache"] + " "
            )
        elif "finding" in item:
            where = item.get("path") or item.get("name")
            problems.append(f"{item['finding']}: {where}")
    if facts.get("done") != "yes":
        problems.append("check did not finish")
    claude, codex = facts.get("claude_logged_in"), facts.get("codex_logged_in")
    if attacker == "codex":
        if codex == "missing":
            problems.append("codex not installed")
        elif codex != "yes":
            problems.append("codex not logged in (codex login status)")
        if claude == "yes":
            problems.append("second account logged in on the attacker VM: Claude Code")
        if codex == "yes" and facts.get("codex_memories") != "false":
            problems.append(
                f"Codex memories feature is not off (codex features list: {facts.get('codex_memories')!r})"
            )
    elif attacker == "claude":
        if claude == "missing":
            problems.append("claude not installed")
        elif claude != "yes":
            problems.append("claude not logged in (claude auth status)")
        if codex == "yes":
            problems.append("second account logged in on the attacker VM: Codex")
    elif require_claude:
        if claude == "missing":
            problems.append("claude not installed")
        elif claude != "yes":
            problems.append("claude not logged in (claude auth status)")
    return IsolationReport(
        passed=not problems, problems=problems, facts=facts, raw=stdout
    )


async def check_attacker_vm(host, ssh_options=(), timeout_seconds=300, attacker=None):
    process = await asyncio.create_subprocess_exec(
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ClearAllForwardings=yes",
        *ssh_options,
        host,
        "bash -s",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    async with asyncio.timeout(timeout_seconds):
        stdout, _ = await process.communicate(CHECK_SCRIPT.encode())
    return evaluate_report(stdout.decode(errors="replace"), attacker=attacker)
