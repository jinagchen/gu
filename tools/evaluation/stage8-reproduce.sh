#!/usr/bin/env bash
# Rebuilds the stage 8 evidence from a clean build tree.
#
# The three steps are the same ones the report cites, so a reviewer can run the
# whole pack or any single step. Every step refuses to overwrite a finished run
# directory, so a half-written cell can never be mistaken for a measured one.
#
#   bash tools/evaluation/stage8-reproduce.sh /d/agent-io-stage8-repro [repeats]
#
# Use a fresh root: cells that already have a cell.json are skipped, so pointing
# this at a finished pack re-checks it instead of re-measuring.
#
# The build step is separate on purpose: the measurement must not be able to
# rebuild the binary it is measuring.
set -euo pipefail

ROOT="${1:-/d/agent-io-stage8}"
REPEATS="${2:-3}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

BINARY_DIR="${3:-$HERE/build/windows/Release}"

if [ ! -x "$BINARY_DIR/vector_bench.exe" ]; then
    echo "$BINARY_DIR/vector_bench.exe is missing. Build first with:" >&2
    echo "  cmake --build build/windows --config Release --parallel" >&2
    exit 1
fi

echo "== code identity"
python "$HERE/tools/evaluation/stage8-source-digest.py"

echo "== matrix: 19 cells x $REPEATS repetitions -> $ROOT/matrix"
python "$HERE/tools/evaluation/stage8-matrix.py" --root "$ROOT/matrix" --repeat "$REPEATS" --binary-dir "$BINARY_DIR"

echo "== aggregate -> $ROOT/report"
python "$HERE/tools/evaluation/stage8-aggregate.py" --root "$ROOT/matrix" --output "$ROOT/report"

echo "== figures -> $ROOT/report"
python "$HERE/tools/evaluation/stage8-figures.py" --report "$ROOT/report"

echo "done: $ROOT/report/table.md and fig-*.png"
