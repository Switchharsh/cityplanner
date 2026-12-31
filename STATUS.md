# Status

Written by `scripts/gate.py`. Do not edit.

Credits used: 47.5. Hard stop at 480.

- Stage 1: 9/10 tasks, tasks used 43.8, stops at 180 total, not approved
- Stage 2: 0/8 tasks, tasks used 0.0, stops at 320 total, not approved
- Stage 3: 0/2 tasks, tasks used 0.0, stops at 450 total, not approved
- Stage 4: 0/5 tasks, tasks used 0.0, stops at 450 total, not approved

Running: nothing

Can start now: 6 (builder)

## Open issues

- 1 [minor] task 1: pyproject.toml uses PROGRESS.md as the package readme; drop the readme field or point it at a real README
- 2 [minor] task 2.2: pyproject.toml now excludes tests/reference/ from mypy: it failed there (tntp not importable, strict error at tntp.py:53), so reference tests are not type-checked
- 3 [minor] task 2.2: DECISIONS.md D3 heading says 'stage 1, task 5' but the work is task 2.2
- 4 [minor] task 3.1: fetch.py rewrites manifest.json after each file with only the files done so far, so a failure partway through a rerun drops later entries and forces their redownload
- 5 [minor] task 3.1: DECISIONS.md D4-D10 are labelled 'stage 3'; task 3.1 belongs to stage 1
- 10 [minor] task 5.2: zone_times takes about 103 ms on 1000 zones (builder measurement), leaving under 50 ms of the 150 ms fast-evaluation target for the rest; check timing when evaluate.py is built
- 12 [minor] task 6: 1847 zone pairs (58 of 375169 peak trips) have no road route in the snapshot network, so car gets zero share for them
- 13 [minor] task 6: One full evaluation takes 300-400 s (baseline 329-395 s, against 388 s before the warm start), so the 20-network agreement test takes about 27 min
- 14 [minor] task 6: Fast-evaluation timing depends on machine load: max per network 74 ms in the builder run, 160.6 ms (over the 150 ms limit) in a gate run while other projects held load average about 26 on 24 cores; not yet measured on a GitHub runner

## Failed attempts

- task 6, 2026-12-31 05:18: the session ended without recording a result
- task 6, 2026-12-31 06:48: the session ended without recording a result
- task 6, 2026-12-31 07:12: Not passed: a PreToolUse hook blocked the lead's last command ('this command is not allowed'; it added DECISIONS D23-D25, ran ruff and mypy, then metro evaluate), so none of it ran and it was not retried. Code and tests exist (evaluate.py, tests/test_evaluate.py). Cause of earlier unrecorded sessions: full evaluation too slow for the time limits, and 20 orphaned pytest workers from an earlier attempt were loading the machine (now killed). Lead sped up road loading in roads.py (14 road tests pass); one full baseline then took 388 s, 4 iterations, fitness 18.46 min. Still to do: run METRO_SLOW=1 tests/test_evaluate.py (20 full runs, allow well over 9 min), metro evaluate, lint, D23-D25. The /tmp probe script /tmp/t.py may remain.
- task 6, 2026-12-31 12:45: the session ended without recording a result
