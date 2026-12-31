#!/usr/bin/env python3
"""Work gate. Enforces the limits in .kiro/steering/project-rules.md.

The owner runs these in a terminal (agents are blocked from them):
  gate.py run                                 work through the open stage, one fresh lead session per task
  gate.py run --unattended "the owner's words"   same, but approves checkpoints 1 and 2 itself when nothing blocks
  gate.py approve STAGE --owner-said "..."    approve one checkpoint
  gate.py budget STAGE N --owner-said "..."   change a stage's spending ceiling
  gate.py retry TASK --hint "..." --owner-said "..."   new attempts for a task that ran out, same credit cap
  gate.py retune --note "..." --owner-said "..."   second and later retunes in a stage

The lead runs these:
  gate.py status                              what is open, spent and next
  gate.py start TASK --by builder|lead        before any work on a task
  gate.py pass TASK --test "CMD"              runs CMD; ticks the task only if it exits 0
  gate.py fail TASK --why "..."               a real failure; uses up an attempt
  gate.py infra TASK --why "..."              rate limit or network; no attempt used, starts a pause
  gate.py drop TASK --why "..."               superseded; can never be started again
  gate.py issue TASK "text" [--minor]         log a defect; a blocking one reopens a finished task
  gate.py close ID --evidence "..."           close a defect
  gate.py retune --note "..."                 after the first-pass check stops work

Automatic:
  gate.py guard                               hook before every lead and builder tool call
  gate.py ready STAGE                         exit 0 if approved with no blocking issue (used by CI)

Spending is measured, never reported by agents: it is read from Kiro's own session files on this
machine and covers every session opened in this folder. Standard library only.
`run` and `approve` also commit everything and push it to GitHub (see publish). Agents never do.
State is in status/gate.json. STATUS.md and the tasks.md tick boxes are written from it: never by hand.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(os.environ.get("GATE_ROOT", Path(__file__).resolve().parent.parent))
TASKS = next(iter(sorted(ROOT.glob(".kiro/specs/*/tasks.md"))), ROOT / ".kiro/specs/missing/tasks.md")
STATE = ROOT / "status/gate.json"
STATUS = ROOT / "STATUS.md"

SESSIONS = Path(os.environ.get("GATE_SESSIONS", Path.home() / ".kiro/sessions"))
LOGS = ROOT / "status/logs"

# Credits. The owner's limit is 500 for the whole project.
HARD_STOP = 480          # every tool call is blocked from here; the rest covers the step in progress
CEILING = {1: 180, 2: 320, 3: 450, 4: 450}   # total project spend at which a stage can start no more tasks
TASK_CREDITS = 20        # per task, lead and builder together, all attempts
SESSION_CREDITS = 25     # per session: long chats are the most expensive habit
SESSION_MIN = 90         # minutes before `run` ends a session
LEAD = ["kiro-cli", "chat", "--v3", "--agent", "lead", "--effort", "medium",
        "--output-format", "stream-json", "--trust-all-tools"]
ATTEMPTS = {"builder": 2, "lead": 1}
REFERENCE_ATTEMPTS = 2   # reference tests are lead work from the start
WINDOW, MIN_FIRST_PASS = 3, 2   # of the last 3 finished builder tasks, 2 must pass first time
PAUSE_MIN = 10           # minutes, multiplied by the number of infra errors in a row

OUTAGE = re.compile(r"rate limit|throttl|network error|ClientNetworkError|SignInRequired", re.I)
OWNER_ONLY = re.compile(r"gate\.py\W+(approve|budget|run|retry)\b|gate\.py\W.*--owner-said", re.S)
GATE_CMD = re.compile(r"(python3? )?(\./)?scripts/gate\.py (status|pass|fail|infra|issue)\b[^;&|`$<>\n]*")
DANGER = re.compile(r"\bsudo\b|git push.*(--force|\s-f\b)|git reset --hard|git clean|gh repo (create|delete)"
                    r"|\bkiro-cli\b|\brm\s(?:[^;&|\n]*\s)?['\"]?(?:/(?!tmp/[\w.-]|dev/null|" + re.escape(str(ROOT).lstrip("/"))
                    + r"/[\w.-])|~|\$|\S*\.\.(?:/|\s|$))")
AGENT_COMMIT = re.compile(r"(?:^|[;&|(]\s*)git\s+(?:-\S+\s+(?:\S+\s+)?)?(commit|push)\b")
STATE_WRITE = re.compile(r">\s*\S*gate\.json|\b(sed\s+-\w*i|tee|rm|mv|cp|truncate|dd|git (checkout|restore)|open)\b[^;&|\n]*gate\.json")
MAX_FILE = 20_000_000    # bytes; larger files are never committed
SECRET_NAME = re.compile(r"(^|/)(\.env(\.(?!example$)[^/]*)?|id_(rsa|ed25519)|credentials\.json|[^/]*\.(pem|key))$")
SECRET_TEXT = r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY"
PROTECTED = (".git/", "status/", "STATUS.md", "scripts/gate.py", "scripts/test_gate.py", ".kiro/agents/", ".kiro/steering/", ".kiro/limits.json")

UNATTENDED_STAGES = (1, 2)   # an unattended run never approves any other checkpoint
MIN_FREE_GB = float(os.environ.get("GATE_MIN_FREE_GB", 5))   # `run` waits until the disk has this much free

# Another project can set its own limits in .kiro/limits.json, for example {"HARD_STOP": 95, "CEILING": {"1": 50}}
if (_limits := ROOT / ".kiro/limits.json").exists():
    _l = json.loads(_limits.read_text())
    HARD_STOP = _l.get("HARD_STOP", HARD_STOP)
    CEILING = {int(k): v for k, v in _l.get("CEILING", CEILING).items()}
    TASK_CREDITS = _l.get("TASK_CREDITS", TASK_CREDITS)
    UNATTENDED_STAGES = tuple(_l.get("UNATTENDED_STAGES", UNATTENDED_STAGES))

UNATTENDED = "(unattended, report not read by the owner) "

LINE = re.compile(r"^\s*- \[[ x]\] (\d+(?:\.\d+)?)\.? (.*)")


class Refused(Exception):
    pass


def need(ok, msg):
    if not ok:
        raise Refused(msg)


def spending() -> dict:
    """Credits per Kiro session opened in this folder, sub-agents included."""
    need(SESSIONS.is_dir(), f"cannot measure spending: {SESSIONS} is missing")
    out = {}
    for f in SESSIONS.glob("*/sess_*/session.json"):
        try:
            paths = [Path(p) for p in json.loads(f.read_text()).get("workspacePaths", [])]
        except (OSError, ValueError):
            continue
        if not any(p == ROOT or ROOT in p.parents for p in paths):
            continue
        out[f.parent.name] = 0.0
        try:
            lines = (f.parent / "messages.jsonl").read_text().splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"creditSplit"' not in line:
                continue
            try:
                p = json.loads(line)["payload"]
            except (ValueError, KeyError):
                continue
            if p.get("type") == "session_metadata" and p.get("key") == "creditSplit":
                out[f.parent.name] = float(sum(p["value"].values()))   # a running total
                break
    return out


def total() -> float:
    return sum(spending().values())


def read_tasks() -> dict:
    """Leaf tasks in file order. A parent's _Needs_ line applies to all its subtasks."""
    tasks, needs, stage, cur = {}, {}, 0, None
    for line in TASKS.read_text().splitlines():
        if m := re.match(r"## Stage (\d+)", line):
            stage = int(m[1])
        elif line.startswith("## "):
            stage, cur = 0, None
        elif m := LINE.match(line):
            cur = m[1]
            tasks[cur] = {"stage": stage, "title": m[2], "ref": "**Reference:**" in m[2]}
        elif "**Checkpoint" in line:
            cur = None
        elif cur and (m := re.search(r"_Needs: ([\d., ]+)_", line)):
            needs[cur.split(".")[0]] = re.findall(r"\d+(?:\.\d+)?", m[1])
    parents = {t.split(".")[0] for t in tasks if "." in t}
    leaves = {}
    for t, v in tasks.items():
        if t in parents:
            continue
        own = list(needs.get(t, []))
        if "." in t:
            own += needs.get(t.split(".")[0], [])
            own += [x for x in leaves if x.split(".")[0] == t.split(".")[0]]
        out = []
        for d in own:
            out += [x for x in tasks if x.startswith(d + ".")] if d in parents else [d]
        for d in out:
            need(d in tasks, f"tasks.md: task {t} needs unknown task {d}")
        v["needs"] = list(dict.fromkeys(out))
        leaves[t] = v
    return leaves


def load() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"tasks": {}, "issues": [], "approvals": {}, "budgets": {}, "retunes": [],
            "infra_row": 0, "pause_until": 0, "finished": [], "active": None}


def rec(st, t):
    return st["tasks"].setdefault(t, {"status": "todo", "builder": 0, "lead": 0, "fails": 0,
                                      "credits": 0.0, "log": []})


def blocking(st, task=None):
    return [i for i in st["issues"] if i["open"] and not i["minor"] and task in (None, i["task"])]


def ceiling(st, stage):
    return st["budgets"].get(str(stage), {}).get("credits", CEILING.get(stage, max(CEILING.values())))


def task_spend(st, t, now):
    r = rec(st, t)
    return r["credits"] + (now - r["start_total"] if st["active"] == t else 0)


def open_window(st):
    w = st["finished"][-WINDOW:]
    return len(w) == WINDOW and sum(w) < MIN_FIRST_PASS


def refusal(st, tasks, t, by, now):
    """Raise Refused if task t may not start now."""
    v, r = tasks[t], rec(st, t)
    need(st["active"] is None, f"task {st['active']} is still running: record pass, fail or infra first")
    need(r["status"] != "dropped", f"task {t} was dropped")
    need(r["status"] != "done", f"task {t} is already done. To rework it, log an issue first")
    need(v["stage"], f"task {t} is not in a stage")
    if v["stage"] > 1:
        need(str(v["stage"] - 1) in st["approvals"], f"the owner has not approved checkpoint {v['stage'] - 1}")
    for i in blocking(st):
        need(tasks.get(i["task"], v)["stage"] >= v["stage"],
             f"issue {i['id']} blocks an earlier stage: {i['text']}")
    for d in v["needs"]:
        need(rec(st, d)["status"] == "done", f"task {t} needs task {d}, which is not done")
        need(not blocking(st, d), f"task {t} needs task {d}, which has a blocking issue")
    wait = st["pause_until"] - time.time()
    need(wait <= 0, f"paused after a rate limit or network error: {math.ceil(wait / 60)} min left")
    if v["ref"]:
        need(by == "lead", f"task {t} is a reference test: only the lead writes it")
        need(r["lead"] < REFERENCE_ATTEMPTS, f"task {t} has used its attempts: stop and report")
    else:
        need(r[by] < ATTEMPTS[by], f"the {by} has used its {ATTEMPTS[by]} attempts at task {t}")
        need(by == "builder" or r["builder"] >= ATTEMPTS["builder"],
             f"the builder still has attempts left at task {t}")
    need(r["credits"] < TASK_CREDITS, f"task {t} has used its {TASK_CREDITS} credits: split it or stop")
    limit = ceiling(st, v["stage"])
    need(now < limit, f"the project has used {now:.1f} credits; stage {v['stage']} stops at {limit:g}: ask the owner")
    need(by == "lead" or not open_window(st),
         "too few recent tasks passed first time: fix the brief or task size, then run `retune`")


def finish(st, t):
    need(st["active"] == t, f"task {t} is not running")
    r = rec(st, t)
    r["credits"] = task_spend(st, t, total())
    st["active"] = None
    return r


def log(r, kind, text):
    r["log"].append({"at": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, "text": text})


def act(a, st, tasks):
    t = getattr(a, "task", None)
    need(t is None or t in tasks, f"unknown task {t} (use a subtask id such as 2.1 where there is one)")
    stage = getattr(a, "stage", None)
    need(stage is None or stage in {v["stage"] for v in tasks.values()} - {0}, f"unknown stage {stage}")
    for field in ("hint", "why", "note", "evidence", "owner_said", "text"):
        value = getattr(a, field, None)
        need(value is None or value.strip(), f"{field} must not be empty")
    if a.cmd == "start":
        now = total()
        refusal(st, tasks, t, a.by, now)
        r = rec(st, t)
        r["start_total"] = now
        r[a.by] += 1
        r["by"] = a.by
        r["status"], st["active"] = "running", t
        log(r, "start", a.by)
    elif a.cmd == "pass":
        need(st["active"] == t, f"task {t} is not running")
        code = subprocess.run(a.test, shell=True, cwd=ROOT).returncode
        need(code == 0, f"the test command exited {code}: task {t} is not done. Fix it or record `fail`")
        r = finish(st, t)
        r["status"] = "done"
        if not tasks[t]["ref"]:
            st["finished"].append(r["fails"] == 0)
        st["infra_row"] = 0
        log(r, "pass", a.test)
    elif a.cmd == "fail":
        r = finish(st, t)
        r["status"] = "todo"
        r["fails"] += 1
        st["infra_row"] = 0
        log(r, "fail", a.why)
    elif a.cmd == "infra":
        r = finish(st, t)
        r["status"] = "todo"
        r[r["by"]] -= 1
        st["infra_row"] += 1
        st["pause_until"] = time.time() + 60 * PAUSE_MIN * st["infra_row"]
        log(r, "infra", a.why)
    elif a.cmd == "drop":
        need(st["active"] != t, f"task {t} is running")
        r = rec(st, t)
        need(r["status"] != "done", f"task {t} is already done")
        r["status"] = "dropped"
        log(r, "drop", a.why)
    elif a.cmd == "issue":
        i = {"id": len(st["issues"]) + 1, "task": t, "text": a.text, "minor": a.minor, "open": True}
        st["issues"].append(i)
        r = rec(st, t)
        if not a.minor and r["status"] == "done":   # rework: new attempts, same credit cap
            r.update(status="todo", builder=0, lead=0, fails=0)
        log(r, "issue", a.text)
        print(f"issue {i['id']} logged")
    elif a.cmd == "close":
        i = next((i for i in st["issues"] if i["id"] == a.id and i["open"]), None)
        need(i, f"no open issue {a.id}")
        need(i["minor"] or rec(st, i["task"])["status"] in ("done", "dropped"),
             f"task {i['task']} must pass again before issue {a.id} can close")
        i.update(open=False, evidence=a.evidence)
    elif a.cmd == "retune":
        need(open_window(st), "nothing to retune")
        s = max((v["stage"] for k, v in tasks.items() if rec(st, k)["status"] == "done"), default=1)
        need(a.owner_said or s not in [x["stage"] for x in st["retunes"]],
             f"already retuned once in stage {s}: stop and ask the owner (--owner-said)")
        st["retunes"].append({"stage": s, "note": a.note, "owner_said": a.owner_said})
        st["finished"] = []
    elif a.cmd == "approve":
        s = str(a.stage)
        need(s not in st["approvals"], f"checkpoint {s} is already approved")
        need(a.stage == 1 or str(a.stage - 1) in st["approvals"], f"checkpoint {a.stage - 1} comes first")
        left = [k for k, v in tasks.items() if v["stage"] == a.stage and rec(st, k)["status"] not in ("done", "dropped")]
        need(not left, f"unfinished tasks: {', '.join(left)}")
        bad = blocking(st)
        need(not bad, "open blocking issues: " + "; ".join(f"{i['id']} {i['text']}" for i in bad))
        rep = ROOT / f"reports/stage-{s}.md"
        need(rep.exists(), f"{rep.relative_to(ROOT)} is missing")
        st["approvals"][s] = {"owner_said": a.owner_said, "at": time.strftime("%Y-%m-%d %H:%M"),
                              "report_sha256": hashlib.sha256(rep.read_bytes()).hexdigest()}
    elif a.cmd == "budget":
        need(st["active"] is None, "a task is running: finish it before changing the budget")
        need(a.credits <= max(CEILING.values()), f"the most a stage can have is {max(CEILING.values())}")
        st["budgets"][str(a.stage)] = {"credits": a.credits, "owner_said": a.owner_said}
    elif a.cmd == "retry":
        r = rec(st, t)
        need(r["status"] == "todo", f"task {t} is {r['status']}")
        r.update(builder=0, lead=0)
        log(r, "hint", a.hint)
    elif a.cmd == "ready":
        need(str(a.stage) in st["approvals"], f"checkpoint {a.stage} is not approved")
        need(not blocking(st), "there are open blocking issues")


def reopen(st) -> bool:
    """A task that passed while a blocking issue on it is still open needs rework: new attempts, same credit cap."""
    todo = {i["task"] for i in blocking(st) if rec(st, i["task"])["status"] == "done"}
    for t in todo:
        rec(st, t).update(status="todo", builder=0, lead=0, fails=0)
        log(rec(st, t), "reopen", "passed with a blocking issue still open")
    return bool(todo)


def startable(st, tasks, now) -> list:
    out = []
    for t in tasks:
        for by in ("builder", "lead"):
            try:
                refusal(st, tasks, t, by, now)
                out.append((t, by))
                break
            except Refused:
                pass
    return out


def guard(event: dict) -> None:
    """Raise Refused to block a tool call."""
    args = event.get("tool_input") or {}
    cmd = str(args.get("command", "")).strip()
    need(not OWNER_ONLY.search(cmd), "only the owner may run that, in their own terminal")
    need(not DANGER.search(cmd), "this command is not allowed")
    need(not AGENT_COMMIT.search(cmd), "gate.py commits and pushes for you after the session. Carry on without it")
    writes = re.search(r"write|replace|delete|append|create|move", event.get("tool_name", ""))
    st = load()
    if writes:
        path = Path(os.path.normpath(ROOT / str(args.get("path", ""))))
        need(path == ROOT or ROOT in path.parents, "write only inside the project folder")
        rel = str(path.relative_to(ROOT))
        need(not rel.startswith(PROTECTED), f"{rel} is protected")
        ref = st["active"] and read_tasks()[st["active"]]["ref"]
        need(ref or not rel.startswith("tests/reference/"), "reference tests may change only in a reference task")
    need(not STATE_WRITE.search(cmd), "gate.json may be read but not changed")
    by_session = spending()
    now = sum(by_session.values())
    need(now < HARD_STOP, f"project budget reached ({now:.0f} credits). Stop now and use no more tools")
    if GATE_CMD.fullmatch(cmd):
        return   # always possible to record how a task ended
    mine = by_session.get(event.get("session_id"), 0)
    need(mine < SESSION_CREDITS, f"this session has used {mine:.0f} credits. Record the task result with gate.py, then stop")
    if st["active"]:
        used = task_spend(st, st["active"], now)
        need(used < TASK_CREDITS, f"task {st['active']} has used {used:.0f} credits. Record it with `gate.py fail`, then stop")


def brief(st, tasks, t=None, stage=None) -> str:
    """What every session would otherwise spend steps looking up."""
    text = TASKS.read_text()
    if t:
        top = t.split(".")[0]
        block = re.search(rf"^- \[[ x]\] {top}\. .*?(?=^- \[|^## |\Z)", text, re.M | re.S)[0]
    else:
        block = re.search(rf"^- \[[ x]\] \*\*Checkpoint {stage}\..*?(?=^- \[|^## |\Z)", text, re.M | re.S)[0]
    design = TASKS.with_name("design.md")
    heads = [f"{n}: {x}" for n, x in enumerate(design.read_text().splitlines(), 1) if x.startswith("#")]
    issues = [f"- {i['id']} {'minor' if i['minor'] else 'BLOCKING'}, task {i['task']}: {i['text']}"
              for i in st["issues"] if i["open"] and (stage or i["task"] == t)]
    fails = [f"- {e['text']}" for e in rec(st, t)["log"] if e["kind"] == "fail"] if t else []
    hints = [f"- {e['text']}" for e in rec(st, t)["log"] if e["kind"] == "hint"] if t else []
    return "\n".join([
        "", "Everything below is current, so do not look it up again.", "", block.strip(), "",
        "Open issues:", *(issues or ["none"]), "Earlier failures:", *(fails or ["none"]),
        *(["Follow this advice from the owner's review:", *hints] if hints else []), "",
        f"Spec folder: {TASKS.parent.relative_to(ROOT)} (requirements.md, design.md). Lines in design.md:", *heads])


def sweep(mark: str) -> None:
    """Stop programs a finished session left running, such as test workers. Only its own carry the mark."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        left = 0
        for d in Path("/proc").glob("[0-9]*"):
            try:
                if f"GATE_SESSION={mark}".encode() in (d / "environ").read_bytes().split(b"\0"):
                    os.kill(int(d.name), sig)
                    left += 1
            except OSError:
                pass
        if not left:
            return
        time.sleep(3)


def session(prompt: str, name: str) -> str:
    """Run one lead session and return 'ok', 'outage' or 'died'."""
    LOGS.mkdir(parents=True, exist_ok=True)
    log_file = LOGS / f"{time.strftime('%m%d-%H%M%S')}-{name}.jsonl"
    mark = uuid.uuid4().hex
    with open(log_file, "w") as f:
        p = subprocess.Popen(LEAD + [prompt], cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f,
                             stderr=subprocess.STDOUT, start_new_session=True,
                             env={**os.environ, "GATE_SESSION": mark})
        try:
            p.wait(SESSION_MIN * 60)
        except BaseException as e:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait()
            if not isinstance(e, subprocess.TimeoutExpired):
                raise
        finally:
            sweep(mark)
    lines = log_file.read_text().splitlines()
    ended = any('"type":"runFinished"' in x and '"status":"success"' in x for x in lines[-5:])
    if ended:
        return "ok"
    return "outage" if OUTAGE.search("\n".join(lines[-5:])) else "died"


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, text=True, capture_output=True, timeout=300,
                          stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})


def publish(message: str) -> None:
    """Commit everything and push it. A failure is printed and never stops the work: the next call retries."""
    if not (ROOT / ".git").exists():
        return
    try:
        p = git("add", "-A")
        need(p.returncode == 0, p.stderr)
        staged = git("diff", "--cached", "--name-only", "--diff-filter=d", "-z").stdout.split("\0")[:-1]
        leaks = set(git("grep", "--cached", "-lzE", "-e", SECRET_TEXT).stdout.split("\0"))
        for f in staged:
            path = ROOT / f
            big = path.is_file() and not path.is_symlink() and path.stat().st_size > MAX_FILE
            if big or f in leaks or SECRET_NAME.search(f):
                p = git("reset", "-q", "--", f)
                need(p.returncode == 0, p.stderr)
                print(f"NOT COMMITTED: {f} ({'over 20 MB' if big else 'looks like a secret'})", flush=True)
        if git("diff", "--cached", "--quiet").returncode:
            p = git("commit", "-q", "-m", message)
            need(p.returncode == 0, p.stderr or p.stdout)
        if git("remote", "get-url", "origin").returncode:
            return
        p = git("fetch", "-q", "origin")
        need(p.returncode == 0, p.stderr)
        if git("rev-parse", "-q", "--verify", "origin/main").returncode == 0:   # nightly runs push here too
            p = git("rebase", "--autostash", "origin/main")
            if p.returncode:
                git("rebase", "--abort")
                raise Refused("GitHub has changes that conflict with the local ones: " + p.stderr)
        p = git("push", "-q", "origin", "HEAD:main")
        need(p.returncode == 0, p.stderr)
    except (Refused, OSError, subprocess.SubprocessError) as e:
        print(f"NOT PUSHED, work continues and the next step retries: {str(e).strip()[-400:]}", flush=True)


def run(unattended=None) -> int:
    LOGS.mkdir(parents=True, exist_ok=True)
    lock = open(LOGS / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("STOPPED: another run is already working in this folder.")
        return 1
    idle = outages = 0
    checked, stale = set(), set()   # unattended: stages whose report passed a check, or needs redoing
    message = "Save work so far"
    while True:
        tasks, st = read_tasks(), load()
        if st["active"]:    # the session ended, or the machine stopped, before a result was recorded
            kind = "infra" if outages else "fail"
            if main([kind, st["active"], "--why", "the session ended without recording a result"]):
                return 1
            continue
        if shutil.disk_usage(ROOT).free < MIN_FREE_GB * 1e9:
            print(f"{time.strftime('%H:%M')} waiting: the disk has less than {MIN_FREE_GB:g} GB free", flush=True)
            while shutil.disk_usage(ROOT).free < MIN_FREE_GB * 1e9:
                time.sleep(30)
        if reopen(st):
            save(st, tasks)
        if message.startswith("Task "):
            t = message.split()[1]
            r = rec(st, t)
            end = "done" if r["status"] == "done" else r["log"][-1]["kind"] if r["log"] else "nothing recorded"
            message = f"Task {t} ({end}): {tasks[t]['title'][:60]}"
        publish(message)
        message = "Save work so far"
        if outages >= 3 or st["infra_row"] >= 3:
            print("STOPPED: three rate limit or network errors in a row. Try again later.")
            if st["infra_row"]:
                st["infra_row"] = 0
                save(st, tasks)
            return 1
        wait = max(st["pause_until"] - time.time(), 0)
        if wait:
            print(f"pausing {wait / 60:.0f} min")
            time.sleep(wait)
        now = total()
        if todo := startable(st, tasks, now):
            t, by = todo[0]
            prompt = (f"Do task {t} and nothing else, as attempt by the {by}. Follow the lead steps. "
                      "Stop once gate.py has recorded the result.\n" + brief(st, tasks, t=t))
            name, message = f"task-{t}", f"Task {t}"
        else:
            stage = next((s for s in sorted(CEILING) if str(s) not in st["approvals"]), None)
            left = [t for t, v in tasks.items() if v["stage"] == stage and rec(st, t)["status"] not in ("done", "dropped")]
            report = ROOT / f"reports/stage-{stage}.md"
            alone = bool(unattended) and stage in UNATTENDED_STAGES
            if alone and stage in checked and report.exists() and not left and not blocking(st):
                if main(["approve", str(stage), "--owner-said", UNATTENDED + unattended]):
                    return 1
                continue
            if stage is None or left or blocking(st) or (report.exists() and not alone) or now >= HARD_STOP:
                print(status_text(st, tasks, now))
                print("STOPPED: " + ("everything is approved." if stage is None else
                      f"checkpoint {stage} is ready for you: read {report.relative_to(ROOT)}."
                      if report.exists() and not left and not blocking(st) else "nothing can start. See above."))
                return 0
            script = ROOT / f"scripts/checkpoint-{stage}.sh"    # long runs cost no credits here
            redo = not report.exists() or stage in stale
            if redo and script.exists() and subprocess.run(["bash", str(script)], cwd=ROOT).returncode:
                print(f"STOPPED: {script.relative_to(ROOT)} failed.")
                return 1
            prompt = f"All tasks of stage {stage} are done. Write the checkpoint {stage} report and stop.\n" + brief(st, tasks, stage=stage)
            if alone:
                prompt = ("The owner is asleep and nobody will read this report before the next stage starts, so you are "
                          "the last check. If the report already exists, check it against the results and correct it. For "
                          "anything that makes a result wrong or implausible or breaks a requirement, run `python3 "
                          "scripts/gate.py issue TASK \"text\"` against the task that must fix it. That holds the next "
                          "stage back. Never approve or fix anything yourself.\n") + prompt
            name, message = f"checkpoint-{stage}", f"Checkpoint {stage} report"
        print(f"{time.strftime('%H:%M')} {name}, {now:.1f} credits used so far", flush=True)
        before = STATE.read_text() if STATE.exists() else ""
        result = session(prompt, name)
        if name.startswith("checkpoint"):
            if blocking(load()):
                stale.add(stage)
            elif result == "ok" and report.exists():
                checked.add(stage)
                stale.discard(stage)
        outages = outages + 1 if result == "outage" else 0
        after = STATE.read_text() if STATE.exists() else ""
        if outages:
            if not load()["active"]:
                time.sleep(60 * PAUSE_MIN * outages)
        elif before == after and not (result == "ok" and name.startswith("checkpoint") and report.exists()):
            idle += 1
            if idle >= 2:
                print("STOPPED: two sessions in a row recorded nothing. See status/logs/.")
                return 1
        else:
            idle = 0


def status_text(st, tasks, now) -> str:
    out = ["# Status", "", "Written by `scripts/gate.py`. Do not edit.", "",
           f"Credits used: {now:.1f}. Hard stop at {HARD_STOP}.", ""]
    for s in sorted({v["stage"] for v in tasks.values()} - {0}):
        ids = [t for t, v in tasks.items() if v["stage"] == s]
        done = sum(rec(st, t)["status"] in ("done", "dropped") for t in ids)
        ok = "approved" if str(s) in st["approvals"] else "not approved"
        if st["approvals"].get(str(s), {}).get("owner_said", "").startswith(UNATTENDED):
            ok = "approved unattended: please read the report"
        out.append(f"- Stage {s}: {done}/{len(ids)} tasks, tasks used {sum(rec(st, t)['credits'] for t in ids):.1f}, "
                   f"stops at {ceiling(st, s):g} total, {ok}")
    out += ["", f"Running: {st['active'] or 'nothing'}", ""]
    ready = [f"{t} ({by})" for t, by in startable(st, tasks, now)]
    out += [f"Can start now: {', '.join(ready) or 'nothing'}", "", "## Open issues", ""]
    out += [f"- {i['id']} [{'minor' if i['minor'] else 'BLOCKING'}] task {i['task']}: {i['text']}"
            for i in st["issues"] if i["open"]] or ["None"]
    out += ["", "## Failed attempts", ""]
    out += [f"- task {t}, {e['at']}: {e['text']}" for t, r in st["tasks"].items() if r["status"] != "done"
            for e in r["log"] if e["kind"] == "fail"] or ["None"]
    return "\n".join(out) + "\n"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def tick(st, tasks):
    out = []
    for line in TASKS.read_text().splitlines(keepends=True):
        done = None
        if m := LINE.match(line):
            kids = [t for t in tasks if t == m[1] or t.startswith(m[1] + ".")]
            done = all(rec(st, t)["status"] == "done" for t in kids)
        elif m := re.match(r"- \[[ x]\] \*\*Checkpoint (\d+)", line):
            done = m[1] in st["approvals"]
        out.append(line if done is None else re.sub(r"\[[ x]\]", "[x]" if done else "[ ]", line, count=1))
    if (text := "".join(out)) != TASKS.read_text():
        write(TASKS, text)


def save(st, tasks):
    write(STATE, json.dumps(st, indent=1) + "\n")
    tick(st, tasks)
    write(STATUS, status_text(st, tasks, total()))


def credits(s):
    n = float(s)
    if not (math.isfinite(n) and n >= 0):
        raise argparse.ArgumentTypeError("credits must be 0 or more")
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n in ("status", "guard"):
        sub.add_parser(n)
    sub.add_parser("run").add_argument("--unattended", metavar="OWNER_SAID")
    c = {n: sub.add_parser(n) for n in ("start", "pass", "fail", "infra", "drop", "issue")}
    for p in c.values():
        p.add_argument("task")
    c["start"].add_argument("--by", choices=("builder", "lead"), required=True)
    c["pass"].add_argument("--test", required=True)
    for n in ("fail", "infra", "drop"):
        c[n].add_argument("--why", required=True)
    c["issue"].add_argument("text")
    c["issue"].add_argument("--minor", action="store_true")
    p = sub.add_parser("close")
    p.add_argument("id", type=int)
    p.add_argument("--evidence", required=True)
    p = sub.add_parser("retry")
    p.add_argument("task")
    p.add_argument("--hint", required=True)
    p.add_argument("--owner-said", required=True)
    p = sub.add_parser("retune")
    p.add_argument("--note", required=True)
    p.add_argument("--owner-said", default=None)
    for n in ("approve", "budget", "ready"):
        p = sub.add_parser(n)
        p.add_argument("stage", type=int)
        if n == "budget":
            p.add_argument("credits", type=credits)
        if n != "ready":
            p.add_argument("--owner-said", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        if a.unattended is not None and not a.unattended.strip():
            ap.error("--unattended needs the owner's words")
        return run(a.unattended)
    if a.cmd == "guard":     # exit 2 blocks the call; an error in here must block too
        try:
            guard(json.load(sys.stdin))
            return 0
        except Exception as e:
            print(f"BLOCKED: {e}", file=sys.stderr)
            return 2
    try:
        tasks, st = read_tasks(), load()
        act(a, st, tasks)
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr)
        return 1
    if a.cmd == "ready":
        return 0
    if a.cmd == "status":
        print(status_text(st, tasks, total()))
    else:
        save(st, tasks)
        if a.cmd == "approve":
            publish(f"Approve checkpoint {a.stage}")
        print(f"ok: {a.cmd}. {total():.1f} credits used")
    return 0


if __name__ == "__main__":
    sys.exit(main())
