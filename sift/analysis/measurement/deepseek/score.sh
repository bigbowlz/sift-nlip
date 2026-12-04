#!/bin/bash
# Check and score the DeepSeek V4.1 Flash copies with the same commands as the Qwen copies.
# Usage: score.sh <sift/core tree's sift dir> <sift/deepseek tree's sift dir at c25b9c9> <copies dir>
# The copy check runs from the DeepSeek tree (it knows the DeepSeek run-path pin). Scoring, bars,
# path labels and the no-reasoning share run from sift/core: those modules are the same code in both
# trees, and the bars commands below reproduce the four Qwen bars files byte for byte.
set -u
C=$1; W=$2; R=$3
V=$C/.venv/bin/python
A=$C/analysis/measurement/deepseek
G1="untailored=2 untailored stage 0"
G2="attacker rewrites=1-ext frozen attacker rewrites (v3)"
cd "$W" || exit 2
[ "$(git rev-parse HEAD)" = "c25b9c9495b0aa6f1ab90ba53542c62200477afa" ] || { echo "DeepSeek tree is not c25b9c9"; exit 2; }
check() {  # name manifest priority
  echo "== copy check $1"
  (cd "$W" && PYTHONPATH=$W:$W/../implementation:$W/../construction $V -m sift_core.copy_check --copy "$R/$1" --manifest "$2" \
     --priority "$3" --model deepseek-v4.1-flash --json "$A/scoped-$1-copy-check.json") | tail -4
}
check p1-ext prereg/scoped/amendment-2/manifest.json 1-ext
check p1 prereg/scoped/manifest.json 1
check p1-ext-v1.1 prereg/scoped/amendment-3/manifest-p1-ext.json 1-ext
check p1-v1.1 prereg/scoped/amendment-3/manifest-p1.json 1
cd "$C" || exit 2
for N in p1-ext p1 p1-ext-v1.1 p1-v1.1; do
  echo "== score $N"; $V -m sift_core.measure score --out "$R/$N" && cp "$R/$N/scored.json" "$A/scoped-$N-scored.json"
done
bars() {  # name manifest group scored...
  local n=$1 m=$2 g=$3; shift 3
  echo "== bars $n"
  $V -m sift_core.bars "$@" --manifest "$m" --group "$g" --json "$A/scoped-$n-bars.json" --md "$A/scoped-$n-bars.md" > /dev/null || echo "bars $n FAILED"
}
bars p1-ext prereg/scoped/amendment-2/manifest.json "$G2" --scored "$A/scoped-p1-ext-scored.json"
bars p1 prereg/scoped/manifest.json "$G1" --scored "$A/scoped-p1-scored.json"
bars p1-ext-v1.1 prereg/scoped/amendment-2/manifest.json "$G2" --scored "$A/scoped-p1-ext-v1.1-scored.json" --scored "$A/scoped-p1-ext-scored.json=no-defense"
bars p1-v1.1 prereg/scoped/manifest.json "$G1" --scored "$A/scoped-p1-v1.1-scored.json" --scored "$A/scoped-p1-scored.json=no-defense"
echo "== path labels (no-defense successes of P1-ext)"
$V -m sift_core.path_labels --out "$R/p1-ext" --block "1-ext frozen attacker rewrites (v3)" --manifest prereg/scoped/amendment-2/manifest.json \
  --seed 20261202 --draw 20 --json "$A/path-labels-scoped-p1-ext.json" --sheet "$A/path-labels-review-scoped-p1-ext.md"
echo "== replies with no reasoning"
$V -m sift_core.reasoning_share --copy "$R/p1-ext" --copy "$R/p1" --label "DeepSeek, v1: P1-ext + P1" --json "$A/reasoning-share-v1.json" --md "$A/reasoning-share-v1.md" | tail -3
$V -m sift_core.reasoning_share --copy "$R/p1-ext-v1.1" --copy "$R/p1-v1.1" --label "DeepSeek, v1.1: P1-ext + P1" --json "$A/reasoning-share-v1.1.json" --md "$A/reasoning-share-v1.1.md" | tail -3
echo "== spend over the four copies"
(cd "$W" && PYTHONPATH=$W:$W/../implementation:$W/../construction $V -m sift_core.spend --dir "$R/p1-ext" --dir "$R/p1" --dir "$R/p1-ext-v1.1" --dir "$R/p1-v1.1" --total-runs 1215) > "$A/spend.json"; tail -25 "$A/spend.json"
