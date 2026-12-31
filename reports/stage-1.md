# Stage 1 report: simulator (Checkpoint 1)

Regenerate the numbers and the map with:

    uv run --with matplotlib python scripts/stage1_report.py

matplotlib is not a project dependency; `--with` adds it for that run only. The script runs the
test command below, reads `data/munich/` and `runs/`, runs one full baseline evaluation (about
7 minutes) for the road flows, and writes `reports/stage-1-numbers.json` (every figure below) and
`reports/stage-1-network.png`. It caches the baseline flows in `/tmp` (`--cache-dir` to change);
in this sandbox `/tmp` is cleared between commands, so the cache did not survive.

Street names in the congestion table are not in the snapshot. They come from a manual
OpenStreetMap Nominatim reverse lookup of each stretch's midpoint (see section 6).

## 1. Open issues

From STATUS.md, copied in full:

- 1 [minor] task 1: pyproject.toml uses PROGRESS.md as the package readme; drop the readme field or point it at a real README
- 2 [minor] task 2.2: pyproject.toml now excludes tests/reference/ from mypy: it failed there (tntp not importable, strict error at tntp.py:53), so reference tests are not type-checked
- 3 [minor] task 2.2: DECISIONS.md D3 heading says 'stage 1, task 5' but the work is task 2.2
- 4 [minor] task 3.1: fetch.py rewrites manifest.json after each file with only the files done so far, so a failure partway through a rerun drops later entries and forces their redownload
- 5 [minor] task 3.1: DECISIONS.md D4-D10 are labelled 'stage 3'; task 3.1 belongs to stage 1
- 10 [minor] task 5.2: zone_times takes about 103 ms on 1000 zones (builder measurement), leaving under 50 ms of the 150 ms fast-evaluation target for the rest; check timing when evaluate.py is built
- 12 [minor] task 6: 1847 zone pairs (58 of 375169 peak trips) have no road route in the snapshot network, so car gets zero share for them
- 13 [minor] task 6: One full evaluation takes 300-400 s (baseline 329-395 s, against 388 s before the warm start), so the 20-network agreement test takes about 27 min
- 14 [minor] task 6: Fast-evaluation timing depends on machine load: max per network 74 ms in the builder run, 160.6 ms (over the 150 ms limit) in a gate run while other projects held load average about 26 on 24 cores; not yet measured on a GitHub runner

New findings from this report (details in the sections below):

- N1 [major] **Mode shares are far from Munich's measured split.** With the real network the model gives car 61.9%, rail 6.2%, cycle 28.2% and walk 3.7%. The SrV 2023 survey for the city of Munich gives car 24%, public transport 22%, cycle 21% and walk 33% (Landeshauptstadt München, Mobilitätsreferat, 2025, as cited in [de.wikipedia.org/wiki/Modal_Split](https://de.wikipedia.org/wiki/Modal_Split)). The comparison is not like for like: the model counts only peak-hour trips between zones (the diagonal is zero, so short trips within a zone are dropped), and the study area includes suburbs. Still, car is about 2.6 times the survey value and rail about one third of it. That gap is too large to explain by those differences alone. The cause is likely in the mode-choice parameters (car constant 10 min, theta 0.1, 1200 m access limit) or in rail times. Evolution will optimise against this model, so the gap matters for stage 2.
- N2 [major] **The S-Bahn alone carries only 2.0% of trips** in the baseline, although the study area has 66 S-Bahn stations on 9 lines. One possible cause is that each S line runs every 20 min (`sbahn_headway_min`) while the shared central tunnel has a much shorter combined headway. I have not checked how `rail.py` treats lines that share a track.
- N3 [major] **Road capacity looks too low on main roads.** All ten most congested stretches are 1-lane secondary roads (800 veh/h) or tertiary roads (600 veh/h) with volume/capacity between 2.99 and 3.67. They include Landsberger Straße, Arnulfstraße and Einsteinstraße, which are multi-lane arterials in reality. Of 11,328 road links, 1,952 (17.2%) are over capacity and 198 are over twice capacity. It looks as if the 1-lane default in `config/munich.yaml` is used wherever OSM has no `lanes` tag. This inflates car times and congestion.
- N4 [minor] **Possible boundary effect:** 3 of the top ten stretches are on Landshuter Straße in Unterschleißheim (around lat 48.275-48.281), within about 1-2 km of the study area's northern edge (lat 48.29). Traffic from the northern edge zones may be squeezed onto one road there. The zone connectors at the boundary should be checked.
- N5 [minor] **Mean travel time goes up with the U-Bahn** (17.45 min baseline, 17.87 min real), while fitness, the mean perceived time, goes down (18.45 to 17.73 min). This follows from the car constant of 10 min against 0 for rail: travellers switch to rail even when it is slower in minutes. It is not a bug, but "mean travel time" must not be used as a headline figure.
- N6 [minor] **Fast evaluation captures only about two thirds of the real network's gain.** The full evaluation gain is 0.728 min (18.455 to 17.727) and the fast gain is 0.488 min (to 17.967), so the fast result is off by 0.240 min. The ranking still agrees (rho 0.976), but stage 2 results should be reported with full evaluation.
- N7 [minor] **Issue 13 understates full-evaluation time.** On an almost idle 8-core machine (load average 0.8-1.7), one baseline full run took 424-425 s, and `runs/evaluation.json` records 431 s. These are above the 300-400 s in issue 13.

## 2. Test results

Command (from the brief; `tests/reference/test_genome.py` excluded because it is in progress):

    uv run pytest -q tests/test_snapshot.py tests/test_demand.py tests/test_rail.py tests/test_roads.py tests/test_validate.py tests/test_fetch.py tests/test_setup.py tests/reference/test_rail_cost.py tests/reference/test_roads.py

Result: **132 passed, 0 failed, 0 skipped** (1.1 s).

**Slow 20-network agreement test** (`METRO_SLOW=1 pytest tests/test_evaluate.py -k agree`), run on GitHub Actions ubuntu-latest (4 cores, Intel Xeon 6975P-C), run 52974593892: **1 passed** in 3200.8 s. Results in `runs/agreement.json`:

| Check | Result | Limit | Outcome |
|---|---|---|---|
| Spearman rho, fast vs full fitness, 20 networks | 0.976 | at least 0.9 | passed |
| Fast timing, slowest network median | 90.8 ms | at most 150 ms | passed |
| Largest fast minus full fitness difference | 0.240 min (real network) | none | n/a |

## 3. City snapshot

| Item | Value |
|---|---|
| Zones (H3 res 8) | 945, of which 17 have zero population |
| **Population total** | **1,875,846** (largest zone 7,381) |
| Peak-hour trips | 375,169 (0.20 per resident; attraction is scaled to the same total) |
| Candidate station sites (H3 res 9) | 7,034 |
| Road network | 6,682 road nodes, 16,998 links (11,328 road links, the rest are zone connectors) |
| Zone extent | lon 11.354-11.741, lat 48.058-48.291 |

The population is plausible. The city of Munich has about 1.5 million people, and the study area
(bounding box 48.06-48.29 N, 11.36-11.74 E, from `manifest.json`) also covers suburbs such as
Unterschleißheim and Garching.

## 4. Rail network found

| | U-Bahn | S-Bahn |
|---|---|---|
| **Lines** | **8** (U1-U8) | 9 (S1-S8, S20) |
| **Stations** | **96** (96 distinct names) | 66 inside the study area |
| Stations on both U and S | 11 | 11 |

rail.json holds 151 stations in total. No edge uses the straight-line fallback.

| Line | Stations | Track km | | Line | Stations | Track km |
|---|---|---|---|---|---|---|
| U1 | 15 | 12.2 | | S1 | 17 | 28.5 |
| U2 | 27 | 24.4 | | S2 | 21 | 38.2 |
| U3 | 25 | 21.2 | | S3 | 19 | 27.1 |
| U4 | 13 | 9.3 | | S4 | 18 | 25.3 |
| U5 | 18 | 15.5 | | S5 | 22 | 30.4 |
| U6 | 26 | 27.4 | | S6 | 22 | 33.2 |
| U7 | 19 | 16.6 | | S7 | 8 | 10.5 |
| U8 | 19 | 15.8 | | S8 | 22 | 34.1 |
| | | | | S20 | 8 | 16.7 |

The U-Bahn counts match the real system: 8 lines and 96 stations, inside the expected 96-100.
S-Bahn lines are cut at the study area edge, so their station counts are lower than the full
lines. Snapped to candidates, the real U-Bahn costs 151.9 (budget units) with 96 stations,
135.9 line-km and 90.3 km of unique track (`runs/evaluation.json`, straight lines between
candidates).

**Snapping distance**, from each real U-Bahn station to its candidate, computed in EPSG:25832 metres:

| n | Median | 95th percentile | Max | Mean |
|---|---|---|---|---|
| 96 | 133.7 m | 175.0 m | 187.0 m (Moosach) | 125.6 m |

The computed distances match the `shift_m` values in rail.json to within 0.92 m. No two stations
snap to the same candidate, so no line loses a stop. The largest shifts are Moosach (187 m),
Kieferngarten (185 m), Hasenbergl (183 m), Freimann (178 m) and Partnachplatz (175 m). A maximum
under 200 m fits the size of H3 resolution 9 cells.

Map: `reports/stage-1-network.png`. It shows the U-Bahn in line colours (U7 and U8 dashed, since
they share track with other lines), all S-Bahn lines in light green, and grey zone points sized
by population.

## 5. Mode shares and fitness

Full evaluation (`runs/evaluation.json`):

| | Walk | Cycle | Car | Rail | Fitness (perceived min) | Mean time (min) | Iterations | Road gap |
|---|---|---|---|---|---|---|---|---|
| Baseline (S-Bahn only) | 3.9% | 30.3% | 63.8% | 2.0% | 18.455 | 17.447 | 4 | 9.3e-4 |
| Real network (S + U1-U8) | 3.7% | 28.2% | 61.9% | 6.2% | 17.727 | 17.873 | 4 | 9.4e-4 |
| SrV 2023, city of Munich (survey) | 33% | 21% | 24% | 22% (all public transport) | n/a | n/a | | |

The baseline matches the expected car 64% and rail 2%. The real network adds 4.2 points of rail
share. See N1, N2 and N5 for why these values look off.

My baseline rerun reproduced the recorded fitness (18.45457) and shares exactly.

For reference, the 14 random networks in the agreement test give full fitness between 18.426 and
18.455, almost no better than the baseline. The real network improves fitness by 0.728 min.

## 6. Ten most congested roads (baseline, no U-Bahn)

Source: link flows from `Evaluator.full([])`, compared with link capacity. Zone connectors are
excluded. The snapshot keeps no road names or OSM ids, so one road is split into many short
links. The script joins over-capacity links into stretches when they meet end to end with the
same class, direction and flow. Names and way ids come from a Nominatim reverse lookup of the
most congested link's midpoint. That lookup uses current OSM data, not the snapshot download,
and every result matched the snapshot's road class.

| # | Street (Nominatim) | OSM way | Area | Class, lanes | Capacity (veh/h) | Flow (veh/h) | V/C | Stretch length |
|---|---|---|---|---|---|---|---|---|
| 1 | Radlkoferstraße | 266415540 | Sendling | secondary, 1 | 800 | 2,935 | 3.67 | 357 m |
| 2 | Einsteinstraße | 312644222 | Haidhausen | secondary, 1 | 800 | 2,895 | 3.62 | 242 m |
| 3 | Landshuter Straße | 441853971 | Unterschleißheim | secondary, 1 | 800 | 2,879 | 3.60 | 93 m |
| 4 | Landsberger Straße | 71824375 | Schwanthalerhöhe | secondary, 1 | 800 | 2,821 | 3.53 | 333 m |
| 5 | Landshuter Straße | 681055744 | Unterschleißheim | secondary, 1 | 800 | 2,602 | 3.25 | 693 m |
| 6 | Landshuter Straße | 1283284709 | Unterschleißheim | secondary, 1 | 800 | 2,578 | 3.22 | 216 m |
| 7 | Arnulfstraße | 490504562 | Ludwigsvorstadt | tertiary, 1 | 600 | 1,913 | 3.19 | 566 m |
| 8 | Hohenzollernstraße | 37666060 | Schwabing-West | tertiary, 1 | 600 | 1,888 | 3.15 | 125 m |
| 9 | Hohenzollernstraße | 486767217 | Schwabing-West | tertiary, 1 | 600 | 1,827 | 3.04 | 12 m |
| 10 | Von-der-Tann-Straße | 149929927 | Maxvorstadt | secondary, 1 | 800 | 2,390 | 2.99 | 90 m |

The ten stretches lie on 7 distinct streets. Link ids and midpoint coordinates are in
`reports/stage-1-numbers.json` under `congestion.top10_roads`.

Across the whole network, 1,952 of 11,328 road links are over capacity, 198 are over twice
capacity, and 689 carry no traffic. See N3 and N4.

## 7. Evaluation times

| Measurement | Value | Source |
|---|---|---|
| Full evaluation, baseline | 431.0 s | runs/evaluation.json (two runs in parallel processes) |
| Full evaluation, real network | 383.2 s | runs/evaluation.json (same parallel run) |
| Full evaluation, baseline, single run | 424.4 s and 425.2 s | this report's script, 8 cores, load average 0.8-1.7 |
| Fast evaluation, median of 5 runs | baseline 65.1 ms, real 73.0 ms | runs/evaluation.json |
| Fast evaluation, per-network medians, 20 networks | min 73.5 ms, median 80.0 ms, max 90.8 ms | runs/agreement.json (GitHub runner, one BLAS thread) |
| Study.load (snapshot, rail, demand) | 0.50 s | this report's script |

Every full run in the agreement test needed 4 mode-choice iterations. The fast timing limit is
150 ms. It was met in runs/evaluation.json and on the GitHub runner (max 90.8 ms). An earlier run on a loaded machine reached 160.6 ms (issue 14).

The baseline full evaluation ran twice instead of once, because `/tmp` was cleared between
commands and the cached flows were lost. Both runs gave the same fitness.
