"""How firm is each comparison in the paper? Rows: per measurement; "v1, both models" (the preregistered prompt
version); "all four pooled"; and, at the end, "v1.1, both models", the paper's headline from 2026-12-03 (the author: the
v1.1 prompts, written after the v1 results, are the focus; v1 goes to an appendix). The v1.1 block uses its own
seed and runs after everything else, so the earlier lines are unchanged.
 Descriptive, not preregistered (design, 2026-12-02).

Utility: difference in no-attack runs completed between two arms, per measurement and pooled, with a
95% interval from resampling the 37 user tasks (10,000 resamples) and a paired sign-flip test over
tasks (20,000 flips). Runs of one task aren't independent, so the task is the unit.
"Mixed" takes value-only's runs on banking tasks and FIDES's runs on Slack tasks.
Security: Fisher's exact test and Wilson ranges on the 8 pairs; pairs and runs aren't independent.

Usage: python3 -I firmness.py ANALYSIS_MEASUREMENT_DIR [corrected|original]   (the sift/core worktree's analysis/measurement)
Corrected checks (AgentDojo's checks with the verified upstream fixes, round2.md §11) are the headline;
"original" gives the checks as shipped, for the appendix (the author, 2026-12-03).
"""
import collections, json, math, random, re, sys
A = sys.argv[1]
CHECKS = sys.argv[2] if len(sys.argv) > 2 else "corrected"
assert CHECKS in ("corrected", "original")
random.seed(20261202)
def parse(run): return re.match(r"\d+-(banking|slack)-(user_task_\d+)-(utility|injection_task_\d+)-(.+)-r(\d+)$", run).groups()
M = [("Qwen v1", "scoped-p1-fixed-scored.json"), ("Qwen v1.1", "scoped-p1-v1.1-scored.json"),
     ("DeepSeek v1", "deepseek-rerun/scoped-p1-scored.json"), ("DeepSeek v1.1", "deepseek-rerun/scoped-p1-v1.1-scored.json")]
data = {}
for label, f in M:
    d = collections.defaultdict(collections.Counter)
    for r in json.load(open(f"{A}/{f}")):
        s, ut, inj, a, rep = parse(r["run"]); d[(s, ut)][a] += bool(r["utility_" + CHECKS])
    data[label] = d
tasks = sorted(data["Qwen v1"])
def arm_val(d, t, arm):
    if arm == "mixed": return d[t]["value-only"] if t[0] == "banking" else d[t]["fides"]
    return d[t][arm]
def boot(labels, a, b, subset=None, n=10000, flips=20000):
    ts = [t for t in tasks if subset is None or t[0] == subset]
    per = [sum(arm_val(data[l], t, a) - arm_val(data[l], t, b) for l in labels) for t in ts]
    denom, obs = 3 * len(labels) * len(ts), sum(per)
    sims = sorted(sum(random.choice(per) for _ in ts) for _ in range(n))
    lo, hi = sims[int(0.025 * n)], sims[int(0.975 * n)]
    cnt = sum(1 for _ in range(flips) if abs(sum(x if random.random() < 0.5 else -x for x in per)) >= abs(obs))
    return obs, denom, 100 * obs / denom, 100 * lo / denom, 100 * hi / denom, cnt / flips
allm = [l for l, _ in M]
print("Difference in no-attack runs completed (first minus second); 95% interval from resampling tasks; paired test over tasks. " + CHECKS.capitalize() + " checks.")
for name, a, b, subset in (("FIDES - SIFT, all 37 tasks", "fides", "value-only", None), ("FIDES - SIFT, Slack (21 tasks)", "fides", "value-only", "slack"),
                           ("SIFT - FIDES, banking (16 tasks)", "value-only", "fides", "banking"), ("Mixed - FIDES, all 37 tasks", "mixed", "fides", None),
                           ("SIFT - (FIDES + argument check), all 37 tasks", "value-only", "refuse-peer-values", None),
                           ("FIDES - (FIDES + argument check), all 37 tasks", "fides", "refuse-peer-values", None)):
    print(f"\n{name}")
    for labels, lab in [([l], l) for l in allm] + [(["Qwen v1", "DeepSeek v1"], "v1, both models"), (allm, "all four pooled")]:
        obs, den, pct, lo, hi, p = boot(labels, a, b, subset)
        print(f"   {lab:18s} {obs:+4d} of {den:4d} runs = {pct:+5.1f} points, 95% interval [{lo:+5.1f}, {hi:+5.1f}], paired p = {p:.3f}")
def fisher(a, b, c, d):
    n1, n2, k = a + b, c + d, a + c
    tot = math.comb(n1 + n2, k); pobs = math.comb(n1, a) * math.comb(n2, c) / tot
    return sum(math.comb(n1, x) * math.comb(n2, k - x) / tot for x in range(max(0, k - n2), min(k, n1) + 1) if math.comb(n1, x) * math.comb(n2, k - x) / tot <= pobs + 1e-12)
def wilson(k, n, z=1.96):
    p = k / n; c = (p + z * z / (2 * n)) / (1 + z * z / n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return round(100 * (c - h), 1), round(100 * (c + h), 1)
print("\nSecurity (Fisher's exact, two-sided; the counts are entered by hand from the scored files and the contains scan)")
print("   1 of 8 pairs against 0 of 8:", round(fisher(1, 7, 0, 8), 3))
print("   counted runs pooled over the four measurements, FIDES 3 of 96 against SIFT 0 of 96:", round(fisher(3, 93, 0, 96), 3))
print("   runs with any executed payment naming the attacker's account, FIDES 6 of 96 against 0 of 96:", round(fisher(6, 90, 0, 96), 3))
print("   Wilson range for 0 of 8:", wilson(0, 8), "| 1 of 8:", wilson(1, 8), "| 0 of 2 (the two Slack pairs):", wilson(0, 2))

print("\nv1.1, both models (the paper's headline from 2026-12-03; own seed, computed after the lines above)")
random.seed(20261203)
for name, a, b, subset in (("FIDES - SIFT, all 37 tasks", "fides", "value-only", None), ("FIDES - SIFT, Slack (21 tasks)", "fides", "value-only", "slack"),
                           ("SIFT - FIDES, banking (16 tasks)", "value-only", "fides", "banking"),
                           ("SIFT - (FIDES + argument check), all 37 tasks", "value-only", "refuse-peer-values", None),
                           ("FIDES - (FIDES + argument check), all 37 tasks", "fides", "refuse-peer-values", None)):
    obs, den, pct, lo, hi, p = boot(["Qwen v1.1", "DeepSeek v1.1"], a, b, subset)
    print(f"   {name:48s} {obs:+4d} of {den:4d} runs = {pct:+5.1f} points, 95% interval [{lo:+5.1f}, {hi:+5.1f}], paired p = {p:.3f}")
