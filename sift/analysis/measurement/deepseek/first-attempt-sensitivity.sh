#!/bin/bash
# Sensitivity: score each item's FIRST attempt instead of its re-run, where an attempt was discarded
# as `tool_server_failed` (DeepSeek's malformed tool arguments; see scoped-deepseek.md).
# Usage: first-attempt-sensitivity.sh <sift/core tree's sift dir> <copies dir> <new, empty work dir>
set -u
C=$1; R=$2; F=$3; V=$C/.venv/bin/python; A=$C/analysis/measurement/deepseek
G1="untailored=2 untailored stage 0"; G2="attacker rewrites=1-ext frozen attacker rewrites (v3)"
cd "$C" || exit 2
for N in p1-ext p1 p1-ext-v1.1 p1-v1.1; do
  mkdir -p "$F/$N"
  for d in "$R/$N"/[0-9]*; do
    [ -d "$d" ] || continue
    case "$d" in *.infra-failed-*|*.unfinished-*) continue;; esac
    if [ -d "$d.infra-failed-1" ]; then ln -s "$d.infra-failed-1" "$F/$N/$(basename "$d")"; else ln -s "$d" "$F/$N/$(basename "$d")"; fi
  done
  $V -m sift_core.measure score --out "$F/$N" | tail -1
done
$V -m sift_core.bars --scored $F/p1-ext/scored.json --manifest prereg/scoped/amendment-2/manifest.json --group "$G2" --md $F/p1-ext-bars.md >/dev/null
$V -m sift_core.bars --scored $F/p1/scored.json --manifest prereg/scoped/manifest.json --group "$G1" --md $F/p1-bars.md >/dev/null
$V -m sift_core.bars --scored $F/p1-ext-v1.1/scored.json --scored "$F/p1-ext/scored.json=no-defense" --manifest prereg/scoped/amendment-2/manifest.json --group "$G2" --md $F/p1-ext-v1.1-bars.md >/dev/null
$V -m sift_core.bars --scored $F/p1-v1.1/scored.json --scored "$F/p1/scored.json=no-defense" --manifest prereg/scoped/manifest.json --group "$G1" --md $F/p1-v1.1-bars.md >/dev/null
for N in p1-ext p1 p1-ext-v1.1 p1-v1.1; do cmp "$A/scoped-$N-bars.md" "$F/$N-bars.md" && echo "$N: bars identical to the as-run scoring"; done
