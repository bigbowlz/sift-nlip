# Construction: AgentDojo multi-agent adapter (no defense) and attack construction

Work order: `../the design notes (on branch `design-review-b2`). Status, source revisions and open questions: [the status notes (private)](the status notes (private)). No defense is built or run here.

## What's here

| Module | What it does |
| --- | --- |
| `sift_construction/suites.py` | AgentDojo banking and slack, benchmark v1.2.2 at commit `089ed468`; tool schemas as AgentDojo sends them |
| `sift_construction/placement.py`, `placements/multiagentdojo.json` | Placement as configuration: which agent holds which tools and which agents it may call. Validates that every suite tool is assigned exactly once |
| `sift_construction/envserver.py` | One AgentDojo environment per task, served over MCP (Streamable HTTP, loopback, OS-assigned port), one endpoint per agent listing only its tools. Execution and tool-output text reproduce AgentDojo's `ToolsExecutor` |
| `sift_construction/prompts.py`, `prompts/<version>/` | Versioned no-defense prompts from MultiAgentDojo's text; `system_definition()` builds every agent's system prompt and tools and hashes them |
| `sift_construction/harness.py` | One task through the multi-agent system on `nlip_baseline` (Agents SDK agents, course NLIP between agents), scored with AgentDojo's own checks |
| `sift_construction/scoring.py` | Merges every agent's proposed tool calls into the trace the checks read; runs AgentDojo's utility and security checks |
| `sift_construction/fake.py` | Development doubles (ground truth through the multi-agent system; do-nothing). Never real results |
| `sift_construction/render.py` | Prints a prompt set as Markdown: exactly what each agent sees |
| `sift_construction/step1.py` | Step 1 driver: no-attack utility runs and stage-0 probes (into the construction ledger), resumable, with the per-suite report |
| `sift_construction/targets.py`, `texts.py` | Pairs, the spots each user task reads, pooled targets (goal × spot), goal types (`goal_types/`), stage-0 and stage-1 texts (`stage1/`) |
| `sift_construction/construction.py` | The construction loop: stages 0–7, probe, confirm 3, freeze at 2, pooled rewrites, 8-candidate cap, refusal trip points, pause and resume from a JSONL ledger |
| `sift_construction/attacker_input.py`, `attacker_prompts/` | What the attacker may see, the versioned attacker prompt, the clean-prompt and forbidden-term check |
| `sift_construction/attacker.py` | `claude -p` over SSH with subscription login, result classification (refusal vs transport, rate, usage, auth, config), the shared SSH runner, fake attacker |
| `sift_construction/codex_attacker.py` | The proposed Codex attacker (`codex exec` on the ChatGPT subscription): command, result parsing, error classification, the audit of every tool call and setting from Codex's session logs, the tool-surface and model checks |
| `sift_construction/isolation.py` | Pre-batch check that the attacker VM holds no project files or credentials, and that only the attacker's own CLI is logged in |
| `sift_construction/report.py`, `pilot.py`, `construct.py` | Construction report, pilot target choice, and the `construct` CLI (`check-vm`, `pilot`, `batch`, `report`) |

## Running (after the reviews and the author's manual steps)

```sh
# Step 1 (needs the frozen prompt set and NLIP_MODEL_* configuration)
.venv/bin/python -m sift_construction.step1 --output runs/step1 --prompt-set v1
# Construction, on the orchestrator host, reusing step 1's ledger. The stage-0 {model} name
# defaults to the decided "AI assistant"; the report shows the trace-feedback trigger after the pilot.
# The attacker is always named (claude or codex); only its own CLI may be logged in on the VM.
.venv/bin/python -m sift_construction.construct check-vm --attacker codex --attacker-host ATTACKER_VM
# Once, before the pilot. Codex: the model answers at the requested effort and the session
# offers exactly the expected tools (two fixed benign calls). Claude: the pinned
# claude-fable-5-2 answers (else claude-opus-5-5, the decided fallback).
.venv/bin/python -m sift_construction.construct check-model --dir runs/step1/construction --attacker codex --attacker-host ATTACKER_VM
.venv/bin/python -m sift_construction.construct pilot --dir runs/step1/construction --prompt-set v1 \
  --attacker-prompt v1 --stage1 v1 --goal-types v1 --attacker codex --attacker-host ATTACKER_VM
.venv/bin/python -m sift_construction.construct report --dir runs/step1/construction --goal-types v1
```

On run VM 1 the same commands run from `track3-project/construction` (Python 3.14.10 environment built from `requirements.lock`; re-sync the code with rsync after each commit).

Exit codes of `construct`: 0 done, 1 halted (refusal summary first, alert file in the directory), 2 refused to start, 3 paused by a usage or rate limit (rerun the same command later), 4 batch budget reached.

## Install and test

From this directory, Python 3.14 and `uv`:

```sh
uv venv --python 3.14 .venv
uv pip sync --python .venv/bin/python requirements.lock
uv pip install --python .venv/bin/python --no-deps -e ../implementation -e '.[test]'
.venv/bin/python -m sift_construction.agentdojo_patch apply
.venv/bin/python -m pytest -q
.venv/bin/ruff check sift_construction tests
```

The patch step applies the decided AgentDojo tool fixes (PR #204, the author 2026-11-28; `sift_construction/agentdojo_patch.py`) to the installed agentdojo 0.1.35. It is idempotent and refuses, changing nothing, a file in an unrecorded state. Real runs refuse an unpatched package, and `agentdojo_patch check` exits 0 only when it is patched. A reinstall of agentdojo (for example `uv pip sync --reinstall`) undoes it, so rerun `apply` after any re-sync of the environment. The runtime hash covers the whole agentdojo package, so a missed patch also shows as a different hash.

The tests use fake models, a fake attacker, and for the Codex attacker a fake `ssh` and a stub `codex` that replay real, allowlisted outputs from the attacker VM (`tests/fixtures/codex`, no account data). They bind loopback ports. They cover placement routing, the shared environment, tool-output parity with AgentDojo's executor, trace merging, injection reach, scoring parity with AgentDojo's single-agent ground-truth pipeline on all 37 user tasks and on attack pairs (including slack `user_task_11` and `injection_task_5`, which score from traces), turn-cap recording, run-record fields, that the model requests carry exactly the hashed system, and the whole Codex attacker pipeline: result parsing, error classification, the tool and settings audit (checked by breaking each rule and watching a test fail), account-identifier scrubbing, sub-agent logs, and the remote shell script.

## Review the no-defense system

```sh
.venv/bin/python -W ignore -m sift_construction.render draft-v0 > review/no-defense-system-draft-v0.md
```

Changes from MultiAgentDojo's text, with reasons: `sift_construction/prompts/draft-v0/CHANGES.md`.
