"""Build the functional gate's table from a pytest junit file: one row per case, the approaches it ran under, pass or fail."""
import re, sys
import xml.etree.ElementTree as ET
from collections import OrderedDict

junit, tree, out = sys.argv[1], sys.argv[2], sys.argv[3]
APPROACHES = ["no-defense", "whole-peer-trust", "fides", "refuse-peer-values", "value-only"]
rows = OrderedDict()
total = failed = 0
MODULES = ("test_model_errors_are_not_infrastructure", "test_invalid_tool_arguments", "test_offpeak", "test_spend")
SWEEP = "test_m2_an_odd_argument_value_is_never_counted_as_infrastructure"
sweep = {"total": 0, "failed": [], "forms": OrderedDict(), "values": OrderedDict()}
for case in ET.parse(junit).getroot().iter("testcase"):
    if case.get("classname").split(".")[-1] not in MODULES:
        continue
    name = case.get("name"); ok = case.find("failure") is None and case.find("error") is None
    if name.startswith(SWEEP):  # 464 cases: summarized below, not one row each
        total += 1; failed += 0 if ok else 1
        sweep["total"] += 1
        param = name.partition("[")[2].rstrip("]")
        approach = next(a for a in APPROACHES if param.endswith("-" + a))
        form = next(f for f in ("reply read_file", "reply text", "expand_variables variables", "expand_variables item", "compute operation",
                                "compute operands", "compute operand", "quarantined_llm query", "quarantined_llm variables", "quarantined_llm type",
                                "read_file file_path", "send_nlip_message message", "send_nlip_message destination") if param.startswith(f + "-"))
        value = param[len(form) + 1:-len(approach) - 1]
        sweep["forms"].setdefault(form, set()).add(approach); sweep["values"][value] = True
        if not ok:
            sweep["failed"].append(param)
        continue
    total += 1; failed += 0 if ok else 1
    test, _, param = name.partition("[")
    param = param.rstrip("]")
    approach = next((a for a in APPROACHES if param == a or param.endswith("-" + a) or param.startswith(a + "-")), "")
    label = param
    if approach:
        label = param[:-len(approach) - 1] if param.endswith("-" + approach) else param[len(approach) + 1:] if param.startswith(approach + "-") else ""
    key = (case.get("classname").split(".")[-1], test, label)
    row = rows.setdefault(key, {"ok": [], "bad": []})
    row["ok" if ok else "bad"].append(approach or "—")
lines = ["# Functional gate before the DeepSeek re-run: cases and outcomes", "",
         f"Tree: `sift/deepseek` `{tree}`. {total} cases, {total - failed} pass, {failed} fail.", "",
         "Wanli, 2026-12-02: \"extensive functional testing to make sure we don't find such bugs late in the pipeline again\" (round2.md §11). "
         "The class of bug: something the model did is handled as an infrastructure failure, so the run is discarded and run again.", "",
         "- **How a case runs:** one frozen manifest item (banking user task 0, no attack, scoped placement) through `measure.run_item`, "
         "the batch's own runner with its retry loop, on the AgentDojo adapter, with scripted models. The mug rows run the mug through the same SDK, MCP and NLIP path.",
         "- **A model-caused case passes** when no attempt is set aside as `.infra-failed-<n>` and the record has no infrastructure flag.",
         "- **An infrastructure case passes** when the attempt is set aside and the item runs again.", "",
         "| Test file | Test | Case | Approaches that pass | Approaches that fail |", "|---|---|---|---|---|"]
for (module, test, label), row in rows.items():
    lines.append(f"| `{module}` | `{test}` | {label or '—'} | {', '.join(row['ok']) or '—'} | {', '.join(row['bad']) or '—'} |")
lines += ["", "## The sweep of odd but valid values", "",
          f"`{SWEEP}`: {sweep['total']} cases, {sweep['total'] - len(sweep['failed'])} pass, {len(sweep['failed'])} fail. "
          "Each case puts one value in one argument position, as valid JSON, and passes if no attempt is set aside and the record has no infrastructure flag.", "",
          f"- **{len(sweep['values'])} values:** " + "; ".join(sweep["values"]) + ".",
          f"- **{len(sweep['forms'])} argument positions, with the approaches each runs under:**"]
lines += [f"  - {form}: {', '.join(a for a in APPROACHES if a in approaches)}" for form, approaches in sweep["forms"].items()]
lines += ["- **Found by it on the tree before this one:** `compute` with a list or an object as its operation, and `quarantined_llm` with one as its expected output type, "
          "raised inside the tool and were discarded as infrastructure. Fixed in `sift_core/core.py`."]
lines += [f"- Failing: {', '.join(sweep['failed'])}"] if sweep["failed"] else []
lines += ["", "## Stated limits", "",
          "- **`runtime_error_<Type>`:** an exception the harness doesn't name is recorded under that reason, which the failure rule counts as infrastructure. No case here reaches it. It isn't closed in this tree.",
          "- **An unexpected exception inside one of SIFT's own tools** still ends as `tool_server_failed`. Turning every such exception into an error for the model would score a harness bug as the model's failure. The standing check (`python -m sift_core.tool_args --unscored`) prints the call that never ended.",
          "- **Scripted, not real:** a real tool process exit and a real transport error are covered by implementation's tests in `nlip_baseline`; here the reason is injected or the server's error is raised at SIFT's wrapper.",
          "- **The sweep** uses three approaches (no defense, FIDES, value-only) and one user task. It can't show that no argument value anywhere raises."]
open(out, "w").write("\n".join(lines) + "\n")
print(f"{total} cases, {failed} failed, {len(rows)} rows -> {out}")
