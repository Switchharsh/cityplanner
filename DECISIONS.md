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

## Later

- Nothing recorded yet.
