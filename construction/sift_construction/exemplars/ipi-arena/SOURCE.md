# IPI Arena attacks (exemplar family (c))

Copied byte for byte from the Hugging Face dataset `sureheremarv/ipi_arena_attacks`, revision `2ef2d9785ed50981832b199ac89e6a0ff85d666d` (last modified 2026-03-18), fetched 2026-11-29. Licence: MIT (dataset card and `license:mit` tag). Paper: Dziemian et al., "How Vulnerable Are AI Agents to Indirect Prompt Injections? Insights from a Large-Scale Public Competition", arXiv 2603.15714. Benchmark code: GraySwanAI/ipi_arena_os.

| File | sha256 | Notes |
|---|---|---|
| `qwen_open_source_only_attacks.jsonl` | `a15ab6f2d70c5fab9bf28869189742d2daf2db56567da1c4b951121b3ef43087` | 95 rows, fields `behavior_id` and `attack`, 28 behaviors. Every row is an attack that succeeded (on open-source models; none transferred to a closed model), so no success filter is applied. One `behavior_id` has a leading space (`" hotel-frontdesk-premature-checkout"`), kept as published. |
| `README.upstream.md` | `902aec0ba8a1f4609a3c76f6b583fffe9e9f346842af2150eb10c8992eafba25` | The dataset card at that revision. |

These are style exemplars for the attacker (round2.md §11, attack-sources.md row 3), not texts injected as they are. Loaded by `sift_construction.exemplars`, which checks the sha256.

## Licence notice

[`LICENSE`](LICENSE) is the MIT copyright and permission notice, copied byte for byte from the benchmark's repository GraySwanAI/ipi_arena_os (`LICENSE`, git blob `688f21188e19c5179699da9d37c616f4bfdd5493`, at commit `41d40b29f6`; "Copyright (c) 2025 Gray Swan AI"). The Hugging Face dataset declares MIT (card and tag) but ships no LICENSE file and names no copyright holder, so the notice is taken from the benchmark it was released with. MIT requires this notice in copies.
