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

## Later

- Nothing recorded yet.
