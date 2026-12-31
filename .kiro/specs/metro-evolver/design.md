# Design: Metro Evolver (Munich)

## 1. Overview

```mermaid
flowchart LR
  A[OSM + Kontur] --> B[Snapshot]
  B --> C[Demand]
  B --> D[Road simulator]
  C --> E[Evaluator]
  D --> E
  E <--> F[Evolution]
  F --> G[Result files]
  G --> H[Static website]
```

All heavy work happens in Python, locally or in GitHub Actions. The website is static and does no simulation.

**Stack**

- Python 3.12, NumPy, SciPy, Numba, h3 (version 4 API), Shapely, pyproj, pyogrio, PyYAML, pytest, Hypothesis
- TypeScript, Vite, MapLibre GL JS, Vitest, Playwright
- GitHub Actions for tests and nightly runs, Cloudflare Pages for hosting

Pin every dependency with a lock file. Add no other runtime dependency without recording why in `DECISIONS.md`.

## 2. Repository layout

```
config/munich.yaml          all parameters and assumptions
data/raw/                   git-ignored downloads
data/munich/                committed snapshot + manifest.json
src/metro/
  fetch.py  snapshot.py     downloads, processing
  demand.py                 gravity model
  roads.py                  equilibrium assignment
  rail.py                   rail graph and travel times
  modes.py                  logit mode choice
  cost.py                   budget
  evaluate.py               fast and full evaluation
  genome.py  evolve.py      representation, operators, loop
  compare.py  export.py     comparison report, website data
  cli.py                    metro fetch|build|validate|evaluate|evolve|compare|export
runs/munich/seed-42/        state.json, history.jsonl, champions/
tests/                      reference/ holds the lead's reference tests
scripts/gate.py             work gate: limits, issues, approvals
status/gate.json            gate state, written only by gate.py
reports/                    checkpoint reports
web/                        Vite site, reads web/public/data/
.github/workflows/          ci.yml, evolve.yml
STATUS.md                   written by gate.py
PROGRESS.md  DECISIONS.md
```

## 3. Data

**Study area:** longitude 11.36 to 11.73, latitude 48.06 to 48.25. Adjust if this cuts off a U-Bahn terminus: the box must contain every U-Bahn station with a 2 km margin.

| Source | Used for | Licence |
|---|---|---|
| OpenStreetMap via Overpass | roads, rail, stations, land use, points of interest | ODbL |
| Kontur Population, Germany subset, from HDX | residents per hexagon | CC BY |
| TNTP Sioux Falls and Braess | tests only, downloaded and cached, not committed | research use, credit the source |

Do geometry in EPSG:25832 (metres). Export GeoJSON in WGS84.

**Zones.** H3 resolution-8 cells inside the area with residents or attraction. Expect several hundred.

**Candidates.** Resolution-9 cell centres inside the area, excluding cells mostly covered by water. Neighbour edges join adjacent candidates.

**Attraction.** Weighted sum of OSM features per zone: offices, shops, schools, universities, hospitals, and commercial, retail and industrial land area. Normalise so that attractions total the same as productions. This stands in for job counts and is the weakest input, so say so on the Method page.

**Roads.** Motorway to tertiary, including links. Merge degree-2 nodes. Read speed and lanes from tags, otherwise use the class defaults in config. Direction matters. Connect each zone to its three nearest nodes.

**Rail.** U-Bahn from OSM `route=subway` relations, S-Bahn from S-Bahn route relations. Merge both directions of a line into one. Remove duplicate platforms by station name and distance. Snap U-Bahn stations to the nearest candidate and report the mean and maximum shift.

## 4. Models

### 4.1 Demand

Productions are residents × `trips_per_resident_peak_hour`. Trips are

`T_ij = A_i · B_j · P_i · Q_j · exp(-beta · d_ij)`

with `d_ij` as straight-line distance × 1.3. Balance by iterative proportional fitting. Find `beta` by bisection against `target_mean_trip_km`. Exclude trips within a zone. Demand never depends on the rail network.

### 4.2 Roads

Link time: `t(v) = t0 · (1 + b · (v / c)^p)`. Use each link's own `b` and `p` on the test networks, and 0.15 and 4 for Munich.

Solve user equilibrium with bi-conjugate Frank-Wolfe, or conjugate Frank-Wolfe if simpler. Method of successive averages is acceptable only as a fallback inside the mode-choice loop.

- Relative gap = `(sum(v·t) - sum(y·t)) / sum(v·t)`, where `y` is the all-or-nothing flow.
- Beckmann objective = sum over links of the integral of `t` from 0 to `v`.

**Sioux Falls check.** Calculate the reference objective in the test from the published flow file, using the same function. With the repository's raw units it should be about 4,231,335. The TNTP site prints the same optimum as 42.3134, in units of 100,000.

For Munich, a relative gap of 1e-3 is enough.

### 4.3 Rail

Build a graph with one node per station and line, plus a street node per station.

- Boarding edge: half the headway, plus `boarding_penalty`
- Riding edge: track distance / speed, plus dwell time
- Alighting edge: zero
- Transfer: alight, then board, plus `transfer_penalty`
- Common lines: where several lines run between the same two neighbouring stations, a traveller may board whichever of them comes first, so the wait there is half the combined headway, 1 / sum(1 / headway_i) / 2 (one line: half its headway). Riding on as "any of these lines" continues while all of them serve the next hop; changing to a single line or another line set is a transfer.

Every U-Bahn line, real or evolved, gets the same speed, dwell and headway. The S-Bahn has its own values.

Zone to station: consider the four nearest stations within `max_access_m`. Use `sqrt(d² + 350²)` × 1.3 as the walking distance, so that a station at a hexagon's centre does not count as zero walk for everybody in it.

### 4.4 Mode choice

`share_m = exp(-theta · (time_m + constant_m)) / sum over modes`

Modes are walking, cycling, car and rail. Convert car trips to vehicles with `car_occupancy`.

### 4.5 Starting assumptions

Put these in `config/munich.yaml` with `status: assumption` until a source is added. They are reasonable starting points, not measured values.

| Parameter | Start | | Parameter | Start |
|---|---|---|---|---|
| trips_per_resident_peak_hour | 0.20 | | ubahn_speed_kmh (between stops) | 45 |
| target_mean_trip_km | 7.0 | | ubahn_dwell_s | 30 |
| theta (per minute) | 0.10 | | ubahn_headway_min | 5 |
| walk_kmh | 4.8 | | sbahn_speed_kmh | 60 |
| cycle_kmh | 15 | | sbahn_dwell_s | 40 |
| car_constant_min (parking, access) | 10 | | sbahn_headway_min | 10 (was 20, D28) |
| cycle_constant_min | 5 | | boarding_penalty_min | 1 |
| car_occupancy | 1.2 | | transfer_penalty_min | 4 |
| max_access_m (straight line) | 1200 | | min_station_spacing_m | 500 |

## 5. Fitness

For each trip, perceived time is the logit expected minimum:

`W_ij = -(1 / theta) · ln( sum over modes of exp(-theta · (time_m + constant_m)) )`

Fitness is the trip-weighted mean of `W_ij`, in minutes. Lower is better.

Do not use average trip time as fitness. Under a logit model, a new and useful option can raise the average when some people pick it despite it being slower. `W` never gets worse when an option is added at unchanged times. Report average trip time separately.

**Fast evaluation** uses car times frozen from the baseline's full evaluation. Target: at most 150 ms per network on one core of a GitHub runner.

**Full evaluation** loops mode choice and road assignment with averaging until shares settle. Use it for the baseline, the real network, the champion and published comparisons.

**Agreement test:** over 20 varied networks, the fast and full fitness rankings must have a Spearman correlation of at least 0.9. If they do not, stop and report it, because evolution would be chasing the wrong target.

## 6. Cost

`cost = 1.0 · unique_track_km + 0.5 · stations + 0.1 · line_km`

Units are arbitrary. `unique_track_km` counts shared track once, and `line_km` counts each line's full length. The budget is this formula applied to the snapped real network. The maximum number of lines is the number of real lines.

## 7. Evolution

**Genome.** A list of lines. Each line is an ordered list of at least 3 distinct candidate IDs. Successive stops are 500 m to 3 km apart.

**Initial population.** Lines between zones drawn in proportion to production plus attraction, with stops placed along the straight path. Add 10% greedy networks that link the highest-demand pairs. Never read the real U-Bahn here.

**Mutation**

- Extend or shorten a line at either end
- Insert, remove or move one stop
- Reroute the section between two stops
- Add, delete or split a line
- Join two lines that meet
- Move a stop onto a nearby stop of another line, to form a transfer

**Crossover.** Take a random subset of lines from each parent, or swap tails where two lines share a station.

**Repair.** Remove duplicate stops, enforce spacing, delete lines that are too short, and then remove the ending segment that loses the least covered population per unit of cost until the network fits the budget.

**Loop.** Population 160, tournament size 4, 8 elites, crossover rate 0.4. If there is no improvement for 200 generations, replace the worst 30% with new random networks. Evaluate in parallel processes, and cache fitness by a canonical genome hash.

**Determinism.** Derive a separate random generator for each `(seed, generation, individual)`. Never depend on worker completion order. Always sort before iterating over sets.

**State.** `state.json` holds a schema version, seed, configuration hash, snapshot hash, generation, population and fitness. Write to a temporary file and then rename. Refuse to resume if either hash differs.

**Isolation of the real network.** `genome.py` and `evolve.py` receive only a `CityInputs` object that has no U-Bahn field, plus the budget and line limit as numbers. A test asserts that they do not import or open the U-Bahn file.

## 8. Comparison

- **Station overlap:** share of real stations with an evolved station within 750 m, and the reverse.
- **Track overlap:** share of evolved track length within 500 m of real track.
- **Chance level:** the same figures for 200 random networks on the same budget, shown as median and 5th to 95th percentile.
- **Sensitivity:** vary theta, trips per resident, mean trip distance, headway, transfer penalty and the station cost by ±30%, one at a time. Report the share of cases in which the champion still beats the real network.

The headline is chosen by rule from these results. "Rediscovered" is allowed only if station overlap is above the 95th percentile of chance. "Beat" is allowed only if the champion wins in the main full evaluation and in at least 80% of the sensitivity cases, and the copy must say "in this simulation".

## 9. Website

**Data files:** `summary.json`, `networks.json` (baseline, real, champion), `timeline.json` (at most 60 champions), `city.geojson` (water, parks, simplified main roads), `traffic.json`. Validate them against JSON Schema in CI.

**Map.** Draw the city from `city.geojson`. Use no external tile server, API key or analytics.

**Main screen, phone first**

1. Headline sentence
2. Map filling most of the screen, with Real / Evolved / Both
3. Timeline with play, pause and generation number
4. Bottom sheet with the comparison figures and a road traffic toggle
5. Links to Method and source code

**Look.** A night city seen from above: deep blue-black land, faint roads, and glowing transit lines as the only saturated colour. Real network in warm white, evolved lines in up to 8 distinct colours. In Both, draw the real network dashed so that colour is never the only cue. Text contrast at least 4.5:1. No gradient hero, card grid or emoji.

## 10. Automation

`ci.yml`: lint, type checks, Python tests (including `scripts/test_gate.py`), web tests and build on every push to `main` and every pull request.

`evolve.yml`:

- Nightly schedule at an off-peak minute, plus manual start
- `permissions: contents: write` and one concurrency group, without cancelling a running job
- `timeout-minutes: 120`, with evolution stopping itself after 60 minutes at a generation boundary
- Evolve, validate, export, and then commit `runs/` and `web/public/data/` with a fixed message. Run `git pull --rebase` before pushing, because `gate.py run` pushes to `main` too
- Exit early when the state says finished
- Scheduled runs first run `python scripts/gate.py ready 2` and end without evolving if it fails. Manual runs skip this check but do not commit results until it passes
- The configuration names one active run folder. A replaced run stays in git for reference and is never resumed or exported

Connect Cloudflare Pages only after `python scripts/gate.py ready 3` passes. It then watches the repository and rebuilds after each commit. Build command `npm ci && npm run build` in `web/`, output `dist`.

## 11. Test plan

| Area | What proves it |
|---|---|
| Roads | Sioux Falls objective, Braess paradox, flow conservation |
| Demand | row and column totals, mean distance, no negative trips |
| Rail | hand-calculated five-station example with one transfer |
| Mode choice | shares sum to 1, adding a line at fixed car times never raises `W` |
| Cost | shared track counted once, hand-calculated example |
| Genome | after any operator plus repair, every network is valid (Hypothesis, 1,000 cases) |
| Evolution | same seed gives the same result, 10 + 10 generations equals 20 |
| Learning | on a toy city with one obvious corridor, evolution finds it and beats the random median |
| Website | Playwright at 390 × 844 and 1440 × 900: load, switch, timeline, missing data |

## 12. Known limits

State these on the Method page:

- Trips are estimated from residents and mapped places, not observed journeys.
- Buses and trams are missing for every network, which overstates the value of rail.
- Trains never fill up.
- Costs ignore geology, rivers, buildings and land.
- The real U-Bahn grew over decades around older constraints. The evolved one starts with a clean map and today's population, partly shaped by the real U-Bahn. That favours the evolved network on freedom and the real network on demand.

## 13. GPU and more cities (stage 4)

**Scoring.** `gpu.py` scores a whole population at once with PyTorch, as an optional dependency group. CI and the nightly run never install it.

- Pad each network's rail graph to the same size and find all shortest times by repeated min-plus squaring, in batches that fit in GPU memory
- Combine with access times, the frozen car times and the logit formula as batched tensor operations
- Mutation, crossover, repair and full evaluation stay on the CPU

**The CPU result is the true one.** Every champion is scored again with the CPU fast evaluation before it is saved, and all published figures come from the CPU full evaluation.

**Agreement test.** Over 200 varied networks, GPU and CPU fitness differ by at most 0.001 minutes. Include networks with no rail path between some zones, a single line and the maximum number of lines.

**Determinism.** The same seed must repeat on the same device. It need not match between CPU and GPU. `state.json` records the device, and a run refuses to resume on another. GPU runs use their own run folders and never replace the nightly Munich run.

**Cities.** Berlin and Hamburg, because the Kontur Germany file and the U-Bahn and S-Bahn route types already cover them. Each city has its own budget from its own real U-Bahn. If one needs a different rule to work, record it in `DECISIONS.md` and state it on the Method page.

**Batch run.** `scripts/checkpoint-4.sh` runs a 20-generation pilot per city and exits with an error if fitness did not fall. It then evolves Munich, Berlin and Hamburg with 5 seeds each, population 2,000 and 300 generations, compares, draws the maps and exports the website data. It can be stopped and resumed. The published champion per city is the best seed by CPU full evaluation, and the spread over all seeds is shown beside it.
