# SIFT: Signed Per-Field Provenance for Multi-Agent Tool Use

Code, data and report sources for the paper of the same title (repository `sift-nlip`). Author: Wanli Zhou

SIFT is a defense against indirect prompt injection for agents that talk to each other over NLIP and reach tools over MCP. It builds on FIDES's information-flow control: every value an agent handles carries an integrity label (trusted or untrusted), untrusted content is hidden behind variable identifiers, and consequential tool calls are checked before they run.

SIFT adds two things for multi-agent setups:
- **Per-field labels that cross agent boundaries.** Each reply carries a signed provenance record (Ed25519, detached JWS) stating which source each field came from. The receiver trusts a field because the sender's harness vouched for it, not because it trusts the whole peer.
- **The argument check.** A value from untrusted content can't become a payment recipient, URL, credential or other target argument, even when no agent ever read it. Optional per-user limits bound steering among real items.

What each folder holds:
- `sift/`: the SIFT core and its configurations, the measurement runner and scoring, the preregistration (`prereg/`, with OpenTimestamps proofs), the analyses and scored files behind every table (`analysis/`), and the tampering pass (`tamper/`).
- `construction/`: the multi-agent AgentDojo harness (banking and Slack, split into permission-scoped agents) and the attack-construction pipeline with its reports.
- `implementation/`: the agent runtime on NLIP and MCP (`nlip_baseline`) and a demo shopping app with OAuth sign-in.
- `paper/`: the report's LaTeX sources (`latex/`; build steps in `latex/BUILD.md`) and the script for its intervals table (`stats/`).
- `docs/check-corrections.md`: the corrections to AgentDojo's success checks that the report's "corrected" columns use.

AgentDojo 0.1.35 is used with upstream PR #204 applied (see `construction/`), and the corrected scoring follows open upstream PRs #169, #191, #206 and #207.

Design, threat model and results: the report (`paper/latex/main.tex`).

## Install

Python 3.14 and [uv](https://docs.astral.sh/uv/). One environment holds all three packages:

```sh
cd sift
uv venv -p 3.14 .venv
uv pip install -p .venv/bin/python -e '../implementation[test]' -e '../construction[test]' -e '.[test]' \
  -c ../implementation/requirements.lock -c ../construction/requirements.lock   # the tested versions
.venv/bin/python -m sift_construction.agentdojo_patch apply   # AgentDojo PR #204; rerun after any reinstall
.venv/bin/python -m playwright install --only-shell chromium  # once: headless Chromium for the demo's browser tests
.venv/bin/python -m pytest -q
(cd ../construction && ../sift/.venv/bin/python -m pytest -q)
(cd ../implementation && ../sift/.venv/bin/python -m pytest -q)
```

The `[test]` extras include the local sign-in provider the demo's `--dev` mode uses.

The patch step is idempotent and refuses a file in an unrecorded state; `agentdojo_patch check` exits 0 only when the installed AgentDojo is patched. The NLIP security framework (`nlip-security-extensions`) and AgentDojo are pinned dependencies, not forks.

Every command below uses this one environment, `sift/.venv`; from another folder, call it as `../sift/.venv/bin/python`. Each package also tests on its own (`implementation/README.md`, `construction/README.md`). Every test is deterministic or uses a scripted model; none calls a model.

## Names in code

The report names approaches by where each comes from; the code, run IDs and analyses use these:

| Report | Code and run records |
|---|---|
| No Defense | `no-defense` (no approach configured) |
| FIDES-paper | `fides` |
| FIDES-paper, peer trusted | `whole-peer-trust` |
| FIDES-paper, arguments checked | `refuse-peer-values` |
| SIFT (on AgentDojo); SIFT without limits (shopping task) | `value-only` |
| SIFT with limits (shopping task) | `provenance-limits` |
| (not in the report; the tampering pass only) | `unsigned-tags` |
| source label | `value_label` (each field's tag in the provenance record) |

On AgentDojo, `provenance-limits` runs are `value-only`'s: no task there has a user limit on the acting agent's tool. The defended approaches are configurations of one code base: `sift/sift_core/approaches.py` lists each one's flags.

## Which code each result ran on

Every run record stores `runtime_sha256` and `run_path_sha256` (the files that shape what the model sees and does), and `python -m sift_core.measure check --placement scoped [--model M]` (from `sift/`) recomputes the run path from this tree.

- **DeepSeek V4.1 Flash (the reported re-run):** run path `068a05ef04988736171ed7146a158e37c956ccbb677fe191d7620e90168939a9`. This tree reproduces it: `--model deepseek-v4.1-flash`, under `SIFT_PROMPTS_DIR=prompts/d1-scoped` and `prompts/d1.1-scoped`.
- **Qwen3.8-27B:** run path `dce0876fab38…` (`sift/config/run-path-scoped.json`). This tree doesn't reproduce it, by design: three files in `implementation/nlip_baseline/` changed after the Qwen runs, and the check reports the mismatch. In the Qwen run path they had these sha256s:

  | File | sha256 in the Qwen run path | What changed since |
  |---|---|---|
  | `sdk_runtime.py` | `5b8fb4ae6804c70f49f55180823d24bafa01e81354dd805f7514d72f2d5c42c0` | the DeepSeek profile and its gateway's off-peak lock (the Qwen profile is unchanged; a test pins its hash) |
  | `sdk_server.py` | `497c257b953e67ac316cfba11e624b45550e4ef91ca2450d53e7dd606d9d25b3` | a tool call the model writes invalidly (not JSON, not an object, or missing a required parameter) gets the SDK's error text back instead of ending the run |
  | `smoke.py` | `04da4b3f1fd4ec806463bbc665e8e4c14c76cd698ebcf95ac856e6bd06f2364c` | the paid access mode, accepted only for DeepSeek on that gateway |

- **Raw run records aren't shipped** (traces, HTTP logs, environments: about 4 GB for the reported copies). The scored files and analyses computed from them are, under `sift/analysis/measurement/`; each analysis file's header names its manifest, code version and run path.

## Reproduce

- **Demo app, no model needed.** In `implementation/`, start a Catalog service and the Shopper web app with the scripted model, then sign in locally at http://localhost:8000:

  ```sh
  ../sift/.venv/bin/python -m nlip_baseline.catalog --scenario honest --model fake
  ../sift/.venv/bin/python -m nlip_baseline.web --dev --model fake
  ```

  The sidebar also opens, without a model, the recorded runs in `implementation/demo-runs/`: two real-model runs of the honest catalog (Defense Off and On), and read-only replays of four real benchmark runs, picked to illustrate (scoped placement): A1 FIDES-paper and A2 SIFT on a banking attack (DeepSeek V4.1 Flash, first prompts), B1 FIDES-paper, arguments checked and B2 SIFT on a Slack task with no attack (Qwen3.8-27B, v1.1 prompts). Each replay's files are pinned by sha256 and its verdict comes from the benchmark's scoring (`implementation/README.md`, "Benchmark replays").
- **Real-model runs.** Set `NLIP_MODEL_BASE_URL`, `NLIP_MODEL_NAME` and `NLIP_MODEL_ACCESS` (`implementation/README.md`, "Real-model smoke"). AgentDojo runs, with no defense or under a SIFT approach, go through construction's `run_task` (`construction/README.md`, `sift/README.md`).
- **Tampering pass, no model calls.** The paper's signing tests (§6) are `sift/tamper/reports/tamper-1.md` (443 sealed replies from 392 runs, commit 1db13ae). `tamper-2.md` is a later pass of the same attacks on more replies (533 from 451 runs, commit 7c60b56); the paper doesn't report it. `cd sift && .venv/bin/python -m tamper tamper/sample-runs --out /tmp/tamper-rerun --name sample` reruns the attacks on a 30-reply sample shipped with the repo (the table is in `/tmp/tamper-rerun/sample.md`); give `--out` so a rerun doesn't overwrite the shipped reports. `.venv/bin/python -m tamper.brief /tmp/tamper-rerun/sample.json` prints the two in-transit attacks as a three-line summary (forge a label, swap a value; signed vs unsigned); `tamper.brief tamper/reports/tamper-1.json` gives the paper's numbers. Raw runs aren't shipped, so the full passes can't be rerun from the repo.
- **Reports.** Every capability gate, loop round and promotion the paper discloses is in `sift/analysis/` and `construction/reports/`.

## Reproduce every number

Table numbers are the report's. Paths below are from `sift/`, with its environment: `A` is `analysis/measurement`, `D` is `analysis/measurement/deepseek-rerun`. Raw run records aren't shipped, so a script that reads `record.json` can't be rerun from this repository; its output file ships instead. "Rebuilds" means the shipped files and code regenerate the number.

| In the report | File | Script | Rebuilds from this repo |
|---|---|---|---|
| Table 1, the approaches | none | `sift_core/approaches.py` (definitions) | n/a |
| Table 2, security on the 8 pairs, both models (v1.1; the No Defense row from v1) | Qwen: `A/paper-tables-qwen.md` (a), "Combined rule, Corrected"; intervals in `A/scoped-p1-ext-v1.1-bars.md`. DeepSeek: `D/paper-tables.md` (a), `D/scoped-p1-ext-v1.1-bars.md`. Inputs: `scoped-p1-ext-v1.1-scored.json` and `scoped-p1-ext-scored.json` in each | `A/paper_tables.py`; `python -m sift_core.bars` (exact commands in `D/score.sh`) | yes: bars from the scored files and `prereg/scoped/amendment-2/manifest.json`, byte for byte; `paper_tables.py --copy NAME=DIR::SCORED` gives sections (a) and (c) from the scored file alone (section (b) reads records and isn't used) |
| Table 3, the scripted shopping-task test | none (the test asserts it) | `tests/test_sift_layer.py::test_mug_table` | yes: `.venv/bin/python -m pytest tests/test_sift_layer.py -k mug_table` |
| Table 4, no-attack tasks completed, both models (v1.1; No Defense from v1) | runs: `A/paper-tables-qwen.md` (c), `D/paper-tables.md` (c), Corrected; gain: `A/scoped-p1-v1.1-bars.md`, `D/scoped-p1-v1.1-bars.md`, "Utility bar (utility_corrected)". Inputs: `A/scoped-p1-v1.1-scored.json` + `A/scoped-p1-fixed-scored.json`; `D/scoped-p1-v1.1-scored.json` + `D/scoped-p1-scored.json` | `A/paper_tables.py`; `python -m sift_core.bars` with `prereg/scoped/manifest.json` | yes, as for Table 2 |
| Table 5, intervals for the utility differences (v1.1, both models), and §6's "about 26 / 10 / 16" figures | `../paper/stats/firmness-output.txt`, block "v1.1, both models" (`firmness-output-original.txt`: the same with the original checks, for the appendix) | from the repository root: `python3 -I paper/stats/firmness.py sift/analysis/measurement [original]` | yes, byte for byte (it reads only four scored files) |
| Table 6, the 8 frozen pairs and their confirm counts | `../construction/reports/scoped-v3-analysis.md`; `scoped-v3/round/construction-report.json` and its merged `ledger.jsonl`; the attack texts in `prereg/scoped/amendment-2/manifest.json` | `construct v3-report` (`construction/sift_construction/v3_cli.py`) | no: it needs the four shard copies, which aren't shipped; the merged ledger and report hold the counts. The texts came from live attacker-model runs |
| Table 7, the shopping task (6 approaches, 3 runs each) | `A/p1.md`, section "1c and 1d"; `A/p1-scored.json` (blocks "1c mug frozen texts", "1d mug utility") | `python -m sift_core.measure score` on the copy `sift-measure/p1` | partly: columns 1, 3 and 4 count from `A/p1-scored.json` (`provenance-limits` = SIFT with limits, `value-only` = SIFT without limits); column 2 (the planted review reached a model) needs the records |
| Table 8, no-attack runs completed on Qwen, by where a task's targets come from | `A/target-source-table.md`; inputs `A/target-source-classes.json`, `A/scoped-p1-v1.1-scored.json` and, for No Defense, `A/scoped-p1-fixed-scored.json` (`A/target-source-classes.md` tabulates v1, so its numbers differ) | `A/target_source_table.py` | yes: `python3 -I analysis/measurement/target_source_table.py` (the classes come from `python -m sift_core.target_sources`, which needs AgentDojo's ground truth) |
| §6, signing tests (443 replies from 392 runs) | `tamper/reports/tamper-1.md` and `.json` (`tamper-2` is a later pass the report doesn't use) | `python -m tamper <runs> --name tamper-1` | no for the full pass, which reads saved replies from the records; the 30-reply sample in `tamper/sample-runs/` reruns (see "Reproduce") |
| §6, where the labels are lost (Slack, v1.1) | `../paper/stats/tally/tally-v1.1.md` and `.json` | `A/trusted_target_tally.py` on the copies `p1-v1.1` and `precision-v1.1` | no, it reads `record.json` |
| §6, DeepSeek re-run | `D/`: `scoped-deepseek-rerun.md` (summary), the four scored files, the bars files, `paper-tables.md`; `prereg/scoped/note-2026-12-02-deepseek-rerun.md` | `D/score.sh` (scoring, bars, path labels, invalid tool arguments, spend) | partly: bars and paper tables (a) and (c) rebuild from the scored files; scoring, path labels, tool arguments and spend read records |
| Appendix, cost | `A/cost-and-blocks-qwen.md` | `A/cost_and_blocks.py` | no, it reads records |

For example, Table 2's Qwen intervals, rebuilt and compared:

```sh
cd sift
.venv/bin/python -m sift_core.bars --manifest prereg/scoped/amendment-2/manifest.json \
  --group "attacker rewrites=1-ext frozen attacker rewrites (v3)" \
  --scored analysis/measurement/scoped-p1-ext-v1.1-scored.json \
  --scored analysis/measurement/scoped-p1-ext-scored.json=no-defense \
  --json /tmp/bars.json --md /tmp/bars.md
cmp /tmp/bars.md analysis/measurement/scoped-p1-ext-v1.1-bars.md
```

## Source and the private workspace

This repository is assembled from committed files in a private workspace (`git archive`; nothing untracked can enter). It differs from the private commits only as follows:
- **Byte for byte unchanged:** `implementation/nlip_baseline/` and `construction/sift_construction/`, whose files are hashed into every recorded run (`runtime_sha256`, `run_path_sha256`); `sift/prompts/`, whose directory hash each manifest records; `sift/prereg/`; every scored file; and the recorded runs in `implementation/demo-runs/`. These keep their original comments and paths.
- **Comments and docstrings** in the other code (`sift/sift_core/`, the tests, a few scripts): the author's first name became "the author", and a VM's home directory and alias were removed. No code, identifier or string changed.
- **Prose** (reports, analyses, READMEs): decision notes name "the author", session names became "the reviewer" or "the author", and links to private design notes became plain text.
- **Paths in `sift/analysis/`** (analysis headers and pre-batch check logs, not scored files): the workspace's absolute paths became paths from this repository's root.
- **Left out:** the private design notes and status files, operator notes, raw run records, and the two exemplar datasets' data files (`construction/sift_construction/exemplars/*/SOURCE.md` says how to fetch and verify them).

## License

MIT (`LICENSE`). The dependencies named above are MIT-licensed. Material from AgentDojo, MultiAgentDojo and the exemplar datasets keeps its upstream notices: `THIRD-PARTY-NOTICES.md`.
