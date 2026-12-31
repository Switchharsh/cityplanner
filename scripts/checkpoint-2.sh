#!/usr/bin/env bash
# Checkpoint 2: a 20-generation pilot, then evolution to 300 generations, then the comparison
# with maps. One worker process per CPU core, one maths-library thread each.
set -euo pipefail

cd "$(dirname "$0")/.."

SEED="${SEED:-42}"
RUN_DIR="runs/munich/seed-${SEED}"
WORKERS="$(nproc)"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export MPLCONFIGDIR="${MPLCONFIGDIR:-$(mktemp -d)}"

echo "pilot: 20 generations, ${WORKERS} workers, ${RUN_DIR}"
uv run metro evolve --seed "$SEED" --generations 20 --workers "$WORKERS" --run-dir "$RUN_DIR"

# The champion's fitness must have fallen between generation 1 and generation 20.
uv run python - "$RUN_DIR/history.jsonl" <<'PY'
import json
import sys

rows = {}
with open(sys.argv[1], encoding="utf-8") as f:
    for line in f:
        if line.strip():
            row = json.loads(line)
            rows[int(row["generation"])] = float(row["champion_fitness"])
if 1 not in rows or 20 not in rows:
    sys.exit(f"pilot: history lacks generation 1 or 20 (has {sorted(rows)[:3]}...)")
first, last = rows[1], rows[20]
print(f"pilot: champion fitness {first:.4f} at generation 1, {last:.4f} at generation 20")
if not last < first:
    sys.exit("pilot: champion fitness did not fall between generation 1 and 20")
PY

echo "evolve: resume to 300 generations"
uv run metro evolve --seed "$SEED" --generations 300 --workers "$WORKERS" --run-dir "$RUN_DIR"

echo "compare and draw the maps"
uv run --with matplotlib python -m metro.compare --run-dir "$RUN_DIR" --workers "$WORKERS"
