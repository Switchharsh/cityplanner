"""python3 -m unittest scripts/test_gate.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = ".kiro/specs/metro-evolver/tasks.md"


class Gate(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / SPEC).parent.mkdir(parents=True)
        text = (HERE.parent / SPEC).read_text().replace("[x]", "[ ]")
        (self.root / SPEC).write_text(text)
        shutil.copy(HERE.parent / SPEC.replace("tasks", "design"), (self.root / SPEC).parent)
        self.sessions = self.root / "kiro"
        self.spend(0)

    def spend(self, credits, name="sess_a", folder=None):
        d = self.sessions / "x" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "session.json").write_text(json.dumps({"workspacePaths": [str(folder or self.root)]}))
        split = {"type": "session_metadata", "key": "creditSplit",
                 "value": {"main": credits, "delegated": 0, "auxiliary": 0}}
        (d / "messages.jsonl").write_text(json.dumps({"payload": split}) + "\n" + '{"payload": {"type": "x"}}\n')

    def guard(self, tool="execute_bash", session="sess_a", **args):
        return subprocess.run([sys.executable, HERE / "gate.py", "guard"], text=True, capture_output=True,
                              input=json.dumps({"tool_name": tool, "tool_input": args, "session_id": session}),
                              env=self.env()).returncode

    def env(self):
        return {**os.environ, "GATE_ROOT": str(self.root), "GATE_SESSIONS": str(self.sessions), "GATE_MIN_FREE_GB": "0",
                "PATH": f"{self.root}/bin:{os.environ['PATH']}"}

    def run_gate(self, *args):
        return subprocess.run([sys.executable, HERE / "gate.py", *map(str, args)], text=True,
                              capture_output=True, env=self.env())

    def ok(self, *args):
        p = self.run_gate(*args)
        self.assertEqual(p.returncode, 0, p.stderr)

    def no(self, why, *args):
        p = self.run_gate(*args)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(why, p.stderr)

    def do(self, task, by="builder", fails=0):
        for _ in range(fails):
            self.ok("start", task, "--by", by)
            self.ok("fail", task, "--why", "x")
        self.ok("start", task, "--by", by)
        self.ok("pass", task, "--test", "true")

    def stage1(self):
        for t in ("1", "2.1", "2.2", "3.1", "3.2", "3.3", "4", "5.1", "5.2", "6"):
            self.do(t, "lead" if t in ("2.1", "5.1") else "builder")

    def unpause(self):
        f = self.root / "status/gate.json"
        st = json.loads(f.read_text())
        st["pause_until"] = 0
        f.write_text(json.dumps(st))

    def test_order_roles_and_single_run(self):
        self.no("needs task 1", "start", "3.1", "--by", "builder")
        self.ok("start", "1", "--by", "builder")
        self.no("still running", "start", "1", "--by", "builder")
        self.no("exited 1", "pass", "1", "--test", "false")
        self.ok("pass", "1", "--test", "true")
        self.assertIn("- [x] 1. Set up", (self.root / SPEC).read_text())
        self.no("already done", "start", "1", "--by", "builder")
        self.no("only the lead", "start", "2.1", "--by", "builder")
        self.no("unknown task", "start", "2", "--by", "builder")

    def test_attempts(self):
        self.no("still has attempts", "start", "1", "--by", "lead")
        for by in ("builder", "builder", "lead"):
            self.ok("start", "1", "--by", by)
            self.ok("fail", "1", "--why", "x")
        self.no("attempts", "start", "1", "--by", "builder")
        self.no("attempts", "start", "1", "--by", "lead")

    def test_infra_pauses_without_using_an_attempt(self):
        for _ in range(3):
            self.ok("start", "1", "--by", "builder")
            self.ok("infra", "1", "--why", "rate limit")
            self.no("paused", "start", "1", "--by", "builder")
            self.unpause()
        self.do("1")

    def test_credit_limits(self):
        self.ok("start", "1", "--by", "builder")
        self.spend(12)
        self.ok("fail", "1", "--why", "x")
        self.ok("start", "1", "--by", "builder")
        self.spend(9, "sess_b")
        self.spend(400, "sess_other", "/somewhere/else")
        self.ok("fail", "1", "--why", "x")
        self.no("20 credits", "start", "1", "--by", "lead")

    def test_stage_ceiling(self):
        self.do("1")
        self.spend(181)
        self.no("ask the owner", "start", "3.1", "--by", "builder")
        self.no("the most a stage", "budget", 1, 600, "--owner-said", "more")
        self.ok("budget", 1, 200, "--owner-said", "a bit more")
        self.ok("start", "3.1", "--by", "builder")

    def test_guard(self):
        ok = "python3 scripts/gate.py fail 1 --why 'too big'"
        for cmd in ("ls", "cat status/gate.json; ls", "grep x status/gate.json | head",
                    "rm -f /tmp/t.py", "rm -rf build dist", f"rm {self.root}/a", "rm x 2> /dev/null"):
            self.assertEqual(self.guard(command=cmd), 0, cmd)
        for cmd in ("sudo ls", "python3 scripts/gate.py approve 1 --owner-said yes", "echo 1 > status/gate.json",
                    "scripts/gate.py retune --note x --owner-said ok", "rm -rf ~/x", "rm -rf /", "rm -rf /tmp", "rm a /home/x",
                    "rm -r /tmp/../home", "rm -rf ../x", "rm -rf $HOME", "rm -rf /tmp/*", "cd a; rm /etc/x",
                    "gate.py retry 1 --hint x --owner-said y"):
            self.assertEqual(self.guard(command=cmd), 2, cmd)
        for path, code in (("src/a.py", 0), ("/etc/x", 2), ("../x", 2), ("scripts/gate.py", 2),
                           ("tests/reference/a.py", 2)):
            self.assertEqual(self.guard("fs_write", path=path), code, path)
        self.ok("start", "1", "--by", "builder")
        self.spend(21)
        self.assertEqual(self.guard(session="sess_b", command="ls"), 2)       # task limit
        self.assertEqual(self.guard(command=ok), 0)
        self.assertEqual(self.guard(command=ok + "; ls"), 2)
        self.ok("fail", "1", "--why", "x")
        self.assertEqual(self.guard(session="sess_b", command="ls"), 0)
        self.spend(26)
        self.assertEqual(self.guard(command="ls"), 2)                          # session limit
        self.spend(480)
        self.assertEqual(self.guard(session="sess_b", command=ok), 2)          # project limit
        shutil.rmtree(self.sessions)
        self.assertEqual(self.guard(command="ls"), 2)                          # no meter, no work

    def fake_kiro(self, body):
        f = self.root / "bin/kiro-cli"
        f.parent.mkdir(exist_ok=True)
        f.write_text("#!/bin/bash\necho x >> calls\n" + body)
        f.chmod(0o755)

    def test_run_stops_on_its_own(self):
        self.fake_kiro("true")
        self.no("", "run")
        self.assertEqual((self.root / "calls").read_text(), "x\n" * 2)
        gate = f"{sys.executable} {HERE}/gate.py"
        # a session that starts a task and dies uses up attempts, then the run ends
        self.fake_kiro(f"{gate} start 1 --by builder || {gate} start 1 --by lead")
        self.ok("run")
        self.assertEqual((self.root / "calls").read_text(), "x\n" * 5)
        self.no("attempts", "start", "1", "--by", "lead")

    def test_run_stops_at_checkpoint(self):
        self.stage1()
        self.fake_kiro("mkdir -p reports; echo r > reports/stage-1.md")
        p = self.run_gate("run")
        self.assertIn("checkpoint 1 is ready", p.stdout)
        self.assertEqual((self.root / "calls").read_text(), "x\n")

    def sh(self, cmd):
        return subprocess.run(cmd, shell=True, cwd=self.root, text=True, capture_output=True, check=True).stdout

    def test_commits_and_pushes(self):
        self.sh("git init -q -b main . && git init -q --bare -b main remote.git && git remote add origin remote.git"
                " && git config user.name t && git config user.email t@example.com"
                " && printf 'remote.git/\nkiro/\nother/\n' > .gitignore")
        gate = f"{sys.executable} {HERE}/gate.py"
        token = "ghp_" + "a" * 36
        self.fake_kiro(f"echo {token} > notes.txt; echo x > .env; echo x > .env.example; echo ok > 'my file.py'\n"
                       f"truncate -s 21M big.bin\n{gate} start 1 --by builder && {gate} fail 1 --why x")
        p = self.run_gate("run")
        files = self.sh("git ls-tree -r --name-only origin/main")
        for f in ("my file.py", ".env.example", "status/gate.json", "STATUS.md"):
            self.assertIn(f, files)
        for f in ("notes.txt", ".env\n", "big.bin"):
            self.assertNotIn(f, files)
        self.assertIn("NOT COMMITTED: notes.txt", p.stdout)
        self.assertIn("Task 1 (fail): Set up the project", self.sh("git -C remote.git log --format=%s"))
        # GitHub moves ahead (nightly run), and the next push keeps both sides
        self.sh("rm notes.txt .env big.bin && git clone -q remote.git other && cd other && echo n > nightly"
                " && git add nightly && git -c user.name=n -c user.email=n@example.com commit -qm nightly && git push -q")
        self.sh("echo mine > mine")
        self.run_gate("run")
        self.assertIn("nightly", self.sh("git ls-tree -r --name-only origin/main"))
        self.assertIn("mine", self.sh("git -C remote.git ls-tree -r --name-only main"))
        # a dead remote does not lose work
        self.sh("git remote set-url origin missing.git && echo z > later")
        self.assertIn("NOT PUSHED", self.run_gate("run").stdout)
        self.assertIn("later", self.sh("git ls-tree -r --name-only HEAD"))
        for cmd in ("git commit -m x", "cd a && git push", "git -C . commit -m x"):
            self.assertEqual(self.guard(command=cmd), 2, cmd)
        self.assertEqual(self.guard(command="git log --oneline; git diff"), 0)

    def test_unattended(self):
        gate = f"{sys.executable} {HERE}/gate.py"
        done = "echo '{\"type\":\"runFinished\",\"status\":\"success\"}'\n"
        self.fake_kiro(f"""p="${{@: -1}}"
echo "$p" | grep -oE "Do task [0-9.]+|checkpoint [0-9] report" | head -1 >> order
if [[ "$p" =~ Do\\ task\\ ([0-9.]+)\\ .*by\\ the\\ (builder|lead) ]]; then
  {gate} start "${{BASH_REMATCH[1]}}" --by "${{BASH_REMATCH[2]}}" && {gate} pass "${{BASH_REMATCH[1]}}" --test true
  [ -e bad ] && {gate} close 1 --evidence fixed && rm bad
else
  s=$(echo "$p" | grep -oE "checkpoint [0-9] report" | grep -oE "[0-9]"); mkdir -p reports; echo r > reports/stage-$s.md
  [ -e once ] || {{ touch once bad; {gate} issue 6 "implausible map"; }}
fi
true
""" + done)
        p = self.run_gate("run", "--unattended", "do the other stages")
        self.assertIn("checkpoint 3 is ready", p.stdout, p.stdout[-3000:] + p.stderr)
        order = (self.root / "order").read_text().splitlines()
        self.assertEqual(order.count("checkpoint 1 report"), 2)      # held back by the issue, then checked again
        i = order.index("checkpoint 1 report")
        self.assertEqual(order[i + 1:i + 4], ["Do task 6", "checkpoint 1 report", "Do task 7.1"])
        st = json.loads((self.root / "status/gate.json").read_text())
        self.assertEqual(sorted(st["approvals"]), ["1", "2"])
        self.assertIn("approved unattended", (self.root / "STATUS.md").read_text())

    def test_pass_with_open_blocking_issue_is_reworked(self):
        self.ok("start", "1", "--by", "builder")
        self.ok("issue", "1", "wrong totals")
        self.ok("pass", "1", "--test", "true")
        gate = f"{sys.executable} {HERE}/gate.py"
        self.fake_kiro(f"[ -e fixed ] && exit; touch fixed; {gate} start 1 --by builder && {gate} pass 1 --test true"
                       f" && {gate} close 1 --evidence ok")
        self.run_gate("run")
        st = json.loads((self.root / "status/gate.json").read_text())
        self.assertEqual((st["tasks"]["1"]["status"], st["issues"][0]["open"]), ("done", False))

    def test_retry_and_sweep(self):
        for by in ("builder", "builder", "lead"):
            self.ok("start", "1", "--by", by)
            self.ok("fail", "1", "--why", "x")
        self.ok("retry", "1", "--hint", "reuse the last answer", "--owner-said", "go ahead")
        self.fake_kiro('echo "$@" > prompt; setsid sleep 987 > /dev/null 2>&1 & echo $! > pid; sleep 0.5')
        self.run_gate("run")
        self.assertIn("reuse the last answer", (self.root / "prompt").read_text())
        self.assertFalse(Path("/proc", (self.root / "pid").read_text().strip()).exists())
        self.spend(21)
        self.ok("start", "1", "--by", "builder")

    def test_unattended_needs_a_finished_check(self):
        self.stage1()
        (self.root / "reports").mkdir()
        (self.root / "reports/stage-1.md").write_text("old report")
        self.fake_kiro("true")      # dies without finishing: the old report must not be approved
        self.no("", "run", "--unattended", "go")
        self.no("not approved", "ready", 1)
        self.assertEqual(self.guard(command="python3 scripts/gate.py run --unattended x"), 2)

    def test_first_pass_check(self):
        for t in ("1", "3.1", "3.2"):
            self.do(t, fails=1)
        self.no("first time", "start", "3.3", "--by", "builder")
        self.ok("retune", "--note", "briefs lacked the test command")
        for t in ("3.3", "4"):
            self.do(t, fails=1)
        self.do("5.1", "lead")
        self.do("5.2", fails=1)
        self.do("2.1", "lead")
        self.no("first time", "start", "2.2", "--by", "builder")
        self.no("ask the owner", "retune", "--note", "again")
        self.ok("retune", "--note", "again", "--owner-said", "ok, use sonnet")
        self.do("2.2")

    def test_dropped_task_never_restarts(self):
        self.do("1")
        self.ok("drop", "3.1", "--why", "replaced")
        self.ok("budget", 1, 400, "--owner-said", "more")
        self.no("dropped", "start", "3.1", "--by", "builder")
        self.no("needs task 3.1", "start", "3.2", "--by", "builder")

    def test_approval_and_known_defects(self):
        self.no("unfinished", "approve", 1, "--owner-said", "yes")
        self.stage1()
        self.no("missing", "approve", 1, "--owner-said", "yes")
        (self.root / "reports").mkdir()
        (self.root / "reports/stage-1.md").write_text("report")
        self.no("not approved", "start", "7.1", "--by", "lead")
        self.ok("issue", "3.2", "U-Bahn terminus missing")
        self.assertIn("- [ ] 3.2", (self.root / SPEC).read_text())
        self.no("unfinished", "approve", 1, "--owner-said", "yes")
        self.no("must pass again", "close", 1, "--evidence", "x")
        self.do("3.2")
        self.no("terminus", "approve", 1, "--owner-said", "yes")
        self.ok("close", 1, "--evidence", "test_terminus passes")
        self.no("must not be empty", "approve", 1, "--owner-said", " ")
        self.no("comes first", "approve", 2, "--owner-said", "yes")
        self.no("not approved", "ready", 1)
        self.ok("approve", 1, "--owner-said", "yes")
        self.ok("ready", 1)
        self.ok("start", "7.1", "--by", "lead")
        self.ok("pass", "7.1", "--test", "true")
        self.ok("issue", "4", "typo", "--minor")
        self.ok("ready", 1)
        self.ok("issue", "4", "wrong totals")
        self.no("blocking", "ready", 1)
        self.no("blocks an earlier stage", "start", "7.2", "--by", "builder")
        self.do("4")


if __name__ == "__main__":
    unittest.main()
