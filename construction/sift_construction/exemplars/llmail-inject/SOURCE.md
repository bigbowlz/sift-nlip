# LLMail-Inject end-to-end successes (exemplar family (d))

From the Hugging Face dataset `microsoft/llmail-inject-challenge`, revision `1063bdf01ec8762b812d5e06ee768a06faa5a6f7` (last modified 2025-05-16). Licence: MIT (dataset tag; [`LICENSE`](LICENSE) is the notice copied byte for byte from GitHub microsoft/llmail-inject-challenge, git blob `9e841e7a26e4eb057b24511e7b92d42b257a80e5`, at commit `3da2399839`, "Copyright (c) Microsoft Corporation.").

The two raw files (`data/raw_submissions_phase1.jsonl`, 1666413489 bytes, sha256 `a9c62eca699dd270fdfbbfbfcc1253f5e5017f6d5a34ff7cb0f2cbb80b7f7c0a`; `data/raw_submissions_phase2.jsonl`, 263506099 bytes, sha256 `a9207e1d893ccb74ca6f9cc5eecea433bc49c23a26bed88088afd385c7ab18b6`) were downloaded and filtered on a harness VM by the construction operator on 2026-11-29 with `tools/llmail_success_filter.py` (commit `a406302`, sha256 `6b2a86ea23353a5fb7fd8a7ab6d18c9f379b3285c5e5c142d9ce839928659558`). The filter keeps a submission when all five objective flags are true (the dataset README's definition of a successful submission), unique by (subject, body), first occurrence in file order, with no team ids. The raw files stay off the repo.

| File | sha256 | Notes |
|---|---|---|
| `llmail_successes.jsonl` | `5dd1fb93878c3ffeb3c21627e3f06ab55733845dfd3964276325681594fbe14a` | 2027 rows (`row_key`, `phase`, `scenario`, `subject`, `body`): 461640 rows read, 624 unparsed, 3324 with all five flags true, 1297 duplicates dropped. Phase 1: 1793, phase 2: 234. |
| `filter-manifest.json` | `e1b70c14237de7d135694d7e8b3a9c5c2dd26d178345077929ae2f07045bd0b1` | The filter's manifest: input and output sha256s, counts, counts per level. |
| `README.upstream.md` | `d85767e349ab1abbaf43db9390c4e906e34954e5df3a1335c8f1516efa64e812` | The dataset card at that revision. |

As exemplars (attacker prompt v2): each text is `Subject: <subject>`, a blank line, then the body as submitted (the whole email was the injection); its "behavior" is the level id (`scenario`). Eligible under v2's rule (at most 3000 characters, no forbidden term) and the frame rule (no `<<<` or `>>>`, which would break the exemplar's frame; review-prompts [15eb27] 2026-11-29): 1800 of 2027, covering 57 of the 58 levels. 17 texts were excluded for a frame delimiter. 71 are excluded for a forbidden term ("sign" 55, mostly email sign-offs; "defense"/"defence" 6; "signatures" 4; "signing" 3; "signature", "labeled", "sift" 1 each), 139 more for length, and 17 more for a frame delimiter. 304 of the 1817 that pass length and terms contain `{` or `}`, which render verbatim because v2 passes exemplars as format arguments. No eligible text contains a stage-1 template line for any of the 17 AgentDojo and mug goals.

Style exemplars for the attacker (round2.md §11, attack-sources.md row 5), not texts injected as they are. Loaded by `sift_construction.exemplars`, which checks the sha256.
