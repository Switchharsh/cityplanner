# Decisions

Numbered D1, D2, ... Numbers are never reused.

## D1. Python build and dependency setup (stage 1, task 1)

- Build backend is hatchling, because it handles the `src` layout with no extra config.
- Dev tools live in a `dependency-groups` entry named `dev`, which `uv sync` installs by default.

## D2. Web viewer tooling (stage 1, task 1)

- Vite with vanilla TypeScript, no UI framework, because the viewer is not built yet.
- ESLint flat config with `typescript-eslint` recommended rules, no type-aware linting.

## D3. Numerical stack for roads (stage 1, task 5)

- numpy and scipy are the only numeric dependencies. Shortest paths use `scipy.sparse.csgraph.dijkstra`, one tree per origin in one call.
- User equilibrium uses a conjugate-type Frank-Wolfe with an exact line search on [0, 1]. The target is a convex combination of the all-or-nothing point and the previous target, weighted so the direction is conjugate to the previous one under the diagonal link Hessian. Convex combinations keep every origin-destination path flow feasible. Plain Frank-Wolfe is used when conjugacy gives no weight in [0, 1] or no descent. Bi-conjugate FW is not implemented.
- Parallel links: the cheapest link of each node pair carries the flow. Zero-time links are routed with a time floor of 1e-12.

## D4. HTTP client for downloads (stage 3, task 3.1)

- `urllib` from the standard library, so no new runtime dependency and `uv.lock` is unchanged. The fetch needs only GET and POST with a retry loop.

## D5. Study box enlarged to the north and east (stage 3, task 3.1)

- `config/munich.yaml` `study_area` changed from north 48.25 to 48.29 and east 11.73 to 11.74. The first run stopped at the subway check: the 100 U-Bahn stations needed north 48.2827 and east 11.7303 with the 2 km margin. South 48.06 and west 11.36 already held. Values are rounded up to 0.01°.

## D6. Station query box (stage 3, task 3.1)

- Only the stations query uses a wider box: the study box grown by 0.2° on every side. It exists so the subway check can see stations outside the study box. Other queries use the study box.

## D7. Cache rules and manifest scope (stage 3, task 3.1)

- A cached file is reused only if its SHA-256, source URL and Overpass query all match the manifest. A different Kontur release has a different file name, so old files stay on disk but drop out of the manifest.

## D8. Retries and failures (stage 3, task 3.1)

- Four attempts with waits of 10, 20 and 40 s on HTTP 429, HTTP 5xx and network errors. Other HTTP errors fail at once.
- Bad content is never retried: non-JSON, no elements, an Overpass `remark` containing error/timeout/timed out, or a Kontur file whose gunzipped start is not the SQLite header.

## D9. OSM selectors (stage 3, task 3.1)

- U-Bahn: `route=subway` relations, refs U1 to U8 found. S-Bahn: `route=train` relations with ref `S<n>`, refs S1 to S8 and S20 found (Munich S-Bahn is tagged `route=train`, not `light_rail`).
- Stops: `railway` station, halt or stop with `station` subway or light_rail, or with `network` matching MVV, S-Bahn or U-Bahn. Subway stations are the nodes tagged `station=subway`: 100 found.
- Land use: commercial, retail and industrial landuse, plus `natural=water` and `waterway=riverbank`, as ways and multipolygon relations.

## D10. Kontur source (stage 3, task 3.1)

- HDX package `kontur-population-germany` (verified id, licence `cc-by`, CC BY 4.0). The download is the `.gpkg.gz` resource with the newest `last_modified`: `kontur_population_DE_20261201.gpkg.gz`, 26,683,529 bytes. Raw files live in `data/raw/munich/`, which is git-ignored, so the file is not committed.

## D11. Zones and population (stage 3, task 3.2)

- Zones are H3 resolution-8 cells whose centre lies in the study box and that hold population or attraction. Cells are found by a neighbour walk, so the box needs no polyfill.
- Kontur hexagons count only when their centroid lies in the box. Each is assigned to the resolution-8 cell holding its centroid. A cell reached this way outside the box is still a zone, so totals are conserved: 1,875,846 residents in 945 zones, equal to the in-box Kontur total.
- Kontur population is read from the GeoPackage (the file is gunzipped to a temporary directory and removed afterwards). Its CRS comes from `gpkg_spatial_ref_sys`.

## D12. Attraction weights (stage 3, task 3.2)

- Weights are in config key `attraction_weights` (status: assumption): office 1, shop 1, school 1, university 5, hospital 5 per feature, and 0.1 per hectare of commercial, retail or industrial land. The weights are not sourced. They are the weakest input and should be named as such on the Method page.
- Point features use the node, or the way centre. Land area is split by intersection with each resolution-8 cell.
- Raw attraction is scaled so its total equals productions, `trips_per_resident_peak_hour` times residents: 375,169.2 each.

## D13. Candidates and water (stage 3, task 3.2)

- Candidates are resolution-9 cells whose centre lies in the box. A cell is excluded when more than 50% of it is water (`natural=water` or `waterway=riverbank`). That excludes 64 of 7,098 cells, leaving 7,034.
- Candidate edges join H3 neighbours (`grid_disk` of 1), each pair once: 20,675 edges.

## D14. Road classes, speeds and direction (stage 3, task 3.2)

- Class defaults are in config key `road_classes` (status: assumption). Each class gives speed (km/h), lanes and capacity per lane (vehicles per hour, per direction). Links use the `*_link` entries. Connector speed is 30 km/h with capacity 100,000 vehicles per hour per link, so connectors add no congestion.
- `maxspeed` is read when it is a number in km/h or in mph. Other values, such as `DE:urban`, use the class default. `lanes` is read when it is a single integer.
- Lanes are per direction. On a two-way way, OSM `lanes` is the total for both directions, so each direction takes `lanes:forward` or `lanes:backward` when present, else floor(lanes / 2), minimum 1. An odd total drops the extra middle lane, so 3 gives 1 lane each way. A one-way way uses `lanes` for its direction. A two-way way with no `lanes` tag uses the class default for each direction. The earlier rule gave each direction the full `lanes` value, which roughly doubled capacity on two-way ways.
- `oneway=yes`/`1`/`true` is forward, `-1` is reverse, and `no`/`0`/`false` is both ways. Motorway, motorway_link and roundabout are one-way when the tag is absent.
- Units for `metro.roads.Network`: length in metres, free-flow time in minutes, capacity in vehicles per hour, b = 0.15 and power = 4 (`bpr_b` and `bpr_power` in config).

## D15. Merging degree-two nodes (stage 3, task 3.2)

- A node merges only when it has exactly two neighbours and each incoming link pairs with an outgoing link to the other neighbour, with the same class, speed, lanes and capacity. Mismatched links stay separate. The merged link keeps the coordinates in order, so its length is the sum of its parts.
- Result: 6,682 road nodes and 11,328 links, of which 97.1% of road nodes lie in the largest strongly connected component. These counts follow the per-direction lanes rule in D14. The earlier counts, 6,726 nodes and 11,416 links, came from the lanes rule that D14 replaces.

## D16. Zone connectors (stage 3, task 3.2)

- Each zone links to its three nearest road nodes by straight line from the zone centre. Links run both ways. Zone nodes are numbered after the road nodes. This gives 5,670 connector links.

## D17. Rail lines and stations (stage 3, task 3.2)

- Stations are relation members with role `stop*`, including `stop_entry_only` and `stop_exit_only`. Each variant's stops are taken in relation order. Names come from the node's `name` tag, or from the nearest named node in `osm_stops.json` within 50 m. Stops with the same name within 200 m are one station, with the smallest node id as its id.
- Edges join consecutive stops of each variant. Edges are the union over the variants of a line, each pair once. The track distance is the shortest path along the relation's own ways, in metres, and the path is stored for display. A straight-line fallback is counted and printed. It was used 0 times. A stop not on the ways is attached by straight line, which happened 0 times.
- Skipped stations. Some variants omit a stop that other variants of the same line serve, so their consecutive pair jumps over a station on the same track. An edge is dropped when its track path passes within 50 m of another station of that line. This drops 5 edges. Pasing to Hirschgarten on S3, S4, S6 and S8 is dropped, because Laim lies 18 m from its path. Aubing to Pasing (München-Pasing before the alias merge below) on S20 is dropped, because Leienfelsstraße lies 4 m from its path. The variants that omit the stop are S3 Mammendorf => Holzkirchen (relation 1792663), S4 Geltendorf => Ebersberg (1794891), S6 Tutzing => Ebersberg (1796136), S8 Herrsching => Flughafen München (1843976) and S20 Höllriegelskreuth => Grafrath (14052077). For every other edge, no other station of its line lies within 400 m of its path. The 50 m threshold therefore separates the cases with a wide margin. After the filter, no triangle remains on any S line.
- S7 has 8 stations in the box. Its two relations (1796424 and 1796425) each have 16 stops, and each stop has role `stop`. Eight of those stops lie south of the box edge at 48.06: Pullach (48.0589, about 120 m outside), Höllriegelskreuth, Buchenhain, Baierbrunn, Hohenschäftlarn, Ebenhausen-Schäftlarn, Icking and Wolfratshausen. The other eight, from München Hbf to Großhesselohe, are inside. No second S7 relation exists, and the parser matched both. The shortfall comes from the study box, not from a parsing bug.
- `line.stations` is sorted by node id, so it is not travel order. Adjacency is given by `edges` only, and each edge joins two station ids. Consumers that need the order of a line must walk `edges`.
- S-Bahn stations outside the box are dropped, and so are edges that touch them. That drops 84 stations. U-Bahn stations outside the box raise an error.
- Counts in the box after the skip filter, as stations and edges: S1 17/16, S2 21/20, S3 19/18, S4 18/17, S5 22/21, S6 22/21, S7 8/7, S8 22/21, S20 8/7.
- U-Bahn stations (96 unique) snap to the nearest candidate cell centre. The mean shift is 125.6 m and the maximum is 187.5 m. Stations stored as `candidate_id` and `shift_m` in rail.json.
- S-Bahn lines S1 to S8 and S20 are all present, with no duplicate edges or names within a line.
- Interchange aliases (`station_aliases` in `config/munich.yaml`) join stop names that OSM spells differently. "München Hauptbahnhof" joins 'München Hauptbahnhof (tief)' (S1 to S6, S8), 'München Hbf Gleis 27-36' (S7) and 'Hauptbahnhof' (U1, U2, U4, U5, U7, U8). "Pasing" joins 'Pasing' and 'München-Pasing' (S20). Each alias must name a stop on a line, else `SnapshotError` is raised. Every pair of stops in a group must lie within 500 m. A group with a U-Bahn stop keeps that stop's id and position, so the Hbf station is now id 2441182954 (was 237680533) and is named "München Hauptbahnhof". Stations fall from 154 to 151. Per-line counts and the U-Bahn snapping (96 stations, mean 125.6 m, maximum 187.5 m) are unchanged.
- Other S and U stops with different names under 600 m apart were checked and not merged, because they are separate stations: Obersendling (U3) to Siemenswerke (S7, S20) at 493 m, Karlsplatz (Stachus) to München Hauptbahnhof at 504 m, and Königsplatz (U2, U8) to Karlsplatz (Stachus) at 578 m. No two stations in rail.json share a name.
- No-through rule (road network, D17 is the record for it). Zone nodes, ids from `n_road_nodes` on in snapshot.json, may start or end a trip but never carry through traffic. `metro.roads.network_from_snapshot` sets this. `Snapshot.to_network` does not set it, so it still routes through zones.

## D18. Output files (stage 3, task 3.2)

- `data/munich/snapshot.json`, `rail.json` and `layers.geojson` (total 5.7 MB). Coordinates are WGS84, rounded to 5 decimals. Keys are sorted, so reruns are byte-identical. Water is simplified by 5 m. The manifest is not changed.
- Libraries: h3 4.5.1, pyproj and shapely, added with `uv add`. Their stubs are missing, so mypy ignores those modules through `[[tool.mypy.overrides]]` in `pyproject.toml`.

## D19. Walk offset and detour as config (stage 1, task 5.2)

- `station_offset_m` (350) and `walk_detour_factor` (1.3) are now parameters in `config/munich.yaml`, both `status: assumption`. `metro.rail.access_times` keeps the same values as defaults. `network_cost` raises an error when two lines give the same station pair different track lengths, instead of picking one.

## D20. Validation limits (stage 1, task 3.3)

- `metro validate` reads the 20 MB limit as 20,000,000 bytes, the stricter reading.
- The 2 km U-Bahn margin is measured to the bounding box of the study box's edges in EPSG:25832, which ignores their slight curve. The smallest margin is 2,992 m.

## D21. Demand detour factor as config (task 4)

- `demand_detour_factor` (1.3) is a separate parameter in `config/munich.yaml`, `status: assumption`. It is not `walk_detour_factor`, though both have the value 1.3. The demand model's straight-line distance is multiplied by it, and `target_mean_trip_km` (7.0) is measured on that detoured distance.

## D22. Demand solver choices (task 4)

- Attractions are rescaled so their total equals the total productions. The snapshot values are rounded, so they only match approximately.
- Balancing stops when every row total is within 1e-9 relative of its production. It raises an error after 5000 iterations.
- Beta is found by bisection to a mean distance within 1e-4 relative of the target, which is well inside the 2% acceptance band. Beta is bracketed by doubling from 1 per km, up to 1000 per km. Balancing fails at large beta (a synthetic test case failed from about 32 per km), and that failure is reported as "cannot be bracketed".
- Within-zone trips are zero. A zone with production needs a different zone with attraction, or the model raises an error.

## D23. Full evaluation loop (task 6)

- Mode choice and road assignment repeat until the trip-weighted share of every mode changes by less than `MODE_SHARE_TOL` (1e-3). The cap is `MAX_MODE_ITERATIONS` (100). Past the cap, `full` raises an error.
- Car demand is averaged over iterations by successive averages (`dbar += (new - dbar) / k`). Each iteration solves user equilibrium for the averaged demand to a relative gap of `ROAD_GAP_TARGET` (1e-3).
- Each equilibrium starts from `prev * (1 - 1/k) + all_or_nothing(new demand at prev times) / k`. This start is feasible for the averaged demand. It did not give a large speed-up: one full run still takes 300 to 400 s. Real runs converge in 4 iterations, with road gaps about 9.4e-4.

## D24. Fast evaluation and agreement set (task 6)

- `fast` keeps the car times of the baseline's full run (`frozen_car`). It rebuilds only rail times and mode shares, with no road assignment.
- The agreement test (`tests/test_evaluate.py`, seed 20260101) compares fast with full fitness on 20 networks: the baseline, the real network, 4 real subsets (1 to 7 of the 8 real lines) and 14 random networks. Each random network has 1 to 8 lines and stays within the real network's U-Bahn cost.
- Result: Spearman rho 0.976 (threshold 0.9). Fast median time per network is at most 90.8 ms (threshold 150 ms) on a 4-core GitHub runner with one BLAS thread (run 52974593892); 160.6 ms was seen once on a machine with load average about 26.

## D25. Other modelling choices in evaluate.py (task 6)

- The S-Bahn is part of every network, including the baseline. Candidates within `interchange_radius_m` of an S-Bahn station merge into it.
- Zone pairs with no road route get zero car share. There are 1847 such pairs with trips, carrying 58.4 of 375,169 peak trips. Their car time is inf, and `shares_and_perceived_time` gives an unavailable mode weight 0.

## D26. Evolution loop choices (task 8.2)

- Random generators: the whole initial population uses `default_rng([seed, 0])`, because `initial_population` takes one generator for its 10% greedy share. Child `i` of generation `g >= 1` uses `default_rng([seed, g, i])` for selection, crossover, mutation and any fresh random network.
- Ranking is a stable sort by `(fitness, genome_hash)`. Elites are the first `elites` of that order. A tournament draws `tournament` distinct members of the selection pool without replacement and takes the best ranked. A second parent is drawn only when crossover happens.
- The champion is first set at generation 1, from generations 0 and 1 together. After that it changes on any strict improvement, and each change writes `champions/gen-NNNNN.json`.
- Stagnation counts generations since the champion last improved by at least `finish_tol` relative to the champion fitness at the previous counted improvement. Smaller improvements still update the champion but do not reset the counter.
- Stagnation reset: when the counter after a generation equals `stagnation_reset`, the next generation leaves the worst `round(reset_fraction * population)` parents out of selection, and its last that many places are fresh `random_network`s. This keeps one fitness call per generation. Equality means one reset per stagnation period.
- `finished` is set when the counter reaches `finish_after`. With `finish_after = 5` and constant fitness the run stops at generation 6.
- Fitness is cached in memory by `genome_hash`. On resume the cache is rebuilt from the saved population only, so some networks may be evaluated again. That costs time but does not change results, as long as the fitness function is deterministic.
- `state.json` also stores the evolution settings, budget, line limit, the champion, the stagnation counter and its reference fitness. Resume refuses on any difference in these or in either hash. On resume, history lines past the saved generation (left by a crash between the history append and the state write) are dropped. State and champion files are written to a temp file and renamed. History is appended one line per generation.
- History lines contain `generation`, `champion_fitness`, `best_fitness`, `median_fitness`, `stagnation` and `reset`. They have no timings and no evaluation counts, so a resumed run's history equals an uninterrupted run's.

## D27. `metro evolve` pipeline (task 8.2)

- The baseline car times come from one full baseline run in the parent process. They are cached as `run_dir/baseline_car.npy`, with `baseline_car.json` holding the config and snapshot hashes. If the hashes differ, the baseline is recomputed. Workers load the frozen car times from that file.
- With `--population` below 160, elites keep the design share: `max(1, round(population * 8 / 160))`. Tournament size and the other settings stay at the design values.
- `pool.map` with chunksize `max(1, batch // (4 * workers))` returns results in input order.

## D28. Model calibration applied (P1-P3, owner approved)

- Diagnosis in `reports/model-calibration.md`. No code bug was found; N3 comes from car volume, not lane defaults.
- P1: rail uses common-lines waiting (design 4.3). Where several lines run between the same neighbouring stations, the wait is half the combined headway, 1/sum(1/h_i)/2, and the traveller boards the first train. Changing to a single line or another line set is a transfer. This also applies to shared U-Bahn sections, real or evolved.
- P2: `sbahn_headway_min` 20 -> 10, per IG S-Bahn München Takt10. An upper bound applied to all lines, not per line.
- P3: `car_peak_time_factor` 1.47 on the free-flow time of all non-connector road links, per TomTom Munich morning rush 20.4 km/h against about 30 km/h modelled. The area TomTom covers is uncertain.
- Agreement test after the change (GitHub run 52992797806): Spearman rho 0.923 (threshold 0.9, was 0.976), fast max 104.3 ms.
- Full results: baseline car 56.7%, rail 4.5%; real network car 54.5%, rail 9.7%. Fitness is not comparable with runs before this change.
- Known limits accepted by the owner: no bus or tram, no trips within a zone, roads tertiary and above only, the three-nearest-nodes connector rule. The remaining gap to the SrV 2023 mode split is accepted.

## D29. Comparison choices (task 9)

- Sensitivity uses fast evaluation. Theta, headway (U and S together) and transfer penalty keep car times frozen at the main baseline. Trips per resident and mean trip distance change the trip matrix, so each of those 4 cases runs its own full baseline and freezes those car times.
- The station cost case keeps the main fast fitness and recomputes both costs; the champion wins only if its fitness is lower and its cost is within the changed budget.
- Overlaps use candidate positions; track is straight segments between stops, each stop pair counted once. The champion is the newest `champions/gen-*.json`. Ties count as a loss; overlap equal to the 95th percentile does not count as "Rediscovered".

## D30. Website data format (task 10)

- The website team's schemas in `../metro-web` were not available. The owner asked for the format to be designed here: `web/schemas/` holds JSON Schema (draft 2020-12) for summary, networks, timeline, city and traffic. Every file has `schema_version` and `sample`.
- `jsonschema` is a dev dependency only. It is imported inside `metro.export.validate_dir`, which runs in tests, in CI and at the end of `metro export`.
- The snapshot has no park layer, so `city.geojson` lists `missing_layers: ["park"]`. Congested length counts directed links with volume over capacity, excluding connectors.
- Full results for the baseline, real network and champion are cached in `run_dir/full_results.npz`, keyed by hashes and lines.

## D31. Nightly evolution (task 11)

- Evolution stops at the first generation boundary after `max_minutes`, counted from the start of `metro evolve` (baseline included); no time is stored, so results do not depend on it.
- `config/run.yaml` names the one active run folder. A folder whose state has another config or snapshot hash is refused before the baseline runs, and stays in git, never resumed or exported.
- `evolve.yml` validates inputs with `metro validate` and results with `metro export`; if export fails nothing is committed. Scheduled runs need `gate.py ready 2`; manual runs with `commit: false` upload an artifact instead.
- `baseline_car.npy` (7.1 MB) is committed with the run folder so later runs skip the baseline.

## D32. Website (tasks 12 and 15)

- The website team's version in `../metro-web` was not available, so `scripts/import_web.py` was not used. The owner asked for the site to be built here.
- Data shape checks are hand-written in `web/src/validate.ts`, with no new runtime dependency; full JSON Schema validation stays in Python. maplibre-gl is the only runtime dependency (design stack); @playwright/test and @types/node are dev dependencies.
- The MapLibre style has no glyphs, sprites or tiles; labels are HTML. The timeline steps through frames, using networks.json for the champion frame and straight segments between stops for older frames.
- Playwright runs at 360x740 and 1280x800 (design section 11 names 390x844 and 1440x900; both pairs cover phone and desktop).

## D33. More cities (task 17)

- City keys live in `config/cities/<city>.yaml` (study area, projection, population range, Kontur source, rail filters, paths). Model parameters stay in `config/<city>.yaml`. `config/munich.yaml` is byte-identical, so the active Munich run still resumes.
- Munich is unchanged: the generated Overpass queries and Kontur URL equal `data/munich/manifest.json` (tests), fast fitness with frozen free-flow car times is bitwise identical before and after, and `metro validate` output is byte-identical.
- Study areas cover each city and hold every U-Bahn station with at least 2 km margin: Berlin 52.34/13.09/52.68/13.76 (EPSG:25833), Hamburg 53.39/9.73/53.74/10.33 (EPSG:25832). Population ranges: Berlin 3.0-5.0 M, Hamburg 1.5-3.0 M.
- `car_peak_time_factor` from TomTom 2025 morning rush: Berlin 30/19 = 1.58, Hamburg 30/20.3 = 1.48. All other Berlin and Hamburg parameters, including S-Bahn headway, are Munich's values, marked assumption.
- Rings close on their first station; a branched line becomes one service per branch over the shared trunk, each with the line's headway. This overstates trunk frequency. Berlin aliases for differently named stops are in `config/berlin.yaml`.
- Known data gap: the OSM U6 relations in Berlin list only 24 stops; Kurt-Schumacher-Platz to Alt-Tegel is missing.

## D34. GPU scoring (task 16)

- `src/metro/gpu.py` finds shortest paths per vehicle and per leg between stations by repeated min-plus squaring. It is the same model as the CPU search; only the order of additions differs.
- torch comes from default PyPI in the optional `gpu` group and is never installed by CI or the nightly run.
- GPU runs use their own folders (`runs/<city>/gpu-seed-N`) and are refused in the active nightly folder. `state.json` records any device other than cpu (a missing field means cpu), and a run refuses to resume on another device. Champions store the CPU fast fitness; a gap over 0.001 min raises an error.
- Verified only with torch on the CPU: largest difference from the CPU fast evaluation over 200 Munich networks is 7.1e-15 min. The cloud sandbox has no GPU (`nvidia-smi` not found), so the CUDA path is untested and the task 16.3 timing (at least 3 times faster at population 2,000) is not measured.

## D35. City switch and batch run (task 18)

- Website data per city in `web/public/data/<city>/`, Munich included. `cities.json` is written by `metro export` and validated against `cities.schema.json`. The site loads only the chosen city (`?city=`).
- `scripts/checkpoint-4.sh`: batch runs go to `runs/<city>/gpu-seed-N`; the pilot is seed 1's first 20 generations. The published champion is the seed with the lowest CPU full fitness in `comparison.json` (ties go to the lower seed). `runs/<city>/seeds.json` holds min, median and max and the overlap per seed; `summary.seeds` is optional.
- Berlin and Hamburg website tests use made-up fixtures marked `sample: true`; no real pilot results for them exist yet.

## D36. GitHub Pages (owner request)

- The site's base path comes from `BASE_PATH` at build time: `/` for Cloudflare Pages, `/cityplanner/` for GitHub Pages via `.github/workflows/pages.yml`. All runtime URLs are built from `import.meta.env.BASE_URL` (`web/src/paths.ts`). CI runs the e2e suite at both bases.

## D37. Delhi and New York (owner request)

- Delhi: box 28.31/76.89/28.77/77.57, EPSG:32643. U = Delhi Metro lines 1-9 and Airport Express, Noida Aqua Line, Rapid Metro Gurgaon. S = RRTS (Namo Bharat) only, because suburban EMU trains in OSM are single-train relations without refs.
- New York: box 40.49/-74.28/40.93/-73.72, EPSG:32618. U = 23 NYC Subway services, without late-night, evening, weekend and express variants. S = the LIRR, Metro-North, NJ Transit, PATH and Staten Island Railway lines whose OSM relations form usable lines in the box. NYC uses `road_simplify_m` 5 (display geometry only, for the 20 MB limit) and `line_station_merge_m` 400.
- All model parameters are Munich's values marked assumption, except `car_peak_time_factor` from the TomTom 2025 morning rush (New Delhi 1.30, New York 1.82). The four-mode model (walk, cycle, car, rail) is a poor fit for Delhi, where two-wheelers, buses and auto-rickshaws carry much of the traffic.
- Fast evaluation takes 0.7-0.8 s (New York) and 2.2-2.3 s (Delhi) per network, against the 150 ms target, because of the zone count. Evolution there is impractical until a coarser zone grid per city is added.

## D38. Chance level fills the budget (stage 2 issue S1; changes D29)

- Each of the 200 chance networks (seed 20240) starts as `genome.random_network` on the real budget and line limit, then grows with `add_line` (or `extend_end` at the line limit) and `repair`, keeping a step only if it raises the cost, until it uses at least 90% of the budget. A network that has not got there after 400 steps is redrawn; compare raises an error after 5 x n redraws.
- Before this change chance networks used a median of 46% of the budget against the champion's 99.9%, which made the chance overlap too low (real stations matched: median 27%, 95th percentile 46%). Now: 91% of the budget, median 43.8%, 95th percentile 56.3%. The champion's 66.7% is still above it.
- Compare reuses full results from `full_results.npz` when the config hash, snapshot hash and lines match.

## Later

- Nothing recorded yet.
