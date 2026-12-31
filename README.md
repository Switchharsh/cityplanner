# Metro Evolver

An experiment, not planning advice. Metro Evolver evolves a metro network for Munich inside a
simple travel model and compares it with the real U-Bahn.

- **Python pipeline** (`src/metro/`): downloads OpenStreetMap and Kontur Population data, builds a
  city snapshot, estimates peak-hour trips, simulates roads, rail and mode choice, evolves metro
  networks within the real U-Bahn's budget, compares the best one (the champion) with the real
  network against a chance level, and exports the website data.
- **Static website** (`web/`): Vite, TypeScript and MapLibre GL JS. It reads the exported files in
  `web/public/data/` (`cities.json` and one folder per city, e.g. `munich/`; it fetches only the
  chosen city's files, `?city=berlin` in the address) and does no simulation. Every number on the
  site comes from those files.

The specification lives in `.kiro/specs/metro-evolver/` (requirements, design, tasks). Decisions
are recorded in `DECISIONS.md`.

## Pipeline

Python 3.12 with [uv](https://docs.astral.sh/uv/):

```sh
uv sync --locked          # install pinned dependencies
uv run metro fetch        # download OSM (Overpass) and Kontur data into data/raw/, write the manifest
uv run metro build        # build the committed snapshot in data/<city>/
uv run metro validate     # check the snapshot
uv run metro evaluate     # full evaluation of the baseline (S-Bahn only) and the real U-Bahn
uv run metro evolve       # evolve, resuming the active run folder from config/run.yaml
uv run metro compare      # station and track overlap, chance level, sensitivity
uv run metro export       # write web/public/data/<city>/*.json and cities.json, validate against web/schemas/
```

Each command prints its options with `--help` where it has any (for example `metro evolve --help`,
`metro export --run-dir ... --out ...`). Python checks: `uv run ruff check .`, `uv run mypy`,
`uv run pytest -q`.

## Website

Node 24, in `web/`:

```sh
npm ci
npm run dev        # dev server; reads web/public/data/
npm run lint
npm run typecheck
npm test           # Vitest unit tests (tests/unit, src)
npm run build      # static site in web/dist/
npm run e2e        # Playwright at 360x740 and 1280x800, against fixture data
```

Before the first `npm run e2e`, install the browser: `npx playwright install --with-deps chromium`.
The end-to-end tests build the site, serve it with `vite preview`, and answer every `/data/*`
request from `web/tests/fixtures/data/` (a copy of a small smoke export), so they do not depend on
what is in `web/public/data/`. They also write the screenshots `reports/stage-3-360.png` and
`reports/stage-3-1280.png`.

Data files (schemas in `web/schemas/`): `summary.json`, `networks.json`, `timeline.json` and
`city.geojson` are loaded for the first view; `traffic.json` only when the road traffic toggle is
switched on. All loading goes through `web/src/data.ts`, which takes a base path.

Share image: after exporting real results, run `npm run share-image` (renders
`web/public/share.png`, 1200x630, from `web/public/data/munich/`). Options: `--data DIR --out FILE`.

## Hosting on Cloudflare Pages

Connect Cloudflare Pages only after `python scripts/gate.py ready 3` passes. Then:

| Setting | Value |
|---|---|
| Root directory | `web/` |
| Build command | `npm ci && npm run build` |
| Build output directory | `dist` |
| Environment variable | `NODE_VERSION=24` |

Pages watches the repository and rebuilds after each commit, including the nightly commits of
`web/public/data/` by `.github/workflows/evolve.yml`.

The build uses the root path `/` by default. To serve the site under a sub-path, set
`BASE_PATH` when building, for example `BASE_PATH=/cityplanner/ npm run build`; asset, data
and page links then all start with that path.

## Hosting on GitHub Pages

The site is also published at <https://switchharsh.github.io/cityplanner/>.
`.github/workflows/pages.yml` builds `web/` with `BASE_PATH=/cityplanner/` and deploys
`web/dist` with GitHub's Pages actions. It runs after each push to `main` that changes `web/`
or the workflow, so changes go live once their pull request is merged into `main`. It can
also be started by hand from the Actions tab (`workflow_dispatch`).

One-time setup: in the repository settings under **Pages**, set **Source** to
**GitHub Actions**. If `web/public/data/cities.json` has not been exported yet, the build
still succeeds and the page shows "No data to show" instead of a map.

## Data and licences

- Map data © OpenStreetMap contributors, under the Open Database Licence (ODbL) 1.0.
- Kontur Population (via HDX), CC BY 4.0.
- TNTP Sioux Falls and Braess networks are used in tests only and are not committed.
