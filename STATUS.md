# Status

Written by `scripts/gate.py`. Do not edit.

Credits used: 19.7. Hard stop at 480.

- Stage 1: 6/10 tasks, tasks used 17.8, stops at 180 total, not approved
- Stage 2: 0/8 tasks, tasks used 0.0, stops at 320 total, not approved
- Stage 3: 0/4 tasks, tasks used 0.0, stops at 450 total, not approved
- Stage 4: 0/5 tasks, tasks used 0.0, stops at 450 total, not approved

Running: nothing

Can start now: 3.2 (builder)

## Open issues

- 1 [minor] task 1: pyproject.toml uses PROGRESS.md as the package readme; drop the readme field or point it at a real README
- 2 [minor] task 2.2: pyproject.toml now excludes tests/reference/ from mypy: it failed there (tntp not importable, strict error at tntp.py:53), so reference tests are not type-checked
- 3 [minor] task 2.2: DECISIONS.md D3 heading says 'stage 1, task 5' but the work is task 2.2
- 4 [minor] task 3.1: fetch.py rewrites manifest.json after each file with only the files done so far, so a failure partway through a rerun drops later entries and forces their redownload
- 5 [minor] task 3.1: DECISIONS.md D4-D10 are labelled 'stage 3'; task 3.1 belongs to stage 1
- 8 [BLOCKING] task 3.2: Interchange broken: S-Bahn 'München Hauptbahnhof (tief)' and U-Bahn 'Hauptbahnhof' (210 m apart) are separate stations in rail.json (also check 'München Hbf Gleis 27-36', used by S7), so rail transfers there would be impossible
- 10 [minor] task 5.2: zone_times takes about 103 ms on 1000 zones (builder measurement), leaving under 50 ms of the 150 ms fast-evaluation target for the rest; check timing when evaluate.py is built
- 11 [BLOCKING] task 3.2: Cars can take shortcuts through zone nodes over high-capacity connectors, which makes road congestion wrong. Make it impossible for a route to pass through a zone (for example separate origin and destination nodes per zone, or a no-through rule in roads.py), and add a test. Replaces issue 9

## Failed attempts

None
