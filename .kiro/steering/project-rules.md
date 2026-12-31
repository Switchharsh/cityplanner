---
inclusion: always
---

# Project rules

The owner is travelling and checks in rarely, from a phone. Work independently, spend credits carefully, and stop when these rules say so.

## Scope

- Build only what `tasks.md` lists for the current stage. Put other ideas in `DECISIONS.md` under "Later".
- Stop at every checkpoint. Do not begin the next stage without approval from the owner, given for that checkpoint or in advance through `gate.py run --unattended`.
- For small choices the spec leaves open, pick the simplest option, record it in `DECISIONS.md` and carry on.

## The gate

`scripts/gate.py` enforces the limits below. Run it with `--help` for the commands. The builder never runs it.

- The owner starts work with `python3 scripts/gate.py run`. It opens one fresh lead session per task and stops at each checkpoint. If you are neither the `lead` nor the `builder` agent, you are the owner's chat: do no project work yourself. When the owner asks, run that command once in the background with its output in `status/run.log`, then stop. Do not watch it or wait for it.

- Run `gate.py start` before any work on a task, then `pass`, `fail` or `infra` when the work ends. If it refuses, do what the message says. Never work around it, edit its state or change its limits.
- `pass` runs the test command itself. A task is done only when that command succeeds, not when an agent says so.
- Reference tests fail until the code exists. To pass a reference task, use lint on `tests/reference/` as the test command. The task that follows must run those tests for real.
- `STATUS.md` and the tick boxes in `tasks.md` are written by the gate. Never edit them by hand, and never keep a second list of what is done.
- When a task is replaced by another approach, `drop` it straight away so that it cannot be picked up later. The new approach must pass the same checks as the old one, even if it is cheaper.

## Defects and approval

- Log every known defect with `gate.py issue` when you find it. A defect noted only in a report or in `PROGRESS.md` will be forgotten.
- It is blocking if it makes a result, number or claim wrong, or breaks a requirement. Otherwise use `--minor`. If unsure, it is blocking.
- In an unattended run, the gate approves checkpoints 1 and 2 itself once the report is checked and no blocking issue is open. Checkpoints 3 and 4 always wait for the owner. The owner's chat may add `--unattended "their exact words"` only when the owner asks for it.
- Never mark a blocking defect as minor to get past a checkpoint.
- Only the owner approves a checkpoint, one at a time, after seeing its report, with `gate.py approve`. The lead and builder are blocked from it. The owner's chat may run it only when the owner's latest message approves that checkpoint, quoting their exact words.
- List all open issues, minor ones included, at the top of each checkpoint report.

## Who does what

The lead runs on Sonnet, one session per task. The `builder` sub-agent runs on Haiku, which costs about a twentieth as much.

- **Lead:** writes the reference tests, splits tasks, checks each result and writes checkpoint reports.
- **Builder:** writes all other code and tests.
- Give the builder one task at a time, with the exact files, design section and test command. Never paste whole documents.
- Put the acceptance checks in the brief, so the builder can run every check the lead will run.
- Run one builder at a time, with no parallel builders.
- The lead checks work by running the tests and reading the diff, not by re-reading the codebase. Automatic checks come first. Read the diff only once they pass.
- The gate commits reference tests before the builder starts. After the builder finishes, `git diff` on `tests/reference/` must be empty.
- Report all problems from one review together. Send back only the failing parts, never the whole task. Minor problems do not fail a task: log them.
- The lead writes ordinary code only when the stop rule says so.

## Stop rule

- An attempt is one `gate.py start`. After two failed attempts by the builder, the lead makes one attempt. If that fails too, stop working on the problem. Record what was tried, the exact error and your best guess with `gate.py fail`.
- Continue with the next task only if it does not depend on the blocked one. Otherwise stop.
- If the gate reports that too few tasks pass first time, the briefs are the problem. Find the shared cause, fix the brief, task size or model, and record it with `gate.py retune`. A second time in the same stage, stop and ask the owner.
- A rate limit, network or sign-in error is not a failed attempt. Record it with `gate.py infra` and wait out the pause. After three in a row, stop.
- Never make a fourth attempt by loosening a test, tolerance or requirement.

## Honesty

- Do not edit, skip or weaken a reference test to make it pass. If you believe one is wrong, stop and explain why.
- Do not invent data, results, sources or benchmark values. If a download fails, say so.
- Do not tune parameters to make the evolved network win or resemble the real one.
- If a result looks too good, look for a bug before reporting it.

## Saving credits

- The whole project must stay under 500 credits, and the lead's own work counts. Spending is measured from Kiro's session files.
- Limits: 20 credits per task and 25 per session, lead and builder together. New tasks stop at 180 total in stage 1, 300 in stage 2 and 380 in stages 3 and 4. All tools stop at 400. The website team in `../metro-web` has the other 80.
- The lead's cost grows with every step and everything it has read. Combine shell commands, never poll, and never re-read a file.
- Do anything repeatable with a script, not an agent: downloads, processing, runs, exports and reports.
- Before anything long or repeated, run a small pilot and check its output and cost.
- Read only the files a task needs.
- Run the tests for the module you changed, and the full suite once at the end of each task.
- Do not print large files or full logs. Show the last 40 lines.
- Do not run evolution for longer than 10 minutes in an agent session. Long runs belong in GitHub Actions or `scripts/checkpoint-2.sh`, which `gate.py run` starts without an agent.

## Working habits

- All work goes straight to `main`, with no branches or pull requests. `gate.py run` commits and pushes to GitHub after every session, failed attempts included, and `gate.py approve` does so after an approval. Agents never commit or push.
- The GitHub repository is public. Everything not in `.gitignore` is published, including status files, reports and the owner's quoted approvals.
- `PROGRESS.md` holds only what a new session needs and cannot get from the code, `STATUS.md` or git. Keep it under 60 lines.
- Number decisions in `DECISIONS.md` D1, D2 and so on. Never reuse a number. If a decision replaces another, say so in both.
- Never commit secrets, raw downloads or files over 20 MB.
- Do not create paid resources or accounts, or add analytics.
