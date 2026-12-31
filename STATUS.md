# Status

Written by `scripts/gate.py`. Do not edit.

Credits used: 38.3. Hard stop at 480.

- Stage 1: 9/10 tasks, tasks used 35.3, stops at 180 total, not approved
- Stage 2: 0/8 tasks, tasks used 0.0, stops at 320 total, not approved
- Stage 3: 0/4 tasks, tasks used 0.0, stops at 450 total, not approved
- Stage 4: 0/5 tasks, tasks used 0.0, stops at 450 total, not approved

Running: nothing

Can start now: 6 (lead)

## Open issues

- 1 [minor] task 1: pyproject.toml uses PROGRESS.md as the package readme; drop the readme field or point it at a real README
- 2 [minor] task 2.2: pyproject.toml now excludes tests/reference/ from mypy: it failed there (tntp not importable, strict error at tntp.py:53), so reference tests are not type-checked
- 3 [minor] task 2.2: DECISIONS.md D3 heading says 'stage 1, task 5' but the work is task 2.2
- 4 [minor] task 3.1: fetch.py rewrites manifest.json after each file with only the files done so far, so a failure partway through a rerun drops later entries and forces their redownload
- 5 [minor] task 3.1: DECISIONS.md D4-D10 are labelled 'stage 3'; task 3.1 belongs to stage 1
- 10 [minor] task 5.2: zone_times takes about 103 ms on 1000 zones (builder measurement), leaving under 50 ms of the 150 ms fast-evaluation target for the rest; check timing when evaluate.py is built

## Failed attempts

- task 6, 2026-12-31 05:18: the session ended without recording a result
- task 6, 2026-12-31 06:48: the session ended without recording a result
