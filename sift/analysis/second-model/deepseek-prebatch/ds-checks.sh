#!/bin/bash
# The DeepSeek pre-batch checks (ops/deepseek-batch.md), started by wall clock at 08:05:10 CST.
# Probe-sized; the lock refuses any call outside the window. The key is read into the environment and never printed.
set -u
W=/private/tmp/claude-501/-Users-wanlizhou-Learn-UIUC-UIUC-MCS-CS598-SAO/b57a3d5a-5150-406d-81f3-1a1f1032cd42/scratchpad/wt-deepseek/track3-project/sift
V=sift/.venv/bin/python
OUT=sift/runs/sift-measure-scoped-deepseek/check-2026-12-02
cd "$W" || exit 2
[ "$(git rev-parse HEAD)" = "c25b9c9495b0aa6f1ab90ba53542c62200477afa" ] || { echo "tree is not c25b9c9"; exit 2; }
[ -z "$(git status --porcelain -- . ../implementation ../construction)" ] || { echo "tree has uncommitted changes"; exit 2; }
export PYTHONPATH=$W:$W/../implementation:$W/../construction
unset NLIP_MODEL_PROXY SIFT_GUARDRAILS
export NLIP_MODEL_BASE_URL=https://gateway.yottalabs.ai/api/maas/
export NLIP_MODEL_NAME=deepseek-v4.1-flash
export NLIP_MODEL_ACCESS=paid
export NLIP_MODEL_API_KEY_ENV=YOTTA_API_KEY
YOTTA_API_KEY="$(cat ~/.config/yotta/api_key)"; export YOTTA_API_KEY
T=$1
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
