# Stage 2 report: evolution (Checkpoint 2)

Run: Munich, seed 42, 300 generations on GitHub Actions, then `metro compare`. Inputs are in
`runs/munich/seed-42/`. Regenerate every figure below that is not copied from `comparison.json` with:

    MPLCONFIGDIR=status/logs/mpl uv run --with matplotlib python scripts/stage2_report.py
    uv run python scripts/stage2_report.py --full-check   # 2 full evaluations, about 4 min

The first command takes about 1 minute and runs no full evaluation. It writes
`reports/stage-2-numbers.json`, `reports/stage-2-fitness.png` and `reports/stage-2-champion-lines.png`.
The second writes `reports/stage-2-fullcheck.json`.

`scripts/gate.py` could not run in the cloud sandbox where this report was written. So `STATUS.md`
and `status/gate.json` do not show this work, and the new issues below are not yet logged with
`gate.py issue`. The owner should log them, because a defect noted only in a report gets forgotten.

**Verdict on the headline.** `comparison.json` gives the headline "Evolution rediscovered much of
Munich's U-Bahn and beat it in this simulation". Both parts still pass the design rule after the
checks in this report. But the margins are small. The chance level the site published was too
weak (issue S1, blocking); S1 is now fixed, and with the budget-filling chance level the rule still
gives the same headline (section 7). I found no model flaw that explains the win. Section 7
proposes a more exact headline.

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

The Stage 1 report's findings N1-N7 were never logged in STATUS.md. D28 (calibration) dealt with
N1-N3 in part.

New findings from this report:

- S1 [blocking, **fixed**] **The chance level is too weak, so the published chance figures understate chance.**
  The 200 random networks in `compare.py` use a median of 46% of the budget (5th-95th percentile
  10%-95%) and a median of 4 lines. The champion uses 99.9% of the budget and all 8 lines. Random
  networks that use at least 90% of the budget match a median of 45% of real stations, against
  27% in `comparison.json` (section 5). The site and `summary.json` show the 27% figure. The
  "rediscovered" test still passes with the fairer chance level, but by less: 67% against a 95th
  percentile of 55%, not 46%. Fix: in `compare.py`, draw chance networks that fill the budget like
  the champion does. I did not edit `compare.py`.
  **Fixed:** `compare.py` now grows each of its 200 chance networks (seed 20240) with
  `genome.add_line` / `genome.extend_end` and `genome.repair` until it uses at least 90% of the
  budget (`compare.chance_networks`; no attempt failed, 4.7 s for 200). They use a median of 91.1%
  of the budget (5th-95th percentile 90.1%-99.5%) and 8 lines (6-8). Real stations matched by
  chance: median 43.8%, 5th-95th percentile 30.2%-56.3%. The rerun `metro compare` and
  `metro export` publish these figures, and the headline is unchanged (section 7).
- S2 [minor] **The 12 sensitivity cases use fast evaluation, whose error is bigger than the
  margins.** Fast minus full fitness is 0.317 min for the champion and 0.277 min for the real
  network. The case margins are 0.020-0.118 min. All the cases share the same frozen car times,
  so they are not independent checks. I ran the weakest case (mean trip distance ×0.7, fast
  margin 0.020) with full evaluation: the champion still wins, 13.831 against 13.873 min
  (margin 0.042). So I rate this minor, but `compare.py` should say this in the report.
- S3 [minor] **The one lost sensitivity case is a budget check, not a fitness loss.** With the
  station weight at 0.35 the champion's fitness is unchanged and still lower than the real
  network's. It loses only because its cost (139.95) is over the changed budget (137.51): it has
  79 stations against the real network's 96, so cheaper stations shrink the budget more than its
  cost. `ranking_changes: 1` counts this case and nothing else.
- S4 [minor] **Extra service is almost free, and the champion uses that more than the real
  network.** A line on track that already exists costs only 0.1 per line-km, with no operating
  or fleet cost, and it halves the first wait on the shared hops (common lines, D28). Champion
  line 7 runs only on track of other lines: all 12 of its stop pairs are shared, 9 of them with
  line 2. Lines 5 and 6 share their first 15 stops. 51% of the champion's unique track is shared
  by 2 or more lines, against 37% for the real network. The effect on the result is small (S5).
- S5 [minor] **Common-lines waiting explains about a fifth of the fast margin.** I removed the
  common-lines nodes from the rail graph, which is analysis only, done inside the script. Fast
  fitness then gets worse by 0.114 min for the champion and 0.101 min for the real network. The
  fast margin drops from 0.057 to 0.044 min. The champion still wins without common lines.
- S6 [minor] **Some champion lines bend back.** Line 8 is a hook: its track is 2.52 times the
  distance between its ends, and it has a 119° turn. Lines 4 and 7 have ratios of 1.67 and 1.74.
  The champion has 4 turns over 90°, and the real network has none. The model has no penalty for
  this. The real U3 also has a ratio of 1.96.
- S7 [minor] **The run has not finished.** `finished` is false. The champion improved 19 times
  after generation 200, and by 0.020 min (fast) over the last 100 generations. The champion and
  every figure here will change if the nightly run continues.
- S8 [minor] **The margin is small.** In full evaluation the champion beats the real network by
  0.097 min (0.49%), about 6 seconds per trip. Section 6 has the details. The headline is
  allowed, but it should not suggest a large win.
- S9 [minor] **The network map (`comparison.png`) hides shared lines.** Lines that share track
  are drawn over each other, so the 8 champion lines look like fewer. It has no scale bar.
  `reports/stage-2-champion-lines.png` shows each line on its own.

No sign of the other suspected flaws:

- **Stations bunching:** none. Champion stop spacing is 579 m at minimum, 1,178 m median and
  661 m at the 5th percentile. The real network's is 331 m, 875 m and 578 m.
- **Stops merging into S-Bahn stations:** 7 of the champion's 79 stops merge, against 11 of the
  real network's 96. No two stops of one line merge into the same S station, and no stop
  collapses.
- **Very short hops after merging:** one hop under 500 m (333 m) in the champion, against 5 in
  the real network. Neither has a hop under 300 m. No champion hop runs on an S-Bahn hop, which
  would earn U+S common-lines waiting. The real network has 2 such hops.

## 2. Fitness curve

![fitness](stage-2-fitness.png)

`reports/stage-2-fitness.png`, from `history.jsonl` (300 lines). Fitness is fast fitness in
perceived minutes, where lower is better.

| Generation | 1 | 20 | 50 | 100 | 150 | 200 | 250 | 300 |
|---|---|---|---|---|---|---|---|---|
| Champion | 20.336 | 20.134 | 20.072 | 20.025 | 20.006 | 19.988 | 19.978 | 19.967 |

The population median at generation 300 is 19.998. The best of each generation always equals the
champion because elites survive, so the blue line sits under the red one. There were no
stagnation resets. The last improvement came at generation 295.

## 3. Champion against the real network and the baseline

Full evaluation, from `comparison.json`. The S-Bahn runs in all three networks.

| | Baseline (S-Bahn only) | Real U-Bahn | Champion (gen. 295) |
|---|---|---|---|
| **Fitness, perceived min** | 20.662 | 19.748 | **19.650** |
| Gain over baseline | | 0.915 | 1.012 |
| Mean trip time, min | 20.885 | 21.310 | 21.227 |
| Car | 56.7% | 54.5% | 54.5% |
| Cycle | 34.9% | 32.0% | 31.8% |
| Rail | 4.5% | 9.7% | 9.9% |
| Walk | 4.0% | 3.8% | 3.8% |
| Cost (budget 151.91) | 0 | 151.91 | 151.80 |
| Lines, stations | 0 | 8, 96 | 8, 79 |
| Unique track km, line-km | | 90.3, 135.9 | 96.7, 156.4 |
| Iterations, road gap | 5, 9.2e-4 | 4, 9.5e-4 | 4, 9.3e-4 |
| Seconds | 588 | 450 | 467 |

`metro export` evaluated the same three networks again and got the same fitness to 4 decimals.
The champion has fewer, wider-spaced stations and more track than the real network.

## 4. Network maps

![networks](stage-2-networks.png)

`reports/stage-2-networks.png` is a copy of `runs/munich/seed-42/comparison.png`. The real U-Bahn
is on the left (blue) and the champion on the right (red), with the S-Bahn in grey. The champion
has a long, straight north line, which matches the real U6 north. It also has several radial
lines through the centre, and its south-east lines run near U2 and U5. See issue S9 for what this
map hides. `reports/stage-2-champion-lines.png` shows each champion line on its own.

## 5. Overlap against chance

The champion matches 64 of 96 real stations and 43 of 79 of its own. The table compares the
champion with three chance sets. Each chance cell gives the median, then the 5th to 95th
percentile.

| | Champion | Chance, `compare.py` before the S1 fix (n=200) | Chance, `compare.py` after the S1 fix (n=200) | Chance, grown to ≥90% of budget (n=200) | Chance, filtered to ≥90% of budget (n=333 of 4,000) |
|---|---|---|---|---|---|
| **Real stations matched (750 m)** | **66.7%** | 27.1% (5.2-45.8) | 43.8% (30.2-56.3) | 44.8% (31.2-55.2) | 43.8% (31.3-54.2) |
| Evolved stations matched (750 m) | 54.4% | 45.5% (20.9-73.7) | 45.0% (28.8-61.9) | 44.0% (28.7-57.7) | 40.6% (26.9-54.4) |
| Evolved track near real (500 m) | 48.7% | 34.0% (14.5-58.3) | 33.5% (21.0-47.2) | 33.4% (21.1-46.2) | 30.3% (19.3-42.1) |
| Share of budget used | 99.9% | 45.5% (9.7-95.1) | 91.1% (90.1-99.5) | 91.2% (90.1-99.7) | ≥ 90% |
| Lines | 8 | 4 (1-8) | 8 (6-8) | 8 (7-8) | |

How the chance sets were drawn:

- **`compare.py` before the S1 fix:** the 200 networks `compare.py` drew, with its seed (20240).
  My re-draw gave exactly the numbers in the `comparison.json` of that time.
- **`compare.py` after the S1 fix:** the 200 networks the fixed `compare.py` draws (seed 20240),
  grown the same way as the "grown" set below, from `runs/munich/seed-42/comparison.json`.
- **Grown:** each network starts as `genome.random_network`. Then `genome.add_line` (or
  `extend_end` once it has 8 lines) and `genome.repair` add to it until it uses at least 90% of
  the budget (seed 20250). No attempt failed. Median 87 stations.
- **Filtered:** 4,000 `genome.random_network` draws (seed 20260), keeping the 333 that use at
  least 90% of the budget.

All overlaps use `metro.compare.overlaps`. No network was evaluated.

**Does "rediscovered" still hold?** Yes, by the design rule. 66.7% of real stations matched is
above the 95th percentile of every chance set (56.3% at most). But the gap over a fair chance
level is 22 points, not 40. Two of the three overlap figures say less than the headline does.
The champion's own stations match real ones at 54.4%, which is inside the budget-filling chance
range. Its track lies near real track 48.7% of the time, just above the grown 95th percentile of
46.2% (47.2% in the fixed `compare.py` set).

## 6. Sensitivity and the margin

All 12 cases use fast evaluation. Fitness is perceived minutes.

| Case | ×0.7: champion / real / margin | ×1.3: champion / real / margin |
|---|---|---|
| theta | 16.016 / 16.074 / 0.057 | 21.882 / 21.938 / 0.056 |
| trips per resident | 18.882 / 18.921 / 0.039 | 20.948 / 21.019 / 0.071 |
| mean trip distance | 13.994 / 14.014 / 0.020 | 26.035 / 26.153 / 0.118 |
| headway (U and S) | 19.857 / 19.912 / 0.054 | 20.065 / 20.124 / 0.059 |
| transfer penalty | 19.922 / 19.980 / 0.058 | 20.004 / 20.061 / 0.056 |
| station cost weight | 19.967 / 20.024 / **lost**: cost 139.95 over budget 137.51 | 19.967 / 20.024 / won: cost 163.65, budget 166.31 |

The champion wins 11 of 12 cases, a win share of 91.7%, above the 80% the rule needs.
`ranking_changes` is 1, the station-weight ×0.7 case (S3). In full evaluation, the weakest case
(mean trip distance ×0.7) gives champion 13.831 against real 13.873 min, so the champion still
wins (`reports/stage-2-fullcheck.json`).

**Is the margin meaningful?**

- **Size:** in full evaluation the champion leads by 0.097 min, which is 0.49% of fitness. Put
  another way, its gain over the baseline is 11% larger than the real network's (1.012 against
  0.915 min).
- **Fast error:** fast evaluation is off by 0.317 min for the champion and 0.277 min for the real
  network, about 3 times the margin. Over 20 varied networks, fast and full rankings agree with
  rho 0.923 (D28). That does not guarantee the order of two networks this close.
- **What decides:** the main full evaluation decides, and the champion wins it. Full evaluation
  is deterministic (export reproduced it). Its convergence limits are a mode-share change under
  1e-3 and a road gap near 9e-4. I did not measure how much the stopping point moves fitness.
- **Conclusion:** within this model, "beat" is supported but narrow.

## 7. Headline

The rule in design section 8 and `metro.compare.headline` produced the headline:

- "Rediscovered" needs real stations matched above the chance 95th percentile. After the S1 fix
  `compare.py` uses the budget-filling chance level: 0.667 > 0.5625. The test passes. (Before the
  fix: 0.667 > 0.458; with this report's grown set: 0.552.)
- "Beat" needs a win in the main full evaluation (19.650 < 19.748) and in at least 80% of the
  sensitivity cases (91.7%). The test passes.
- Result: "Evolution rediscovered much of Munich's U-Bahn and beat it in this simulation". The
  rerun of `metro compare` after the S1 fix gives the same headline.

The headline is allowed by the rule and was not caused by a bug I could find. It is stronger than
the numbers. I propose that the owner choose a headline that states the sizes:

> Evolution found two thirds of Munich's U-Bahn stations and was slightly faster in this simulation

If the owner wants to keep the rule's wording: S1 is now fixed, so the published chance level is
fair, and `metro compare` and `metro export` have been rerun. The headline rule in `compare.py` is
unchanged.
