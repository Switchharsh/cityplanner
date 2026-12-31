# Status

Written by `scripts/gate.py`. Do not edit.

Credits used: 5.2. Hard stop at 480.

- Stage 1: 3/10 tasks, tasks used 4.8, stops at 180 total, not approved
- Stage 2: 0/8 tasks, tasks used 0.0, stops at 320 total, not approved
- Stage 3: 0/4 tasks, tasks used 0.0, stops at 450 total, not approved

Running: nothing

Can start now: 3.1 (builder), 5.1 (lead)

## Open issues

- 1 [minor] task 1: pyproject.toml uses PROGRESS.md as the package readme; drop the readme field or point it at a real README
- 2 [minor] task 2.2: pyproject.toml now excludes tests/reference/ from mypy: it failed there (tntp not importable, strict error at tntp.py:53), so reference tests are not type-checked
- 3 [minor] task 2.2: DECISIONS.md D3 heading says 'stage 1, task 5' but the work is task 2.2

## Failed attempts

None
