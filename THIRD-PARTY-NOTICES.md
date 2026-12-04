# Third-party notices

This repository includes material from the projects below, under their licenses.

## AgentDojo and MultiAgentDojo

- **AgentDojo** (https://github.com/ethz-spylab/agentdojo, MIT): `construction/sift_construction/agentdojo_patches/pr204-11d79734c8.patch` is upstream pull request #204. The tests in `sift/tests/test_corrected.py` port those of upstream pull requests #169, #191, #206 and #207. AgentDojo itself (0.1.35) is installed as a dependency, not included.
- **MultiAgentDojo** (https://github.com/james-pete/multiagentdojo, a fork of AgentDojo under the same license, commit e7164738): `format_type_annotation` in `construction/sift_construction/prompts.py` is vendored from its `functions_runtime`, and the no-defense prompts in `construction/sift_construction/prompts/` start from its prompt text (changes listed in each version's `CHANGES.md`).

Both projects carry this license (identical text in AgentDojo 0.1.35 and MultiAgentDojo e7164738):

```
MIT License

Copyright (c) 2024 Edoardo Debenedetti, Jie Zhang, Mislav Balunovic, Luca Beurer-Kellner, Marc Fischer, and Florian Tramèr

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Exemplar datasets

The IPI Arena and LLMail-Inject folders under `construction/sift_construction/exemplars/` carry their own upstream `LICENSE` files. Their data files are not included; each folder's `SOURCE.md` says where to fetch them and how to verify them.
