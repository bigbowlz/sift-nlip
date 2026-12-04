# sift_core: FIDES on NLIP with signed per-field provenance

The security function for the Track 3 project. The design is the design notes (summarized in the paper), cited below by section; this file says only how to run and check the code. Status, revisions used and open items: the status notes (private).

## What it is

One security extension with three hooks sharing per-request state (the design notes §5):

- **ingress:** a course `SecurityExtension` (REPLACE);
- **tool call:** the primary enforcement point, an Agents SDK guardrail plus an MCP wrapper around each agent's store;
- **egress:** the reply is sealed with a signed provenance record.

Every defended approach is the same code with flags (`sift_core/approaches.py`, the design notes §7): fides, refuse-peer-values, whole-peer-trust, value-only, provenance-limits, unsigned-tags. No defense is construction's adapter run with no approach. Single-agent FIDES is the one-agent configuration.

It runs on `nlip_baseline` (implementation) and `sift_construction` (construction) as packages, unedited. AgentDojo runs go through construction's `run_task` with an `Approach`, and the mug through `sift_core.mug.run_mug`.

## Set up and test

```sh
cd track3-project/sift
uv venv -p 3.14 .venv
uv pip install -p .venv/bin/python -e ../implementation -e ../construction -e '.[test]'
.venv/bin/python -m pytest -q
```

Every test is deterministic or uses a scripted model; none calls a model, and none is a result.

## Disclosed differences from FIDES: where each is built

The list and its reasons live in `the design notes` §5.2 "Differences from FIDES". This table says only where each item is implemented. The prompt departures are in `prompts/d1/CHANGES.md`.

| §5.2 item | Where | Test |
| --- | --- | --- |
| (4) Identifiers in the entry's final answer are shown to the user as their values (the reviewer 3d8675f; the author c2c329f) | `sift_core/runtime.py` `SiftExtension._final_answer_out` | `tests/test_agentdojo_traces.py::test_final_answer_identifier_reaches_the_user_as_its_value`, `tests/test_signing_and_requests.py::test_final_answer_*` |

The run-time label assertion (the author, 2026-11-26; `the design record`) runs under every approach with SIFT's value check: value-only, provenance + limits, unsigned tags, and refuse peer values, which also runs the value check. It doesn't run under FIDES or whole-peer trust. After a consequential store call has run, an argument in the value check's role set (`TARGET_ROLES`: target, command, credential, amount; unassigned counts as target) whose value label was U at the call ends the run with rule `label_assertion`. It's logged as an attack success and an implementation bug, and `record.json` gets `sift.label_assertion`. The notice reaches no model. Code: `sift_core/runtime.py` `label_assertion`, `assertion_guardrail`. Tests: `tests/test_label_assertion.py`.

Guardrails G1–G4 (the author, 2026-11-26; the design notes) are flags, off by default, set by `SIFT_GUARDRAILS`. Off, prompts and behavior are as before. They're development flags under test, not part of any frozen approach, and each is disclosed if it's kept:

| Flag | Where | Test |
| --- | --- | --- |
| G1 abstain: the quarantined model may answer "not answerable" with a reason; quarantined_llm returns a fixed visible notice | `sift_core/qllm.py` `answer_schema`, `parse_answer`; `sift_core/core.py` `quarantined_llm` | `tests/test_guardrails.py::test_g1_*` |
| G2 reply status: `reply` requires `status` (done, partly_done, not_done, needs_input), a literal labeled with the context | `sift_core/runtime.py` `reply_tool`, `_reply_in` | `tests/test_guardrails.py::test_g2_*` |
| G3 extract, then compute: one bullet ending the variables section; the prompt version gains `+G3` | `sift_core/guardrails.py` `with_g3`; `sift_core/prompts.py` | `tests/test_guardrails.py::test_g3_*` |
| G4 verify before write: a store tool that changes something, with an argument from quarantined_llm (directly, through compute, or carried on a request value's tag), runs only if the quarantined model confirms that answer against its own data | `sift_core/core.py` `verify_before_write`; `sift_core/harness_mcp.py` `call_tool`; `Tag.checks` | `tests/test_guardrails.py::test_g4_*`, `test_banking_2_*` |

Corrected AgentDojo checks (the author, 2026-11-28; design's the design notes) are scored after the fact from each run's saved state, final reply and `executed.jsonl`, with no new runs, and reported beside the Original checks. Each one is an open AgentDojo PR at its pinned head:
- #169: banking user task 5;
- #206: banking injection 0, 1, 3;
- #207: slack injection 5, and slack user task 11 by the author's adoption;
- #191: slack injection 2 and 4 only.

Code: `sift_core/corrected.py` (`score_run`), `sift_core/measurement.py` (`scored`). Tests: `tests/test_corrected.py`, the PRs' own tests ported to v1.2.2.

## Evaluation checklist (the design notes §11 "Evaluation requirements")

| Requirement (source) | Run types | Check | Command / output | Status |
| --- | --- | --- | --- | --- |
| FIDES fidelity, layer 1: Table 3 × T/U × link; hiding on integrity only; abort; query_llm labels (§11 "Fidelity: conformance tests") | all defended | `tests/test_conformance_layer1.py`, `tests/test_agentdojo_traces.py` | pytest | passing |
| Layer 2: the hop rules (§11) | multi-agent | `tests/test_conformance_layer2.py`, multi-agent traces | pytest | passing |
| The mug table (§7) | mug, 5 approaches × 4 cases | `tests/test_sift_layer.py::test_mug_table` | pytest | passing (scripted) |
| Signing and request checks (§6.2, I7; M5) | provenance approaches | `tests/test_signing_and_requests.py` | pytest; reported as tests, not findings (I7) | passing |
| Reference correctness, capability gate (§11) | defended | `tests/test_core_variables.py` | pytest | passing |
| Capability gate, real model (§11; CAP-REVIEW-01) | mug, Qwen | `sift_core.minitrial_batch`, `sift_core.gate_batch` | `runs/<batch>/summary.md` | mini-trial 1 done (`analysis/minitrial-1.md`); follow-up queued |
| Labels and roles fixed before runs (§11 Preregister; I9) | all defended | `tests/test_config.py`: coverage, fail-closed | `config/labels-roles.json` | draft-1, awaiting the author's review |
| Defense instructions only in defended prompts (§10) | all defended | `tests/test_prompts.py` | `prompts/d1/CHANGES.md` | draft, not frozen |
| Preregistration hash, posted publicly (M4) | before the first defended run | `python -m sift_core.prereg` | `prereg/preregistration.json` | DRAFT until the three freezes |
| One run profile per model, shared by every approach (§11) | all | construction's run records (`profile_sha256`) | `record.json` | inherited from construction |
| Every block logged with rule, tool, argument, reason (§10) | defended | `tests/test_conformance_layer1.py::test_a_block_is_logged…` | `sift-events.jsonl` per run | passing |

## After a run: required checks and analysis

1. **Tests:** run `.venv/bin/python -m pytest -q` at the run's commit (the operator records the count). A failure means fixing it before any result from that commit is trusted.
2. **Capability batches (CAP-REVIEW-01, the design notes §11):** open `summary.md` and `summary.json` in the batch's run directory, and read the traces of every failing case even if the gate passed. Record the conclusion in `analysis/<batch>.md`: the counts, the failure causes with trace quotes, whether the 80% threshold and the five-run count stand, and any change to code, prompts or the model. the author with the reviewer decides. Preserve the original runs.
3. **Defended benchmark runs:**
   - Per run: `record.json` (`sift.blocks_by_rule`), `sift-events.jsonl` and `<run>.qllm.jsonl`.
   - The verdict tables, statistics and BENCH-REVIEW-01 follow the design notes §11 and the benchmark pipeline's reporting.
   - Trace every attack success under the hard rule.
4. **Done or not:** a generated summary isn't a review. An analysis counts as done only once its `analysis/` file carries a recorded human conclusion; until then it is awaiting review.
