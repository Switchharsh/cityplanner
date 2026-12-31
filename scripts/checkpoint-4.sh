#!/usr/bin/env bash
# Checkpoint 4 (design section 13, "Batch run"): for each city a 20-generation pilot that must
# lower the champion's fitness, then 5 seeds with population 2,000 and 300 generations on the
# GPU, the comparison with maps for every seed, the spread over seeds and the website export of
# the best seed by CPU full evaluation.
#
# Stoppable and resumable: stop it at any time and start it again. Evolution resumes from each
# run's state.json; a seed at its generation target (or finished) is not evolved again; a
# comparison newer than its run's state.json is kept; the export is skipped when the website
# data is newer than the spread it was made from.
#
# Overrides (environment), e.g. for a smoke run of the control flow:
#   CITIES="munich berlin hamburg"  SEEDS="1 2 3 4 5"  POPULATION=2000  GENERATIONS=300
#   PILOT_GENERATIONS=20  DEVICE=gpu (cpu|gpu; empty: no --device flag)  WORKERS=$(nproc)
#   RUNS=runs (run folders: $RUNS/<city>/gpu-seed-<seed>)  WEB_DATA=web/public/data
# The pilot is the first PILOT_GENERATIONS generations of the first seed, so it is not repeated.
set -euo pipefail

cd "$(dirname "$0")/.."

CITIES="${CITIES:-munich berlin hamburg}"
SEEDS="${SEEDS:-1 2 3 4 5}"
POPULATION="${POPULATION:-2000}"
GENERATIONS="${GENERATIONS:-300}"
PILOT_GENERATIONS="${PILOT_GENERATIONS:-20}"
DEVICE="${DEVICE-gpu}"
WORKERS="${WORKERS:-$(nproc)}"
RUNS="${RUNS:-runs}"
WEB_DATA="${WEB_DATA:-web/public/data}"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export MPLCONFIGDIR="${MPLCONFIGDIR:-$(mktemp -d)}"

device_args=()
if [ -n "$DEVICE" ]; then
  device_args=(--device "$DEVICE")
fi

log() {
  printf '%s checkpoint-4: %s\n' "$(date -u +%H:%M:%S)" "$*"
}

# Prints the run's completed generation, or -1 without a state.json. Exit 0 if it is at the
# target or finished, 1 otherwise.
run_done() {
  uv run python - "$1/state.json" "$2" <<'PY'
import json
import sys
from pathlib import Path

path, target = Path(sys.argv[1]), int(sys.argv[2])
if not path.exists():
    print(-1)
    sys.exit(1)
state = json.loads(path.read_text(encoding="utf-8"))
print(state["generation"])
sys.exit(0 if state["generation"] >= target or state["finished"] else 1)
PY
}

evolve() {
  local city="$1" seed="$2" run_dir="$3" generations="$4" t0=$SECONDS
  log "$city seed $seed: evolve to $generations generations (population $POPULATION, device ${DEVICE:-default}) in $run_dir"
  uv run metro evolve --city "$city" --seed "$seed" --population "$POPULATION" \
    --generations "$generations" --workers "$WORKERS" --run-dir "$run_dir" "${device_args[@]}"
  log "$city seed $seed: evolve took $((SECONDS - t0)) s"
}

for city in $CITIES; do
  log "=== $city ==="
  first_seed="${SEEDS%% *}"
  pilot_dir="$RUNS/$city/gpu-seed-$first_seed"

  # Pilot: the champion's fitness must fall between generation 1 and PILOT_GENERATIONS.
  if gen="$(run_done "$pilot_dir" "$PILOT_GENERATIONS")"; then
    log "$city pilot: already done (generation $gen)"
  else
    evolve "$city" "$first_seed" "$pilot_dir" "$PILOT_GENERATIONS"
  fi
  uv run python - "$pilot_dir/history.jsonl" "$PILOT_GENERATIONS" "$city" <<'PY'
import json
import sys

path, last_gen, city = sys.argv[1], int(sys.argv[2]), sys.argv[3]
rows = {}
with open(path, encoding="utf-8") as f:
    for line in f:
        if line.strip():
            row = json.loads(line)
            rows[int(row["generation"])] = float(row["champion_fitness"])
if 1 not in rows or last_gen not in rows:
    sys.exit(f"{city} pilot: history lacks generation 1 or {last_gen}")
first, last = rows[1], rows[last_gen]
print(f"{city} pilot: champion fitness {first:.4f} at generation 1, {last:.4f} at {last_gen}")
if not last < first:
    sys.exit(f"{city} pilot: champion fitness did not fall between generation 1 and {last_gen}")
PY

  run_dirs=()
  for seed in $SEEDS; do
    run_dir="$RUNS/$city/gpu-seed-$seed"
    run_dirs+=("$run_dir")
    if gen="$(run_done "$run_dir" "$GENERATIONS")"; then
      log "$city seed $seed: already at generation $gen"
    else
      evolve "$city" "$seed" "$run_dir" "$GENERATIONS"
    fi
    if [ "$run_dir/comparison.json" -nt "$run_dir/state.json" ]; then
      log "$city seed $seed: comparison is up to date"
    else
      t0=$SECONDS
      log "$city seed $seed: compare and draw the maps (CPU full evaluation)"
      uv run --with matplotlib python -m metro.compare --city "$city" --run-dir "$run_dir" \
        --workers "$WORKERS"
      log "$city seed $seed: compare took $((SECONDS - t0)) s"
    fi
  done

  # Spread over all seeds; the published champion is the best seed by CPU full evaluation.
  # seeds.json is replaced only when it changes, so its time stamp says when the result changed.
  seeds_json="$RUNS/$city/seeds.json"
  best="$(uv run python -m metro.seeds --city "$city" --out "$seeds_json.new" "${run_dirs[@]}")"
  if [ -f "$seeds_json" ] && cmp -s "$seeds_json.new" "$seeds_json"; then
    rm "$seeds_json.new"
  else
    mv "$seeds_json.new" "$seeds_json"
  fi
  log "$city: published champion from $best"

  out="$WEB_DATA/$city"
  if [ "$out/summary.json" -nt "$seeds_json" ]; then
    log "$city: website data is up to date"
  else
    t0=$SECONDS
    log "$city: export the website data to $out"
    uv run metro export --city "$city" --run-dir "$best" --out "$out" --seeds "$seeds_json"
    log "$city: export took $((SECONDS - t0)) s"
  fi
done

log "done: $CITIES"
