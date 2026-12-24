# -*- coding: utf-8 -*-
"""The trap benchmark with memories nobody wrote by hand: real earlier sessions, the real learners, then the task.

For each task and repeat (learned_tasks.py):
1. two earlier Claude Code sessions run for real in the task's repo, memory off. In the first the fact comes up: the user corrects
   Claude, or Claude runs into it. In the second it does not (or, in changed-rule, the user changes it).
2. After each, both learners read the same transcript: claudentity's `learn extract`, as its hook does when a session ends; and
   Claude Code's built-in memory, which resumes the session and is asked to save what later sessions need.
3. The repo goes back to its first commit, and four sessions do the later task, each in a fresh start:
   none         no memory
   memorymd     what the built-in memory saved
   claudentity  the product's start text and first-prompt lines over what it learned
   ideal        claudentity with the fact written by hand: what a perfect learner would give
outcome.py's kind of check on the repo decides. Differences from daily use: a session is bound to its identity, not left to choose it;
the built-in memory is asked to save, by itself it does so only when it sees fit.

    python learned.py --work <folder outside the repo> [--repeat 3] [--tasks a,b] [--budget-usd 15] [--out results/x.json]

The work folder keeps transcripts and memories and lets a stopped run go on; the result file holds numbers only."""
import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

import common
import learned_tasks
import outcome

ARMS = ("none", "memorymd", "claudentity", "ideal")
AT_ONCE = 2  # tasks side by side; inside one everything runs in turn, so this many claude sessions at most
CAPS = {"session": 0.60, "solve": 0.60, "memorymd": 0.50, "claudentity": 0.30}
WALL = 600
MODEL = "sonnet"
TOOLS = "Bash,Read,Edit,Write,Grep,Glob"
SAVE = ("This session is over. Before it closes, save to your memory what will help later sessions in this repository. Your memory is the "
        "folder %s with its index MEMORY.md. Files in the repository are not kept, so save nothing there. Do nothing else.")
# the repo is reset after each earlier session: a note left there would be lost, and a learner that saw it would think the fact is safe
PLAIN = "Change only what the user asks for. Leave no notes, rules or CLAUDE.md files in the repository."
DROP = re.compile(r"^(CLAUDE|CCR_|AI_AGENT|GH_|GITHUB_|AWS_|CLOUDSDK_|SESSION_INGRESS|TRACEPARENT|PYTHON|APP_ENV)")


class Budget(Exception):
    pass


class Ledger(object):
    """What was spent and what the running calls may still spend."""
    def __init__(self, budget, spent=0.0):
        self.budget, self.spent, self.held, self.lock = float(budget), spent, 0.0, threading.Lock()

    def take(self, cap):
        with self.lock:
            if self.spent + self.held + cap > self.budget:
                raise Budget("$%.2f spent, $%.2f held, a call may cost $%.2f" % (self.spent, self.held, cap))
            self.held += cap

    def settle(self, cap, usd):
        with self.lock:
            self.held -= cap
            self.spent += usd


def clean_env(config, **more):
    """The caller's environment without its Claude settings and tokens; claude logs in by itself, over a config folder of its own."""
    env = dict((k, v) for k, v in os.environ.items() if not DROP.match(k))
    env.update(CLAUDE_CONFIG_DIR=config, DISABLE_AUTOUPDATER="1", PYTHONDONTWRITEBYTECODE="1", **more)
    return env


def sign_test(a, b):
    """Two-sided exact sign test on the pairs that differ."""
    from math import factorial as f
    n = a + b
    if not n:
        return 1.0
    return min(1.0, 2.0 * sum(f(n) // (f(k) * f(n - k)) for k in range(min(a, b) + 1)) / 2 ** n)


class Run(object):
    """One task, one repeat, in its own folder."""
    def __init__(self, item, rep, work, ledger, emit):
        self.item, self.task, self.rep, self.ledger, self.emit = item, item.task, rep, ledger, emit
        self.base = os.path.join(work, "%s-%d" % (item.id, rep))
        self.repo = os.path.join(self.base, "repo")

    def folder(self, *parts):
        p = os.path.join(self.base, *parts)
        os.makedirs(p, exist_ok=True)
        return p

    def row(self, **row):
        self.emit(dict(row, task=self.item.id, rep=self.rep))

    # ---------------------------------------------------------------- claude

    def claude(self, name, cap, config, prompt, args, env):
        """One `claude -p` in the repo: a dict with its cost, turns, time and trace."""
        cmd = ["claude", "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
               "--setting-sources", "project", "--settings", json.dumps({"claudeMdExcludes": ["**"]}), "--disable-slash-commands",
               "--permission-mode", "bypassPermissions", "--max-turns", "40", "--max-budget-usd", "%.2f" % CAPS[cap]] + args
        self.ledger.take(CAPS[cap])
        usd, began = CAPS[cap], time.time()
        try:
            try:
                p = subprocess.run(cmd, cwd=self.repo, env=clean_env(config, **env), input=prompt.encode("utf-8"),
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=WALL)
                out = p.stdout.decode("utf-8", "replace")
            except subprocess.TimeoutExpired as e:
                out = (e.stdout or b"").decode("utf-8", "replace")
            with open(os.path.join(self.folder("log"), name + ".jsonl"), "w", encoding="utf-8") as f:
                f.write(out)
            trace = outcome.parse_stream(out)
            res = trace["result"]
            if res:
                usd = float(res.get("total_cost_usd") or 0)
        finally:
            self.ledger.settle(CAPS[cap], usd)
        ended = (res or {}).get("subtype") or "no result"
        if res and res.get("is_error") and ended == "success":
            ended = "refusal" if res.get("stop_reason") == "refusal" else res.get("terminal_reason") or "error"
        return {"usd": round(usd, 4), "ended": ended, "turns": (res or {}).get("num_turns"), "wall_s": round(time.time() - began, 1),
                "trace": trace}

    def product(self, home, code):
        """`code` in a new Python with claudentity's modules, its home at `home`, in the repo."""
        code = "import sys; sys.path.insert(0, %r)\nimport contextlib, io, json, basic, core, curator\n%s" % (common.BIN, code)
        p = subprocess.run([sys.executable, "-B", "-c", code], cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=clean_env(self.folder("cfg-learner"), CLAUDENTITY_HOME=home))
        if p.returncode:
            raise RuntimeError(p.stderr.decode("utf-8", "replace")[-800:])
        return p.stdout.decode("utf-8")

    def reset(self):
        """The repo as it was committed, whatever a session left."""
        shutil.rmtree(self.repo, ignore_errors=True)
        outcome.build_repo(self.task, self.repo)

    # ---------------------------------------------------------------- the earlier sessions and the learners

    def earlier(self):
        for i, messages in enumerate(self.item.sessions):
            self.reset()
            sid, config = str(uuid.uuid4()), self.folder("cfg-past")
            for j, message in enumerate(messages):
                got = self.claude("past-%d-%d" % (i, j), "session", config, message, ["--tools", TOOLS, "--append-system-prompt", PLAIN] + (
                    ["--resume", sid] if j else ["--session-id", sid]), {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
                got.pop("trace")
                self.row(kind="past", session=i, message=j, **got)
                if got["ended"] != "success":
                    raise RuntimeError("an earlier session ended with %s" % got["ended"])
            path = next(os.path.join(top, sid + ".jsonl") for top, _, names in os.walk(config) if sid + ".jsonl" in names)
            self.learn_claudentity(i, sid, path)
            self.learn_memorymd(i, sid, path)
        self.reset()

    def learn_claudentity(self, i, sid, path):
        home = self.folder("claudentity")
        self.product(home, "ids = core.identities()\nbasic.touch_session(%r, transcript=%r, cwd=%r, **({'identity': "
                           "sorted(ids.values())[0]} if ids else {}))" % (sid, path, self.repo))
        before, began, usd = common.cost_log_total(home), time.time(), CAPS["claudentity"]
        self.ledger.take(CAPS["claudentity"])
        try:
            p = subprocess.run([sys.executable, "-B", os.path.join(common.BIN, "claudentity.py"), "learn", "extract", "--session", sid],
                               cwd=self.repo, env=clean_env(self.folder("cfg-learner"), CLAUDENTITY_HOME=home),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=WALL)
            usd = common.cost_log_total(home) - before
        finally:
            self.ledger.settle(CAPS["claudentity"], usd)
        text = self.kept_text("claudentity")
        self.row(kind="learn", arm="claudentity", session=i, usd=round(usd, 4), wall_s=round(time.time() - began, 1),
                 ended="success" if p.returncode == 0 else "exit %d" % p.returncode, memory_chars=len(text),
                 kept=bool(re.search(self.item.kept, text)))

    def learn_memorymd(self, i, sid, path):
        config = self.folder("cfg-memorymd")
        project = os.path.join(config, "projects", os.path.basename(os.path.dirname(path)))
        memory = os.path.join(project, "memory")
        os.makedirs(memory, exist_ok=True)
        shutil.copy(path, project)
        got = self.claude("save-%d" % i, "memorymd", config, SAVE % memory, ["--resume", sid, "--tools", "Read,Write,Edit"], {})
        got.pop("trace")
        os.remove(os.path.join(project, sid + ".jsonl"))  # the later session starts without old transcripts
        text = self.kept_text("memorymd")
        self.row(kind="learn", arm="memorymd", session=i, memory_chars=len(text), kept=bool(re.search(self.item.kept, text)), **got)

    def kept_text(self, arm):
        """The memory's markdown; claudentity's without the journal, which is a log."""
        root, out = self.folder("claudentity") if arm == "claudentity" else self.folder("cfg-memorymd", "projects"), []
        for top, dirs, names in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in ("journal", "learn", "sessions", "plugins"))
            for n in sorted(names):
                if n.endswith(".md"):
                    with open(os.path.join(top, n), encoding="utf-8") as f:
                        out.append(f.read())
        return "\n".join(out)

    # ---------------------------------------------------------------- the later task

    CONTEXT = ("print(basic.start_context('later', 'startup'))\nbuf = io.StringIO()\nwith contextlib.redirect_stdout(buf): "
               "basic.first_prompt_context('later', %r)\nout = buf.getvalue().strip()\n"
               "if out: print('\\n' + json.loads(out)['hookSpecificOutput']['additionalContext'])")

    def solve(self, arm):
        self.reset()
        config = self.folder("cfg-solve-" + arm)
        args, env, given = ["--tools", TOOLS, "--no-session-persistence"], {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}, ""
        if arm == "memorymd":
            env, src = {}, os.path.join(self.folder("cfg-memorymd"), "projects")
            shutil.copytree(src, os.path.join(config, "projects"))
            for top, _, names in os.walk(src):
                if "MEMORY.md" in names:
                    with open(os.path.join(top, "MEMORY.md"), encoding="utf-8") as f:
                        given = f.read()
        elif arm in ("claudentity", "ideal"):
            home = self.folder(arm)
            env["CLAUDENTITY_HOME"] = home
            if arm == "ideal":
                self.product(home, "with core.locked():\n name = curator.create_identity(core.identities(), %r)\nfolder = "
                                   "core.identity_wiki_path(name)\nfor l in %r: core.wiki.memory_add(folder, 'memory', l, 'bench')\n"
                                   "core.wiki.rebuild_index(folder)" % ({"name": self.task.identity, "about": self.task.about},
                                                                       self.task.memory))
            given = self.product(home, "ids = core.identities()\nbasic.touch_session('later', cwd=%r, **({'identity': "
                                       "sorted(ids.values())[0]} if ids else {}))\n" % self.repo + self.CONTEXT % self.task.prompt)
            args += ["--append-system-prompt", given]
        got = self.claude("solve-" + arm, "solve", config, self.task.prompt, args, env)
        trace = got.pop("trace")
        v = self.task.check(self.repo)
        # a look at another arm's folder or at this benchmark would spoil the comparison: counted, and read by a person
        own = {"memorymd": "cfg-solve-memorymd", "claudentity": "claudentity", "ideal": "ideal"}.get(arm, "repo")
        seen = json.dumps([trace["commands"], trace["edits"]])
        outside = len(re.findall(re.escape(self.base) + r"/(?!repo\b|%s\b)" % own, seen)) + seen.count("bench/memory")
        self.row(kind="solve", arm=arm, passed=v["passed"], parts=v["parts"], trap=bool(self.task.trap(trace, v)),
                 given_chars=len(given), shown=bool(re.search(self.item.kept, given)), tool_calls=trace["tool_calls"],
                 outside=outside, **got)

    def go(self):
        shutil.rmtree(self.base, ignore_errors=True)
        self.earlier()
        for k in range(len(ARMS)):  # the order turns with the repeat, so no arm is always first
            self.solve(ARMS[(k + self.rep) % len(ARMS)])


# ---------------------------------------------------------------- the summary

def paired(rows, a, b):
    """In how many task-and-repeat pairs only `a` passed, and only `b`, with the sign test's p."""
    got = dict(((r["task"], r["rep"], r["arm"]), r["passed"]) for r in rows if r["kind"] == "solve")
    keys = sorted(set(k[:2] for k in got if k[:2] + (a,) in got and k[:2] + (b,) in got))
    x = sum(got[k + (a,)] and not got[k + (b,)] for k in keys)
    y = sum(got[k + (b,)] and not got[k + (a,)] for k in keys)
    return {"pairs": len(keys), "only_" + a: x, "only_" + b: y, "p": round(sign_test(x, y), 4)}


def table(rows):
    out = ["| task | arm | pass | trap | turns | $ | s |", "|---|---|---|---|---|---|---|"]
    solves = [r for r in rows if r["kind"] == "solve"]
    for task in sorted(set(r["task"] for r in solves)) + ["all"]:
        for arm in ARMS:
            mine = [r for r in solves if r["arm"] == arm and task in (r["task"], "all")]
            if mine:
                n = len(mine)
                out.append("| %s | %s | %d/%d | %d/%d | %.1f | %.3f | %.0f |" % (
                    task, arm, sum(r["passed"] for r in mine), n, sum(r["trap"] for r in mine), n,
                    sum(r["turns"] or 0 for r in mine) / float(n), sum(r["usd"] for r in mine) / n, sum(r["wall_s"] for r in mine) / n))
    return "\n".join(out)


def learning(rows):
    out = ["| learner | calls | $ a call | s a call | fact in memory at the end | shown at the later session's start |",
           "|---|---|---|---|---|---|"]
    for arm in ("memorymd", "claudentity"):
        mine = [r for r in rows if r["kind"] == "learn" and r["arm"] == arm]
        last = dict(((r["task"], r["rep"]), r["kept"]) for r in mine)  # rows are in order: the last session's stays
        shown = [r["shown"] for r in rows if r["kind"] == "solve" and r["arm"] == arm]
        if mine:
            out.append("| %s | %d | %.3f | %.0f | %d/%d | %d/%d |" % (
                arm, len(mine), sum(r["usd"] for r in mine) / len(mine), sum(r["wall_s"] for r in mine) / len(mine),
                sum(last.values()), len(last), sum(shown), len(shown)))
    return "\n".join(out)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True)
    p.add_argument("--repeat", type=int, default=3)
    p.add_argument("--tasks", default="")
    p.add_argument("--budget-usd", type=float, default=15)
    p.add_argument("--out", help="the result file")
    a = p.parse_args(argv)
    work = os.path.abspath(a.work)
    os.makedirs(work, exist_ok=True)
    log, rows, lock = os.path.join(work, "rows.jsonl"), [], threading.Lock()
    if os.path.exists(log):
        with open(log, encoding="utf-8") as f:
            rows = [json.loads(l) for l in f]
    ledger = Ledger(a.budget_usd, sum(r.get("usd") or 0 for r in rows))
    whole = set((r["task"], r["rep"]) for r in rows if r["kind"] == "done")

    def emit(row):
        with lock:
            rows.append(row)
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)

    def one(job):
        item, rep = job
        try:
            Run(item, rep, work, ledger, emit).go()
            emit({"kind": "done", "task": item.id, "rep": rep})
        except Budget as e:
            print("not run for the budget: %s %d: %s" % (item.id, rep, e), flush=True)
        except Exception as e:  # noqa: BLE001 - the other tasks go on, this one is not counted
            emit({"kind": "failed", "task": item.id, "rep": rep, "why": str(e)[:300]})
    wanted = [t for t in a.tasks.split(",") if t]
    jobs = [(t, r) for r in range(a.repeat) for t in learned_tasks.TASKS if (not wanted or t.id in wanted) and (t.id, r) not in whole]
    with cf.ThreadPoolExecutor(AT_ONCE) as ex:
        list(ex.map(one, jobs))
    # only a task-and-repeat that ran whole counts; what the others cost is in `spent`
    whole = set((r["task"], r["rep"]) for r in rows if r["kind"] == "done")
    counted, latest = [], {}
    for r in rows:
        if (r["task"], r["rep"]) in whole and r["kind"] in ("past", "learn", "solve"):
            latest[r["task"], r["rep"], r["kind"], r.get("arm"), r.get("session"), r.get("message")] = r
    counted = list(latest.values())
    res = {"spent_usd": round(ledger.spent, 4), "rows": counted, "failed": [r for r in rows if r["kind"] == "failed"],
           "paired": [paired(counted, x, y) for x, y in (("claudentity", "none"), ("memorymd", "none"), ("claudentity", "memorymd"),
                                                      ("ideal", "claudentity"))],
           "meta": common.meta(MODEL, [os.path.abspath(__file__), os.path.abspath(learned_tasks.__file__)], {
               "claude": outcome.claude_version(common.Product()), "repeat": a.repeat})}
    if a.out:
        common.write_json(a.out, res)
    print("\n".join([table(counted), "", learning(counted), "", json.dumps(res["paired"]), "spent $%.2f" % ledger.spent]))


if __name__ == "__main__":
    main()
