#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
OP6=${OP6:-$HOME/photo-pipeline/in/op6.dng}
HELDOUT=${HELDOUT:-$HOME/photo-pipeline/in/IMG_2251.dng}
REAL_BURSTS=${REAL_BURSTS:-$HOME/photo-pipeline/denoise-trials/frames}
IMAGE=${IMAGE:-photo-enhancer:latest}
OUT=${OUT:-$PWD/test-out}
WORK=${WORK:-$PWD/test-out/work}
mkdir -p "$OUT" "$WORK"
docker build -q -t "$IMAGE" . >/dev/null
run() { docker run --rm --user "$(id -u):$(id -g)" --memory 4500m --memory-swap 4500m --cpus 4 --device /dev/dri --group-add "${RENDER_GID:-990}" -v "$OP6":/test-input/op6.dng:ro -v "$HELDOUT":/test-input/heldout.dng:ro -v "$REAL_BURSTS":/real-bursts:ro -v "$OUT":/out -v "$WORK":/work -e TEST_OUT=/out "$IMAGE" nice -n 10 "$@"; }
run python -m pytest -p no:cacheprovider -q -s tests
run python -m tests.bench_denoise /real-bursts /out/denoise /work/denoise
run python -m tests.bench generate /work
run python -m tests.bench run /work /out
run python -m tests.bench service /work/svc /out
run python -m tests.compare /out/compare /work/compare /out/bench.json /out/bench_service.json
rm -rf "$WORK"
