# Decisions

Numbered D1, D2, ... Numbers are never reused.

## D1. Python build and dependency setup (stage 1, task 1)

- Build backend is hatchling, because it handles the `src` layout with no extra config.
- Dev tools live in a `dependency-groups` entry named `dev`, which `uv sync` installs by default.

## D2. Web viewer tooling (stage 1, task 1)

- Vite with vanilla TypeScript, no UI framework, because the viewer is not built yet.
- ESLint flat config with `typescript-eslint` recommended rules, no type-aware linting.

## Later

- Nothing recorded yet.
