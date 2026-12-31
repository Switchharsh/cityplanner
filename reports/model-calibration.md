# Model calibration: diagnosis of N1-N4 (stage 1 report)

This note explains the mode-share and congestion problems N1-N4 of `reports/stage-1.md`
and proposes parameter and model changes. It changes no code and no config. Every proposal
below needs a decision before `config/munich.yaml` or the model is changed.

The only target is plausibility against observed Munich travel data. Nothing here was chosen
to make an evolved network beat the real one, or to make the real one look good.

## How the numbers were made

- **Full** means `Evaluator.full` (mode choice and road assignment repeated until the shares
  settle). **Fast** means `Evaluator.fast` with car times frozen at the full baseline run of
  the current config. A fast result ignores the change in congestion that a parameter change
  causes, so it is only a first estimate. Where both exist, both are given.
- One full baseline run (441 s on this machine) reproduced the shares in `runs/evaluation.json`
  (car 63.8%, rail 2.0%, cycle 30.3%, walk 3.9%; fitness 18.455). Its car times and link flows
  are saved in `status/logs/baseline_car.npy` and `status/logs/baseline_flows.npy`
  (gitignored).
- The scripts are in `status/logs/diag/` (gitignored, not committed). `exp.py` runs fast
  experiments on an in-memory copy of the config. It also holds `station_times_common`, the
  measurement-only common-lines variant used in proposal P1.
- OSM road tags were downloaded once more from Overpass on 2026-12-31 (OSM base timestamp
  2026-12-31T14:56Z, the same day as the snapshot download) for the same bounding box and
  highway classes as `fetch.py`. They are stored in `status/logs/osm_road_tags.json` and
  `osm_road_geom.json` (gitignored). The snapshot itself was not rebuilt.
- "Real" means the real U-Bahn (8 lines) plus the S-Bahn; "baseline" means the S-Bahn only.

## Bugs found

None in `modes.py`, `rail.py`, `roads.py`, the road parsing in `snapshot.py` or `evaluate.py`.
Everything checked does what its docstring and design.md sections 3-4 say:

- Access (`rail.access_times`): the four nearest stations, kept if within `max_access_m`
  straight line. Walk metres are `sqrt(d² + 350²) × 1.3` at 4.8 km/h, as in design 4.3.
- Boarding costs `headway/2 + boarding_penalty`. A transfer costs
  `headway_of_new_line/2 + boarding_penalty + transfer_penalty`, as in design 4.3.
- Each line has its own headway. Lines that share track are not combined (see N2). This
  follows the design, which only defines a per-line boarding edge. So it is a modelling
  limitation, not a bug.
- Rail in-vehicle times are plausible. Model times (no waits) are Pasing to Ostbahnhof
  17.1 min, Pasing to Marienplatz 12.4 min, Moosach to Fürstenried West (U3) 30.2 min, and
  Garching-Forschungszentrum to Klinikum Großhadern (U6) 47.3 min. The model's U-Bahn speed
  is 45 km/h with a 30 s dwell. On a 1 km stop spacing that gives about 33 km/h, close to the
  average U-Bahn travel speed of 34.8 km/h given by
  [muenchen.de](https://www.muenchen.de/verkehr/oeffentlicher-nahverkehr/u-bahn-muenchen-die-wichtigsten-infos).
- Lanes parsing (`snapshot.road_segments`): I recomputed the per-direction lanes from the
  freshly downloaded tags with the same rules. This covers two-way `lanes` divided by 2,
  `lanes:forward`/`lanes:backward`, and oneway `lanes` taken as the count for that direction.
  The recomputed value equals the snapshot's lanes on **11,209 of 11,209** road links that
  matched one way. The other 119 links had no unique match. Treating `lanes` as the total
  over both directions on two-way ways is what the OSM wiki defines. Oneway handling
  (`yes/true/1`, `-1`, implied for motorways and roundabouts) is also correct for the tags
  that occur here.

Since no bug was found, no code or tests were changed.

## N1 and N2: why car is 62-64% and rail 2-6%

**Mechanism.** On zone pairs that have any rail option, door-to-door rail takes about 3.5
times as long as car. With theta 0.1 the logit then gives rail only a small share, even
where rail exists.

| Trip-weighted, pairs with a rail option | Baseline (S only) | Real (U + S) |
|---|---|---|
| Rail time, door to door | 51.6 min | 47.2 min |
| of which access + egress walk | 25.0 min | 22.5 min |
| of which station to station (waits, penalties, ride) | 26.6 min | 24.8 min |
| of which waits, boarding and transfer penalties | | 13.3 min |
| Car time (congested, frozen) | 14.1 min | 13.5 min |
| Straight-line distance | 5.33 km | 5.24 km |
| Rail share on these pairs | 6.6% | 9.1% |
| Share of all trips that have a rail option | 31.0% | 70.8% |

Rail is never chosen for the other 29% (real) or 69% (baseline) of trips, because no station
is within 1200 m of one end. With the real network, 79.6% of residents live in a zone that
has a station within 1200 m. Within 3 km of Marienplatz the figure is 97% of zones; within
10 km it is 73%.

By distance band (real network, fast). The minutes and the rail share are trip-weighted over
pairs that have a rail option. The car share is over all pairs in the band.

| Straight km | Share of trips | Car min | Rail min | Cycle min | Rail share | Car share (all pairs) |
|---|---|---|---|---|---|---|
| 0-2 | 17.0% | 4.7 | 33.3 | 7.1 | 7.2% | 34% |
| 2-4 | 23.2% | 9.1 | 41.1 | 15.8 | 8.7% | 50% |
| 4-8 | 39.7% | 15.1 | 49.7 | 29.8 | 10.0% | 67% |
| 8-15 | 18.6% | 23.1 | 61.5 | 52.7 | 9.5% | 84% |

The causes, roughly in order of size:

1. **Car is too fast for a peak hour.** The model's car takes 13.5 min for 5.24 km straight
   line. At the demand model's detour factor of 1.3 that is about 6.8 km of road, so about
   30 km/h. On 8-15 km trips it is about 37 km/h. The TomTom Traffic Index for Munich gives
   20.4 km/h average speed in the morning rush hour (2025; 29 min 25 s per 10 km;
   [tomtom.com/traffic-index/city/munich](https://tomtom.com/traffic-index/city/munich)).
   I am not sure whether that figure is for the "city" or the "metro" area setting on that
   page, and TomTom measures GPS trips on all streets. The model's free-flow speed is the
   posted `maxspeed` with no delay at junctions or signals. The BPR function only adds delay
   through volume/capacity, so the model has no signal delay at low volumes.
2. **Rail access and egress average 22.5 min per trip** (11.2 min per end). The 350 m offset
   is about right for an H3 res-8 hexagon (edge about 461 m). The RMS distance from a point
   in a regular hexagon to its centre is `sqrt(5/12) × edge`, about 298 m. So the size of
   this term comes from zone centroids lying on average about 600 m from their best station,
   plus the 1.3 detour at 4.8 km/h. There is no bus, tram or bike access to stations.
3. **S-Bahn waits are 10 min per boarding and per transfer** (`sbahn_headway_min` 20, wait
   = headway/2). The nine S lines on the trunk are separate lines, each with its own 20-min
   headway, so a Pasing to Ostbahnhof trip waits 10 min plus 1 min boarding. In reality, up
   to 27 trains per hour and direction run between Pasing and Ostbahnhof in the peak hour,
   a wait of about 1-2 min
   ([S-Bahn München, Stammstrecke](https://www.s-bahn-muenchen.de/de/ueber-uns/stammstrecke)).
   This is the main reason for **N2**. Model Pasing to Ostbahnhof is 29.1 min, of which
   17.1 min is in the train.
4. **No bus or tram.** The 22% public-transport share in SrV 2023 includes bus and tram. In
   the model those trips can only go by car, cycle, walk or rail, and mostly go by car. I
   have no sourced split of Munich PT trips by bus/tram versus U/S-Bahn.
5. **The car constant is 10 min everywhere,** including the city centre. The zone with the
   most trips (48.1377 N, 11.5787 E, around Marienplatz) attracts 15,518 peak-hour trips,
   4.1% of all trips. In reality parking there is scarce. The value 10 is an unsourced
   assumption.

**Walk (3.7% versus 33% in SrV)** comes from the demand side, not from mode choice. Trips
within a zone are excluded, and `target_mean_trip_km` 7.0 leaves only 7.6% of trips under
1 km straight line. The comparison with SrV is not like for like (see stage-1 N1). For a
study area that includes suburbs, a closer benchmark for car is MiD 2023 for the whole MVV
area: car (MIV) 41% of trips, environmentally friendly modes (PT, bike, walk) 60%, 2.9 trips
per person per day
([München unterwegs, MiD 2023 results](https://muenchenunterwegs.de/news/studie-zur-mobilitaet-in-muenchen-und-im-mvv-gebiet)).
The MVV area is larger than the study area. So a plausible car share for the study area lies
between the city's 24% (SrV 2023) and the MVV area's 41%, before accounting for the missing
short trips, which would push the model's car share up.

**Cycle (28-30% versus 21%)** is already above the survey. When car gets worse in the
experiments below, most of the shifted trips go to cycle, not rail. Rail stays slow because
of access and waits, and the cycle share then rises to 37-49%. So `cycle_kmh` 15 with
`cycle_constant_min` 5 is probably too attractive. I have not found a source to set it by.

## N3: congestion on main roads

**The suspected cause is not confirmed.** OSM has a `lanes` (or `lanes:forward/backward`) tag
on 99% of primary ways (1,558 of 1,574), 95% of secondary ways (5,882 of 6,183) and 79% of
tertiary ways (2,681 of 3,399), and on all motorway and trunk ways. Only **91 of the 1,925
over-capacity road links** that matched an OSM way (4.7%) come from a way with no lanes tag.

The 1-lane links that are over capacity (1,141 matched) come from these tags:

| Tag on the OSM way | Over capacity | Not over capacity |
|---|---|---|
| two-way, `lanes=2` (1 per direction) | 423 | 1,760 |
| two-way, `lanes:forward` or `lanes:backward` = 1 | 353 | 875 |
| oneway, `lanes=1` | 272 | 1,064 |
| no lanes tag (class default 1) | 89 | 746 |
| two-way, `lanes=3` (floor to 1) | 4 | 11 |

Examples among the ten most congested stretches, from the live tags:

- Landsberger Straße near 48.1392 N, 11.5472 E: way 71824375, `oneway=yes`, `lanes=1`. The
  ways next to it have 2.
- Einsteinstraße near 48.1358 N, 11.6068 E: ways 166802700 and 312644222, `oneway=yes`,
  `lanes=1`.
- Radlkoferstraße near 48.1254 N, 11.5411 E: `lanes=5`, `lanes:forward=4`,
  `lanes:backward=1`. The congested direction is the 1-lane one.
- Landshuter Straße in Unterschleißheim: `lanes:forward=1`, `lanes:backward=3`, or a two-way
  `lanes=2`.

So 1 lane per direction is mostly what OSM says. Short 1-lane pieces, such as lane drops
before junctions or sections where turn lanes are mapped as separate ways, act as
bottlenecks in a link-based BPR model.

**The actual mechanism is too much car traffic on too few roads:**

- Car demand is 375,169 × 0.638 / 1.2, about 199,500 vehicles in the peak hour. That follows
  from the car share in N1.
- The road network has only motorway to tertiary classes (design 3). Residential and
  unclassified streets carry none of this traffic.
- Scaling the baseline flows (no re-assignment) shows how strongly congestion depends on car
  volume. At 1.0 times the flows, 17.2% of road links are over capacity and 198 are over
  twice capacity. At 0.75 times, 8.6% and 41. At 0.55 times, which corresponds to a car share
  near 35%, 2.5% and 1.
- `capacity_per_lane_vph` 800 for secondary roads is in the usual range for signalised urban
  lanes (saturation flow of about 1,800 veh/h times a green share of about 0.45). That is my
  own estimate, not a sourced Munich value.

Fixing N1 should mostly fix N3. No change to the road class defaults is proposed.

## N4: Landshuter Straße in Unterschleißheim

It is **not a boundary-connector effect** in the sense suspected. The traffic on the
congested links (link 8824, 2,879 veh/h, volume/capacity 3.6) goes **to** zone 23
(48.2830 N, 11.5654 E). That zone has 1,901 residents but attracts 5,460 peak-hour trips,
the seventh-largest attraction in the study area; it produces only 380. Of the vehicles on
the link, 84% start south of 48.26 N. The zone's three connectors all attach to nodes within
about 50 m of each other at one junction on Landshuter Straße (nodes 5918, 2298, 6058). One
connector carries 1,920 veh/h. So two things combine:

1. A large attraction, computed from POIs and commercial/industrial land use at 0.1 per
   hectare.
2. The "three nearest nodes" connector rule (design 3), which can pick one junction three
   times.

A possible change is to choose connectors with a minimum spacing, or one per direction
sector. That would need a snapshot rebuild, which needs the raw downloads (not done here).
The weight `landuse_per_ha` is an unsourced assumption, and attraction is the weakest input
(design 3).

## Proposed changes

None of these was applied to `config/munich.yaml` or the code. "Fast" results use the frozen
baseline car times. Shares are walk / cycle / car / rail in %.

| # | Change | Kind | Evidence | Baseline (fast) | Real (fast) |
|---|---|---|---|---|---|
| 0 | current config | | | 3.9 / 30.3 / 63.8 / 2.0 | 3.7 / 28.7 / 61.1 / 6.5 |
| P1 | common lines: half the combined headway for station pairs served by several lines | model (code + design 4.3) | S-Bahn München: up to 27 trains/h/direction on the trunk | 3.8 / 30.0 / 63.3 / 2.9 | 3.7 / 28.4 / 60.4 / 7.5 |
| P2 | `sbahn_headway_min` 20 -> 10 on all lines (upper bound; really per line) | parameter | 10-min peak service on several branches ([IG S-Bahn München, Takt10](https://www.igsbahn-muenchen.de/takt10.shtml); the line names there date from 2004-05 and may have changed) | 3.8 / 30.0 / 63.0 / 3.2 | 3.7 / 28.4 / 60.3 / 7.6 |
| P1+P2 | both | | | 3.8 / 29.8 / 62.7 / 3.7 | 3.7 / 28.1 / 59.7 / 8.5 |
| P3 | peak car speed: car times x 1.47 (30 -> 20.4 km/h) | model (needs a junction-delay or peak-speed factor per road class) | TomTom Munich, morning rush 20.4 km/h | 4.2 / 40.7 / 51.9 / 3.2 | 4.0 / 37.8 / 48.9 / 9.3 |
| P1+P3 | | | | 4.2 / 40.2 / 51.4 / 4.2 | 4.0 / 37.2 / 48.2 / 10.7 |
| P1+P2+P3 | | | | 4.1 / 39.7 / 50.7 / 5.4 | 4.0 / 36.6 / 47.4 / 12.0 |

Sensitivity of unsourced parameters (fast unless stated). These are not proposals:

| Change | Baseline | Real |
|---|---|---|
| `car_constant_min` 15 (fast) | 4.5 / 38.8 / 54.0 / 2.6 | 4.3 / 36.3 / 51.2 / 8.2 |
| `car_constant_min` 15 (**full**, 4 iterations each) | 4.5 / 37.2 / 55.9 / 2.4 (fitness 20.85) | 4.3 / 34.4 / 53.9 / 7.4 (fitness 20.06) |
| `car_constant_min` 20 | 5.1 / 47.5 / 44.2 / 3.3 | 4.8 / 43.9 / 41.4 / 9.9 |
| `theta` 0.05 | 7.4 / 34.2 / 54.2 / 4.2 | 6.9 / 31.6 / 50.2 / 11.3 |
| `theta` 0.15 | 2.6 / 27.4 / 68.9 / 1.1 | 2.5 / 26.4 / 67.0 / 4.0 |
| `max_access_m` 1500 | 3.9 / 30.2 / 63.6 / 2.4 | 3.7 / 28.6 / 60.8 / 6.9 |
| `transfer_penalty_min` 2 | 3.9 / 30.3 / 63.7 / 2.1 | 3.7 / 28.6 / 60.9 / 6.8 |
| `walk_detour_factor` 1.2 (also cycle) | 4.5 / 33.2 / 60.1 / 2.2 | 4.3 / 31.3 / 57.5 / 6.9 |

The full run with `car_constant_min` 15 shows how far fast results are off. Full car is
1.9 pp (baseline) and 2.7 pp (real) higher than fast, because less car traffic means less
congestion and faster cars. Expect the same direction for P3.

Recommendations:

1. **P1 (common lines)** is the best-founded change for N2. Without it the model cannot
   represent the S-Bahn trunk or the shared U-Bahn sections (U1/U2/U7/U8, U3/U6, U4/U5),
   whatever headway is set. It changes design 4.3 and `rail.station_times`, and it affects
   evolved networks: a stretch shared by two evolved lines would get a shorter wait. A
   proper implementation needs its own tests; the measurement version in
   `status/logs/diag/exp.py` is only an approximation. It lets a trip board the first train
   to its next stop and then continue on that line.
2. **P2:** replace the single `sbahn_headway_min` with per-line peak headways from the
   current timetable. I did not find a current per-line table, so none is proposed here.
   With P1, a shorter headway on some lines also shortens the trunk wait.
3. **P3:** add junction delay for urban classes, or calibrate peak speed per class, against
   a sourced peak speed. The TomTom figure is a candidate, but check which area it covers
   first.
4. Keep `car_constant_min`, `theta`, `cycle_kmh` and `cycle_constant_min` as they are until
   a source exists. Even P1+P2+P3 leaves car at 47% and rail at 12% for the real network,
   with cycle at 37%. The rest of the gap comes from missing bus/tram, missing intra-zone
   trips, and a cycle mode that is probably too attractive.
5. Structural items that no parameter fixes, to record as known limitations:
   - no bus or tram
   - no trips within a zone (walk share)
   - roads limited to tertiary and above
   - the three-nearest-nodes connector rule (N4)

## Text for a decision entry (not added to DECISIONS.md)

> **Model calibration after stage 1 (N1-N4).** Diagnosis in `reports/model-calibration.md`.
> No code bug was found. The lanes parsing matches current OSM tags on all 11,209 matched
> links, and only 4.7% of over-capacity links use a class default, so N3 comes from car
> volume, not lane defaults. The low rail share comes from door-to-door rail times about 3.5
> times car times: 22.5 min access/egress walk, 10-min waits on each S line, and peak car
> speeds of about 30 km/h against 20.4 km/h (TomTom). Decision needed: (a) whether to add
> common-lines waiting to design 4.3, (b) whether to replace `sbahn_headway_min` with
> per-line peak headways, (c) whether to add junction delay to car times. `car_constant_min`,
> `theta` and the cycle parameters stay unchanged until sourced.

## Open doubts

- TomTom's 20.4 km/h may be for a different area definition than the study area, and it
  covers all streets. The proposed scaling of 1.47 is uncertain.
- I have no current per-line S-Bahn peak timetable. The IG S-Bahn page describes the
  2004-05 introduction of 10-min peak service.
- In rail.json, S7 runs Großhesselohe to Hauptbahnhof only (8 stations). I did not check
  whether the current S7 continues through the trunk. If it does, the OSM relation in the
  download was split or incomplete.
- All fast results hold congestion fixed. Only `car_constant_min` 15 was checked with full
  evaluation.

## Applied

P1, P2 and P3 were approved and applied:

- P1: common-lines waiting in `rail.station_times` and design 4.3. Where several lines run
  between the same two neighbouring stations, the wait is 1 / sum(1/h_i) / 2 and the ride is
  the frequency-weighted mean. Riding as "any of these lines" continues over every hop that
  all of them serve; changing to one line or another line set is a transfer. A single line
  still waits h/2. Unlike the prototype in `status/logs/diag/exp.py`, a trip that boards
  the first train does not get to continue on the line of its choice for free.
- P2: `sbahn_headway_min` 20 -> 10 (upper bound, not per line).
- P3: `car_peak_time_factor` 1.47 multiplies the free-flow time of every road link except
  zone connectors, in `roads.network_from_snapshot`; BPR congestion applies on top.

Full evaluation (`metro evaluate`, `runs/evaluation.json`). Shares walk / cycle / car / rail in %:

| Network | Before (full) | After (full) | Fitness before -> after | Iterations, road gap |
|---|---|---|---|---|
| Baseline (S only) | 3.9 / 30.3 / 63.8 / 2.0 | 4.0 / 34.9 / 56.7 / 4.5 | 18.45 -> 20.66 | 5, 9.2e-4 |
| Real (U + S) | 3.7 / 28.2 / 61.9 / 6.2 | 3.8 / 32.0 / 54.5 / 9.7 | 17.73 -> 19.75 | 4, 9.5e-4 |

Fitness rises because every car trip is slower, so it is not comparable with earlier runs.
Real minus baseline is 0.91 min (was 0.73). As expected from the `car_constant_min` 15 run,
full car shares are higher than the fast P1+P2+P3 estimate (50.7 / 47.4): 6.0 pp (baseline)
and 7.1 pp (real), because less car traffic means less congestion. Fast evaluation median:
72 ms baseline, 94 ms real (was 65 / 73 ms). Full runs took 359 s and 275 s.
