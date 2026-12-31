# Stage 3 report: website (Checkpoint 3)

**Notes on process.** `scripts/gate.py` could not run in the cloud sandbox where this work was
done. So `STATUS.md` and `status/gate.json` do not show it: STATUS.md still says stage 1 is 9/10
and nothing is approved. None of the new issues below are logged with `gate.py issue` yet. In chat
the owner approved the checkpoints with "I approve the checkpoints. Carry on and finish it." The
gate has no record of that approval.

**Headline caveat.** The site shows the headline from the real export, "Evolution rediscovered
much of Munich's U-Bahn and beat it in this simulation". The design rule allows it, and the
Stage 2 checks still pass. The chance level the site showed was too weak (S1, blocking). S1 is
now fixed: the site shows the budget-filling chance level (real stations matched by chance:
median 44%, 95th percentile 56%), and the rule still gives the same headline. The win is
0.097 min, or 0.5%. `reports/stage-2.md` section 7 proposes a more exact headline.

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

From `reports/stage-2.md`, where the details are:

- S1 [blocking, **fixed**] The chance level is too weak. Random networks use a median of 46% of the budget, while the champion uses 99.9%. With budget-filling random networks the chance median of real stations matched is 45%, not the 27% the site shows. "Rediscovered" still passes (67% against a 95th percentile of 55%). Fix in `compare.py`, then rerun compare and export. **Fixed:** `compare.py` now grows each chance network until it uses at least 90% of the budget (median 91.1%). Real stations matched by chance: median 43.8%, 5th-95th percentile 30.2%-56.3%. Compare and export were rerun; the headline is unchanged (67% > 56.3%).
- S2 [minor] The sensitivity cases use fast evaluation, whose error (0.28-0.32 min) is larger than the case margins (0.02-0.12 min). In full evaluation, the weakest case still goes to the champion (margin 0.042).
- S3 [minor] The one lost sensitivity case (station weight ×0.7) is a budget check, not a fitness loss. `ranking_changes: 1` is that case.
- S4 [minor] Extra service on existing track costs only 0.1 per line-km. Champion line 7 runs only on other lines' track. 51% of the champion's track is shared, against 37% for the real network.
- S5 [minor] Common-lines waiting is worth 0.114 min to the champion and 0.101 min to the real network (fast). The fast margin is 0.044 min without it and 0.057 min with it.
- S6 [minor] Champion line 8 bends back: its track is 2.52 times the distance between its ends, and it has a 119° turn. The champion has 4 turns over 90°, and the real network has none.
- S7 [minor] The run has not finished. The champion still improves, so every figure will change if the nightly run continues.
- S8 [minor] The full margin is 0.097 min (0.49%), about 6 seconds per trip.
- S9 [minor] `comparison.png` draws shared lines over each other and has no scale bar.

Website issues:

- W1 [minor] **No parks layer.** The snapshot has none, so `city.geojson` lists `missing_layers: ["park"]` and the map shows no parks (D30).
- W2 [minor] **og:image is a relative URL.** The built `index.html` has `content="/share.png"`, or `/cityplanner/share.png` on GitHub Pages. Open Graph wants an absolute URL, and some link previews will show no image.
- W3 [minor] **Evolved stations have no names.** All 79 champion stations in `networks.json` have `name: null`. Only real stations have names.
- W4 [minor] **Nightly data pushes will not redeploy GitHub Pages.** `evolve.yml` pushes with `GITHUB_TOKEN`, and pushes made with that token do not trigger other workflows. So `pages.yml` will not run after a nightly commit. Someone must start it by hand, or the workflow needs a `workflow_run` trigger or a different token. Cloudflare Pages watches the repository directly, so it is not affected.
- W5 [minor] **Delhi and New York are too slow to evolve.** Fast evaluation takes 2.2-2.3 s (Delhi) and 0.7-0.8 s (New York) per network, against the 150 ms target (D37).
- W6 [minor, **fixed**] **Rounding hides the win.** The comparison table shows perceived travel time as 19.7 min for both the real network and the champion (19.748 and 19.650), right under a headline that says "beat". Fitness needs 2 decimals. **Fixed:** perceived travel time and average trip time now have 2 decimals (`web/src/figures.ts`): 19.75 against 19.65 min.
- W7 [minor] **Two fitness figures for the champion.** The timeline line says "quick estimate 20.0 min" (fast) next to the table's 19.65 min (full). Nothing on the main screen explains the difference.
- W8 [minor] **Shared lines hide each other on the map.** Lines on shared track are drawn over each other. Station circles take the colour of their first line, so purple circles sit on the orange north line, and line 7 cannot be seen at all.
- W9 [minor] **Phone layout cuts off part of the map.** At 360 px the attribution box wraps to two lines and covers the southern ends of the lines. With the bottom sheet, the map gets about half of the screen height. At 1280 px the south-east end of the pink line runs off the bottom edge.
- W10 [minor] **Running e2e overwrites the real-data screenshots.** `tests/e2e/site.spec.ts` writes `reports/stage-3-360.png` and `reports/stage-3-1280.png` from fixture data. Running `npm run e2e` after the real-data screenshots replaces them. I took the real ones last.
- W11 [minor] **The site says "Still evolving: 300 generations so far".** That is true, but the nightly schedule does nothing until `gate.py ready 2`, and the gate has not recorded the approval.

## 2. Screenshots with the real data

Taken with `web/playwright.real.config.ts`, which reuses the existing config and its `webServer`
(`npm run build` plus `vite preview`), and `web/scripts/real-data/screenshots.spec.ts`. The tests
do not intercept `data/*`, so the site loads `web/public/data` as exported:

    cd web && npx playwright test -c playwright.real.config.ts

| File | View |
|---|---|
| `reports/stage-3-360.png` | 360×740, device scale 2 |
| `reports/stage-3-360-figures.png` | 360×740 with the figures sheet open |
| `reports/stage-3-1280.png` | 1280×800 |

![360](stage-3-360.png) ![1280](stage-3-1280.png)

What I checked in the screenshots:

- **Sample banner:** none at either size, and no error box.
- **Headline:** the real headline at both sizes. At 360 px it wraps to 3 lines.
- **Values:** all figures are filled in. Perceived travel time: baseline 20.66, real 19.75 and
  evolved 19.65 min; average trip time 20.88, 21.31 and 21.23 min; rail
  share 4.5%, 9.7% and 9.9%; congested roads 283, 262 and 259 km; cost 0.0, 151.9 and
  151.8 units. Overlap shows 67%, 54% and 49%, against chance levels of 44% (30% to 56%), 45% (29% to 62%)
  and 33% (21% to 47%) after the S1 fix. See W7.
- **Scale:** the map fits the networks at both sizes, apart from the cut-off line ends (W9). There
  is no scale bar.
- **Labels and long names:** the first view shows no station labels. Real station names exist,
  and evolved names are null (W3). The city picker shows "Munich". No text overflows, and the
  1280 px table wraps the S-Bahn-only and real values (such as "20.66 min") onto two lines.
- **Share image:** `web/public/share.png`, 1200×630, 275,489 bytes, made with
  `node web/scripts/share-image.mjs` from the real export. It shows the real headline, the dashed
  real U-Bahn and the coloured champion lines. It has no sample mark. Shared lines hide each other
  there too (W8).

## 3. First-view download size

The first view is the page, its scripts and styles, and `cities.json`, `summary.json`,
`networks.json`, `timeline.json` and `city.geojson` for Munich. `traffic.json` (811,684 bytes)
loads only when the road traffic toggle is used. Sizes are from the real-data Playwright run,
which saw 12 responses, and from `web/dist`.

| Part | Uncompressed | gzip -9 |
|---|---|---|
| HTML, JS, CSS and MapLibre worker (7 files) | 1,619,303 B | 430,332 B |
| Data (5 files) | 364,001 B | 83,331 B |
| **Total** | **1,983,304 B (1.89 MiB)** | **513,663 B (0.49 MiB)** |

The e2e limit is 5 MiB. The largest files are `map-*.js` (MapLibre, 995,982 B) and the MapLibre
worker (506,836 B). The fixture e2e run measured 1,872 KiB. The whole `dist` is 3.08 MB.

## 4. Export

`uv run metro export --run-dir runs/munich/seed-42` exited 0 in 340 s. It ran 3 full evaluations
(baseline, real and champion), cached them in `runs/munich/seed-42/full_results.npz`, and
validated its output. Its fitness matches `comparison.json` to 4 decimals. After the S1 fix,
`metro compare` took the three main full results from that cache, and the re-export ran no full
evaluation (2.3 s); only `summary.json` changed (its chance figures and `generated_at`).

| File in `web/public/data/munich/` | Bytes |
|---|---|
| summary.json | 1,935 |
| networks.json | 60,303 |
| timeline.json | 59,537 |
| city.geojson | 242,077 |
| traffic.json | 811,684 |

`web/public/data/cities.json` (149 B) lists Munich only. Export note: "the snapshot has no park
layer, so the base map shows none". `sample` is false in every file.

## 5. Checks

| Command | Result |
|---|---|
| `npm run lint` | passed (also on the two new screenshot files) |
| `npm run typecheck` | passed |
| `npm test` | 72 passed (5 files) |
| `npm run build` | passed |
| `npm run e2e:subpath` | 42 passed (after the S1 fix) |
| `npm run e2e` | 42 passed. The real data in `web/public/data` did not break any test, because the tests intercept `data/*` and serve fixtures. |
| `uv run ruff check .` / `ruff format --check .` | passed (`scripts/` and `web/` are excluded in pyproject; `scripts/stage2_report.py` also passes when checked directly) |
| `uv run mypy` | no issues in 35 files |
| `uv run pytest -q` | 311 passed, 8 skipped (after the S1 fix) |

## 6. Deployment

The data must be in git first. These new files are untracked, and nothing here was committed:

- `web/public/data/cities.json`
- `web/public/data/munich/*`
- `web/public/share.png`
- `runs/munich/seed-42/full_results.npz`

Per the project rules, `gate.py run` commits to `main`. This work is on branch
`task-6-evaluation`, so it reaches `main` only once that branch is merged.

**GitHub Pages** (<https://switchharsh.github.io/cityplanner/>):

1. In the repository, open **Settings → Pages** and set **Source** to **GitHub Actions**. This is a
   one-time step.
2. Get the files above onto `main`. `.github/workflows/pages.yml` runs on every push to `main`
   that changes `web/**` or the workflow. It runs `npm ci` and
   `BASE_PATH=/cityplanner/ npm run build` in `web/`, uploads `web/dist` and deploys it to the
   `github-pages` environment.
3. You can also start it by hand: **Actions → GitHub Pages → Run workflow** on `main`. Do this
   after every nightly data commit (W4).
4. Check the site. It should show the real headline and no sample banner, and
   `https://switchharsh.github.io/cityplanner/share.png` should load. Without `cities.json` the
   build still succeeds, but the site shows "No data to show".

**Cloudflare Pages** (README, "Hosting on Cloudflare Pages"). The README says to connect only after
`python scripts/gate.py ready 3` passes.

1. Cloudflare dashboard → **Workers & Pages → Create → Pages → Connect to Git**, then choose the
   repository and the `main` branch.
2. Use these settings:

   | Setting | Value |
   |---|---|
   | Root directory | `web/` |
   | Build command | `npm ci && npm run build` |
   | Build output directory | `dist` |
   | Environment variable | `NODE_VERSION=24` |

   Leave `BASE_PATH` unset, because the site is served at `/`.
3. Save and deploy. Cloudflare rebuilds on every commit to `main`, nightly data commits included.
