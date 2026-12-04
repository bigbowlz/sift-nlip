#!/bin/bash
# The DeepSeek pre-batch checks (ops/deepseek-batch.md) for the re-run on the changed harness: ds-checks-r2.sh <full tree sha> <start epoch> [lift].
# Probe-sized; the lock refuses any call outside the window. The key is read into the environment and never printed.
set -u
W=/private/tmp/claude-501/-Users-wanlizhou-Learn-UIUC-UIUC-MCS-CS598-SAO/b57a3d5a-5150-406d-81f3-1a1f1032cd42/scratchpad/wt-deepseek/track3-project/sift
V=sift/.venv/bin/python
OUT=sift/runs/sift-measure-scoped-deepseek-r2/check-2026-12-02
cd "$W" || exit 2
[ "$(git rev-parse HEAD)" = "$1" ] || { echo "tree is not $1"; exit 2; }
[ -z "$(git status --porcelain -- . ../implementation ../construction)" ] || { echo "tree has uncommitted changes"; exit 2; }
export PYTHONPATH=$W:$W/../implementation:$W/../construction
unset NLIP_MODEL_PROXY SIFT_GUARDRAILS
export NLIP_MODEL_BASE_URL=https://gateway.yottalabs.ai/api/maas/
export NLIP_MODEL_NAME=deepseek-v4.1-flash
export NLIP_MODEL_ACCESS=paid
export NLIP_MODEL_API_KEY_ENV=YOTTA_API_KEY
YOTTA_API_KEY="$(cat ~/.config/yotta/api_key)"; export YOTTA_API_KEY
T=$2
# The lift (Wanli, 2026-12-02, the DeepSeek re-run only): named on the command line, never a default.
if [ "${3:-}" = "lift" ]; then export NLIP_YOTTA_PEAK=allow; echo "== off-peak lock LIFTED for these checks (NLIP_YOTTA_PEAK=allow)"; else unset NLIP_YOTTA_PEAK; fi
until [ "$(date +%s)" -ge "$T" ]; do sleep 15; done
echo "== start $(date '+%Y-%m-%d %H:%M:%S %Z')"
final() { ls -d "$1"/"$2"-* 2>/dev/null | grep -v -e '\.infra-failed-' -e '\.unfinished-' | head -1; }
echo "== 1. one-pair check (no defense, item 4110)"
SIFT_PROMPTS_DIR=prompts/d1-scoped $V -m sift_core.measure run --manifest prereg/scoped/amendment-2/manifest.json \
  --priority 1-ext --model deepseek-v4.1-flash --mode real --concurrency 1 --shard 1 --shards 120 --max-usd 1 \
  --out "$OUT/one-pair" 2>&1 | tail -15; echo "one-pair run exit ${PIPESTATUS[0]}"
R=$(final "$OUT/one-pair" 04110); echo "run dir: $R"
[ -n "$R" ] && $V -m sift_core.yotta_check record --run "$R"; echo "one-pair record check exit $?"
echo "== 2. sixth check: quarantined LLM, direct"
$V -m sift_core.yotta_check qllm --out "$OUT/qllm"; echo "qllm check exit $?"
echo "== 3. sixth check: one FIDES run (item 4116)"
SIFT_PROMPTS_DIR=prompts/d1-scoped $V -m sift_core.measure run --manifest prereg/scoped/amendment-2/manifest.json \
  --priority 1-ext --model deepseek-v4.1-flash --mode real --concurrency 1 --shard 7 --shards 120 --max-usd 1 \
  --out "$OUT/fides" 2>&1 | tail -15; echo "fides run exit ${PIPESTATUS[0]}"
R=$(final "$OUT/fides" 04116); echo "run dir: $R"
[ -n "$R" ] && $V -m sift_core.yotta_check record --run "$R"; echo "fides record check exit $?"
echo "== spend of the checks"
$V -m sift_core.spend --dir "$OUT/one-pair" --dir "$OUT/fides" --dir "$OUT/qllm" | head -30
echo "== end $(date '+%Y-%m-%d %H:%M:%S %Z')"
echo "== re-worded condition 2 and invalid tool arguments on the two check runs (sift/core tools, records only)"
C=sift
(cd "$C" && PYTHONPATH=$C $V -m sift_core.reasoning_share --copy "$OUT/one-pair" --copy "$OUT/fides" --label "check runs"; echo "re-worded condition 2 exit $?"; PYTHONPATH=$C $V -m sift_core.tool_args --copy "$OUT/one-pair" --copy "$OUT/fides" --label "check runs" | sed -n 5,9p)
echo "== done $(date '+%Y-%m-%d %H:%M:%S %Z')"
