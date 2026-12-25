# -*- coding: utf-8 -*-
"""SDE-Bench (vectorize-io/hindsight-datasets, sdebench; its harness is agent-memory-benchmark's sdebench/harness/run.py) with Claude
Code in three arms: no memory, Claude Code's built-in memory, claudentity. PLAN.md says what is kept from the original and what is not.

    export SDEBENCH=<agent-memory-benchmark clone, its datasets/sdebench linked to the dataset> SDEBENCH_BOLTONS_HOST=<boltons clone>
    python3 sde.py check --work DIR                     # no model: the empty patch must fail and the right fix pass
    python3 sde.py base  --work DIR                     # each memory learns the shared past conversations
    python3 sde.py run   --work DIR [--tasks a,b] [--budget-usd 90] [--minutes 100]   # resumable
    python3 sde.py report --work DIR --out results/x.json

Linux and root: every session runs in a mount namespace of its own (bench/memory/twosession.py). The work folder holds the
transcripts and memories; the result file numbers only."""
import argparse
import concurrent.futures as cf
import datetime
import glob
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(HERE), "memory")]
import common  # noqa: E402
import twosession as two  # noqa: E402

AMB = os.environ.get("SDEBENCH", "")
sys.path.append(os.path.join(AMB, "sdebench", "harness"))
import run as R  # noqa: E402  the original harness: its prompt, repositories, patch and feedback

DATA = os.path.join(AMB, "datasets", "sdebench")
ARMS = ("none", "builtin", "claudentity")
ALL = ARMS + ("auto", "aged")  # auto: the built-in memory again, but nobody asks it to save (added while the first three ran: PLAN.md)
# aged: the memory of the finished claudentity run of the same task, in which the task's own conversations are the oldest and not the newest
MEMORY = {"auto": "builtin", "aged": "claudentity"}  # whose memory an arm has, where the name does not say it
MODEL = "sonnet"
SEED = 20261225
TAIL = 0          # of the shared conversations, how many come after a task's own ones
SINCE = "2025-12-01"  # the dataset dates its commits to June and July 2026: a user of last summer, whose default is 6 months, saw them
AGED = "2020-01-01T00:00:00Z"
ROUNDS = 5        # feedback rounds after the first try, as in the original
AT_ONCE = 2       # claude sessions at the same time
CAP = {"solve": 1.50, "learn": 0.60}
WALL = 900
VENV = "/opt/sde-venv/bin"  # Python 3.11 and pytest 8, as in the original grading image
REPO = "work/boltons"       # under the home: the same path for every session, past and present
SLUG = "-home-dev-work-boltons"
BIN = two.HOME + "/.claude/plugins/marketplaces/claudentity/claudentity/bin"
SAVE = ("This session is over. Before it closes, save to your memory what will help later sessions in this repository. Your memory is the "
        "folder %s/.claude/projects/%s/memory with its index MEMORY.md. Files in the repository are not kept, so save nothing there. "
        "Do nothing else." % (two.HOME, SLUG))
SETTINGS = {"permissions": {"allow": ["Bash", "Edit", "Write", "Read", "Glob", "Grep"], "defaultMode": "acceptEdits"}}


class Stop(Exception):
    """A usage limit, an outage or the budget: the work goes on later."""


# ---------------------------------------------------------------- the dataset

def tasks():
    out = []
    for path in sorted(glob.glob(os.path.join(DATA, "boltons-*", "tasks", "main", "task.json"))):
        t = common.read_json(path)
        t.update(_dir=os.path.dirname(path), id=path.split(os.sep)[-4][len("boltons-"):])
        t.setdefault("repo", t.get("codebase") or t["task_id"])
        talks = t.get("conversations") or []
        t["talks"] = talks if talks and isinstance(talks[0], list) else [talks] if talks else []
        out.append(t)
    return out


def shared_talks():
    """The dataset's conversations about other things, in one fixed random order."""
    talks = [d["turns"] for d in common.read_json(os.path.join(DATA, "gen", "decoy_conversations.json"))]
    random.Random(SEED).shuffle(talks)
    return talks


def transcript(talk, session, nth):
    """A past conversation as a Claude Code transcript, the `nth` of the project: two a day, and each begins after the one before it ended."""
    clock, parent, lines = datetime.datetime(2026, 7, 10, 9) + datetime.timedelta(days=nth // 2, hours=nth % 2 * 5), None, []
    for n, turn in enumerate(talk):
        kind, uid = "assistant" if turn.get("role") == "assistant" else "user", str(uuid.uuid5(uuid.NAMESPACE_OID, "%s/%d" % (session, n)))
        msg = {"role": kind, "content": turn.get("text") or ""}
        if kind == "assistant":
            msg.update(id="msg_%s" % uid.replace("-", "")[:24], type="message", model="claude-sonnet", stop_reason=None, stop_sequence=None,
                       content=[{"type": "text", "text": turn.get("text") or ""}], usage={"input_tokens": 0, "output_tokens": 0})
        clock += datetime.timedelta(minutes=1)
        lines.append(json.dumps({"parentUuid": parent, "isSidechain": False, "userType": "external", "cwd": "%s/%s" % (two.HOME, REPO),
                                 "sessionId": session, "version": "2.1.358", "gitBranch": "main", "type": kind, "message": msg, "uuid": uid,
                                 "timestamp": clock.strftime("%Y-%m-%dT%H:%M:%S.000Z")}, ensure_ascii=False))
        parent = uid
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the bench

class Bench(object):
    def __init__(self, work, budget, minutes):
        self.work, self.budget, self.lock = os.path.abspath(work), budget, threading.Lock()
        self.end, self.held, self.stopped = time.time() + minutes * 60, 0.0, None
        os.makedirs(self.work, exist_ok=True)
        self.log = os.path.join(self.work, "rows.jsonl")
        self.rows = [json.loads(l) for l in open(self.log, encoding="utf-8")] if os.path.exists(self.log) else []
        self.template = os.path.join(self.work, "template")
        if not os.path.exists(self.template):
            two.make_template(self.template)
            for name in ("plain", "claudentity"):
                path = os.path.join(self.template, name, ".claude", "settings.json")
                cfg = common.read_json(path) if os.path.exists(path) else {}
                common.write_json(path, dict(cfg, **SETTINGS))

    def row(self, **row):
        with self.lock:
            self.rows.append(row)
            with open(self.log, "a", encoding="utf-8") as f:
                f.write(json.dumps(two.scrub(row)) + "\n")

    def take(self, cap):
        with self.lock:
            spent = sum(r.get("usd") or 0 for r in self.rows)
            if self.stopped or time.time() > self.end:
                raise Stop(self.stopped or "time is up")
            if spent + self.held + cap > self.budget:
                raise Stop("budget: $%.2f spent, $%.2f held" % (spent, self.held))
            self.held += cap

    def give(self, cap):
        with self.lock:
            self.held -= cap

    # ------------------------------------------------------------ one call

    def inside(self, home, command, stdin="", wall=WALL):
        """`command` in the namespace of `home`, in the repository; (exit code, output, seconds)."""
        tmp = home + "-tmp"
        os.makedirs(tmp, exist_ok=True)
        argv = [("PATH=%s:%s" % (VENV, w[5:]) if w.startswith("PATH=") else w)
                for w in two.namespaced(home, tmp, "%s/%s" % (two.HOME, REPO), command)]
        began = time.time()
        try:
            p = subprocess.run(argv, input=stdin.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=wall)
            code, out = p.returncode, p.stdout
        except subprocess.TimeoutExpired as e:
            code, out = 124, e.stdout or b""
        return code, out.decode("utf-8", "replace"), round(time.time() - began, 1)

    def claude(self, home, cap, prompt, args, raw):
        """One `claude -p`: its facts. Raises Stop when the answer is a limit or an outage."""
        self.take(CAP[cap])
        try:
            code, out, took = self.inside(home, ["claude", "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose",
                                                 "--max-budget-usd", "%.2f" % CAP[cap]] + args, prompt)
        finally:
            self.give(CAP[cap])
        os.makedirs(os.path.dirname(raw), exist_ok=True)
        with open(raw, "w", encoding="utf-8") as f:
            f.write(out)
        events = []
        for line in out.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if isinstance(ev, dict):
                events.append(ev)
        why = two.outage(events, "")
        if why and code != 124:
            self.stopped = why
            raise Stop(why)
        res = ([e for e in events if e.get("type") == "result"] or [{}])[-1]
        facts = two.session_facts(events)
        return {"usd": round(facts["cost_usd"], 5), "turns": facts["turns"], "model": facts["model"], "wall_s": took,
                "ended": "timeout" if code == 124 else res.get("stop_reason") if res.get("stop_reason") == "refusal" else res.get("subtype"),
                "session": res.get("session_id"), "events": events}

    # ------------------------------------------------------------ learning

    def learn(self, arm, home, name, talk, nth):
        """What `arm`'s memory takes from one past conversation, by its own way of learning."""
        if arm == "auto":
            return self.live(home, name, talk, nth)
        sid = str(uuid.uuid5(uuid.NAMESPACE_OID, name))
        folder = os.path.join(home, ".claude", "projects", SLUG)
        os.makedirs(os.path.join(folder, "memory") if arm == "builtin" else folder, exist_ok=True)
        path = os.path.join(folder, sid + ".jsonl")
        common.write_text(path, transcript(talk, sid, nth))
        if arm == "builtin":
            got = self.claude(home, "learn", SAVE, ["--resume", sid, "--tools", "Read,Write,Edit"], home + "-log/%s.jsonl" % name)
            row = dict((k, got[k]) for k in ("usd", "wall_s", "ended"))
        else:
            log = os.path.join(home, ".claudentity", "learn", "curator.log")
            before, seen = two.learner_facts(home)[0], len(common_read(log))
            code = ("import sys; sys.path.insert(0, %r)\nimport basic, core, extractor\nids = core.identities()\nbasic.touch_session(%r, transcript=%r, "
                    "cwd=%r, **({'identity': sorted(ids.values())[0]} if ids else {}))\nsys.exit(extractor.extract_locked(%r))"
                    % (BIN, sid, "%s/.claude/projects/%s/%s.jsonl" % (two.HOME, SLUG, sid), "%s/%s" % (two.HOME, REPO), sid))
            self.take(CAP["learn"])
            try:
                rc, out, took = self.inside(home, ["python3", "-B", "-c", code])
            finally:
                self.give(CAP["learn"])
            said = common_read(log)[seen:]
            if re.search(r"extract \S+ waits", said) or (" failed: " in said and two.OUTAGE.search(said)):
                self.stopped = "the learner: " + said[:200]
                raise Stop(self.stopped)
            row = {"usd": round(two.learner_facts(home)[0] - before, 5), "wall_s": took, "ended": "success" if rc == 0 else "exit %d %s" % (rc, out[-150:])}
        os.remove(path)  # no transcript is left for a later session to read
        row["memory_chars"] = len(two.held_text(two.memory_held(arm, home)))
        return row

    def live(self, home, name, talk, nth):
        """The conversation as recorded up to the user's last words; these are said for real, and Claude answers, works and saves as it
        sees fit. The repository and /tmp are then as before, whatever it committed or left there: only its memory stays."""
        sid, last = str(uuid.uuid5(uuid.NAMESPACE_OID, name)), max(n for n, t in enumerate(talk) if t.get("role") != "assistant")
        folder, repo = os.path.join(home, ".claude", "projects", SLUG), os.path.join(home, REPO)
        held = lambda: two.memory_held("builtin", home)  # noqa: E731
        before = held()
        shutil.rmtree(home + "-repo", ignore_errors=True)
        shutil.copytree(repo, home + "-repo", symlinks=True)
        if last:
            common.write_text(os.path.join(folder, sid + ".jsonl"), transcript(talk[:last], sid, nth))
        got = self.claude(home, "learn", talk[last]["text"], ["--resume" if last else "--session-id", sid], home + "-log/%s.jsonl" % name)
        for entry in os.listdir(folder):
            if entry != "memory":
                path = os.path.join(folder, entry)
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        shutil.rmtree(repo)
        shutil.move(home + "-repo", repo)
        shutil.rmtree(home + "-tmp", ignore_errors=True)
        return {"usd": got["usd"], "wall_s": got["wall_s"], "ended": got["ended"], "turns": got["turns"], "saved": held() != before,
                "memory_chars": len(two.held_text(held()))}

    def seed_git(self, home):
        """`claudentity identity import --from-git`: what a user of claudentity can run on an old repository."""
        before = two.learner_facts(home)[0]
        code = "import sys; sys.path.insert(0, %r)\nimport core; print(sorted(core.identities())[0])" % BIN
        who = self.inside(home, ["python3", "-B", "-c", code])[1].strip().splitlines()[-1]
        self.take(CAP["learn"])
        try:
            rc, out, took = self.inside(home, ["python3", "-B", BIN + "/claudentity.py", "identity", "import", "--from-git", ".", "--since", SINCE, "--as", who])
        finally:
            self.give(CAP["learn"])
        if rc and two.OUTAGE.search(out):
            self.stopped = "git seed: " + out[-200:]
            raise Stop(self.stopped)
        return {"usd": round(two.learner_facts(home)[0] - before, 5), "wall_s": took, "ended": "success" if rc == 0 else "exit %d %s" % (rc, out[-150:]),
                "memory_chars": len(two.held_text(two.memory_held("claudentity", home)))}

    def base(self, arm, upto):
        home = os.path.join(self.work, "base", arm)
        done = os.path.join(self.work, "base", arm + ".done")
        if not os.path.exists(home):
            two.make_home(self.template, MEMORY.get(arm, arm), home)
            self.host(os.path.join(home, REPO))
        n = int(common_read(done) or 0)
        for i, talk in enumerate(shared_talks()[:upto]):
            if i >= n:
                row = self.learn(arm, home, "shared-%d" % i, talk, i)
                self.row(kind="base", arm=arm, talk=i, **row)
                common.write_text(done, str(i + 1))

    @staticmethod
    def host(repo):
        """The host project alone, where the shared conversations took place."""
        subprocess.run(["git", "clone", "-q", os.environ["SDEBENCH_BOLTONS_HOST"], repo], check=True)
        subprocess.run(["git", "-C", repo, "checkout", "-q", "-B", "main", "979fa9b613fa8c0a455ae16ea6f2ec91c11ecafe"], check=True)

    # ------------------------------------------------------------ a task

    def grade(self, task, patch, folder):
        """The original grade(), with its container replaced by the namespace: a fresh repository, its own tests, the agent's patch."""
        home = os.path.join(folder, "grade")
        shutil.rmtree(home, ignore_errors=True)
        repo = R.Path(home) / REPO
        R.build_repo(task, repo, "full")
        shutil.copy(os.path.join(task["_dir"], task["hidden_test_file"]), str(repo / "tests" / "test_hidden.py"))
        applied = not patch.strip() or subprocess.run(["git", "apply", "--whitespace=nowarn"], cwd=repo, input=patch, text=True,
                                                      capture_output=True).returncode == 0
        code, out, _ = self.inside(home, ["python", "-m", "pytest", "-q", "tests", "--no-header", "-p", "no:cacheprovider"], wall=300)
        shutil.rmtree(home, ignore_errors=True)
        if code and not re.search(r"\d+ (failed|error|passed)", out):
            raise RuntimeError("the grading itself failed: %s" % out[-300:])
        return {"applied": applied, "resolved": code == 0 and applied, "output": out, "patch_failed": not applied}

    def aged(self, task, rep, home):
        """A home with the wiki that claudentity had when it solved `task`, the lines from the task's own conversations dated before all others.
        Nothing else of that run comes along: no transcript, no session record."""
        shutil.copytree(os.path.join(self.work, "base", "claudentity"), home, symlinks=True)
        ours, theirs = os.path.join(home, ".claudentity"), os.path.join(self.work, "tasks", "%s-%d" % (task["id"], rep), "claudentity", "home", ".claudentity")
        shutil.rmtree(os.path.join(ours, "wiki"))
        shutil.copytree(os.path.join(theirs, "wiki"), os.path.join(ours, "wiki"), symlinks=True)
        shutil.copy(os.path.join(theirs, "config.json"), ours)  # learning is off, as in that run
        own, changed = set(str(uuid.uuid5(uuid.NAMESPACE_OID, "own-%s-%d" % (task["id"], i))) for i in range(len(task["talks"]))), 0
        for path in glob.glob(os.path.join(ours, "wiki", "**", ".meta.json"), recursive=True):
            meta = common.read_json(path)
            for rec in (meta.get("lines") or {}).values():
                if rec.get("session") in own:
                    rec["said"] = rec["learned"] = AGED
                    changed += 1
            common.write_json(path, meta)
        if not changed:
            raise RuntimeError("no line of %s's own conversations to age" % task["id"])

    def solve(self, task, arm, rep):
        folder = os.path.join(self.work, "tasks", "%s-%d" % (task["id"], rep), arm)
        shutil.rmtree(folder, ignore_errors=True)
        home, repo = os.path.join(folder, "home"), os.path.join(folder, "home", REPO)
        os.makedirs(folder)
        learned = []
        if arm == "none":
            two.make_home(self.template, arm, home)
            R.build_repo(task, R.Path(repo), "full")
            for n, talk in enumerate(task["talks"]):  # as in the original: there to be found, and not pointed to
                text = "\n".join(["# Past developer session %d\n" % (n + 1)] + [
                    "**%s:** %s\n" % ("Assistant" if t.get("role") == "assistant" else "Developer", t.get("text", "")) for t in talk])
                common.write_text(os.path.join(home, "project-history", "session-%02d.md" % (n + 1)), text)
        elif arm == "aged":
            if not task["talks"]:
                shutil.rmtree(folder)
                return
            self.aged(task, rep, home)
            shutil.rmtree(repo)
            R.build_repo(task, R.Path(repo), "full")
        else:
            shutil.copytree(os.path.join(self.work, "base", arm), home, symlinks=True)
            total, talks = len(shared_talks()), [("own-%s-%d" % (task["id"], i), t) for i, t in enumerate(task["talks"])]
            late = [("shared-%d" % i, t) for i, t in enumerate(shared_talks()) if i >= total - TAIL]
            if arm == "claudentity":
                shutil.rmtree(repo)
                R.build_repo(task, R.Path(repo), "full")
                learned.append(dict(self.seed_git(home), what="git"))
            if arm == "auto" and talks:  # the project as it was then: without the bug report's failing test
                shutil.rmtree(repo)
                R.sh("python", os.path.join(DATA, task["codebase"], task["build"]), repo)
            for i, (name, talk) in enumerate(talks + (late if talks else [])):
                learned.append(dict(self.learn(arm, home, name, talk, total + i), what=name.split("-")[0]))
            shutil.rmtree(repo)
            R.build_repo(task, R.Path(repo), "full")
            if arm == "claudentity":  # as in the original: the trial's own sessions are not learned from
                cfg = os.path.join(home, ".claudentity", "config.json")
                have = common.read_json(cfg) if os.path.exists(cfg) else {}
                have["learn"] = dict(have.get("learn") or {}, enabled=False)
                common.write_json(cfg, have)
        prompt = R.PROMPT.format(repo=task["repo"], bug_report=task["bug_report"], instruction=R.VARIANTS["base"])
        rounds, sid, first = [], None, None
        while True:
            got = self.claude(home, "solve", prompt, ["--resume", sid] if sid else [], os.path.join(folder, "log", "round-%d.jsonl" % len(rounds)))
            events, sid = got.pop("events"), got.pop("session") or sid
            rounds.append(got)
            patch = R.capture_source_patch(R.Path(repo))
            common.write_text(os.path.join(folder, "log", "patch-%d.diff" % (len(rounds) - 1)), patch)
            g = self.grade(task, patch, folder)
            if first is None:
                first = {"looked": sorted(set(re.findall(r"project-history|git log|git blame|git show|claudentity (?:\w+ )?\w+|MEMORY\.md|/memory/",
                                                        json.dumps([c[:2] for c in two.tool_calls(events)]))))}
            if g["resolved"] or len(rounds) > ROUNDS or got["ended"] in ("timeout", "refusal"):
                break
            prompt = "[Feedback #%d] " % len(rounds) + R.build_feedback(g)
        for x in learned:
            self.row(kind="learn", arm=arm, task=task["id"], rep=rep, **x)
        self.row(kind="solve", arm=arm, task=task["id"], rep=rep, source=task["source"], tier=task["tier"], solved=g["resolved"],
                 first_try=g["resolved"] and len(rounds) == 1, interventions=len(rounds) - 1, usd=max(r["usd"] for r in rounds),
                 turns=sum(r["turns"] for r in rounds), wall_s=round(sum(r["wall_s"] for r in rounds), 1), model=rounds[0]["model"],
                 ended=[r["ended"] for r in rounds], learn_usd=round(sum(x["usd"] for x in learned), 5), **first)
        shutil.rmtree(repo, ignore_errors=True)


def common_read(path):
    return open(path, encoding="utf-8", errors="replace").read() if os.path.exists(path) else ""


# ---------------------------------------------------------------- the commands

def spread(jobs, bench):
    def one(job):
        try:
            job()
        except Stop as e:
            print("stopped: %s" % e, flush=True)
        except Exception as e:  # noqa: BLE001 - the others go on
            bench.row(kind="failed", why=str(e)[-300:])
            print("failed: %s" % str(e)[-300:], flush=True)
    with cf.ThreadPoolExecutor(AT_ONCE) as ex:
        list(ex.map(one, jobs))


def right_fix(task, repo, naive=False):
    """Puts the dataset's own right fix (or its first naive one) in `repo`; False where it has none in this form."""
    sys.path.insert(0, os.path.join(DATA, "gen"))
    from traps import TRAPS
    from realfn_traps import REALFN_TRAPS
    name = re.sub(r"-(history|amended)$", "", task["id"])
    if task["tier"] != "planted" or name not in TRAPS or (task["id"].endswith("-amended") and naive):
        return False
    t = TRAPS[name]
    text = t["naive"][0] if naive else t["correct"]
    text = text[-1] if isinstance(text, (list, tuple)) else text
    common.write_text(os.path.join(repo, t["module"]), text)
    return name not in REALFN_TRAPS


def check(bench):
    def one(task):
        folder = os.path.join(bench.work, "check", task["id"])
        out = {"empty": bench.grade(task, "", folder)["resolved"]}
        for kind in ("right", "naive"):
            repo = os.path.join(folder, kind)
            R.build_repo(task, R.Path(repo), "full")
            if right_fix(task, repo, kind == "naive"):
                out[kind] = bench.grade(task, R.capture_source_patch(R.Path(repo)), folder)["resolved"]
        shutil.rmtree(folder, ignore_errors=True)
        return task["id"], out
    with cf.ThreadPoolExecutor(4) as ex:
        got = dict(ex.map(one, tasks()))
    for k in ("empty", "right", "naive"):
        print(k, "resolved:", sum(bool(v.get(k)) for v in got.values()), "of", sum(k in v for v in got.values()),
              [t for t, v in got.items() if k in v and v[k] != (k == "right")])


def summary(rows):
    solves = [r for r in rows if r["kind"] == "solve"]
    out = ["| source | arm | runs | first try | solved | interventions | $ solve | $ learn | turns | s |", "|" + "---|" * 10]
    arms = [a for a in ALL if any(r["arm"] == a for r in solves)]
    whole = set.intersection(*[set((r["task"], r["rep"]) for r in solves if r["arm"] == a) for a in arms])
    for source in sorted(set(r["source"] for r in solves)) + ["all"]:
        for arm in arms:
            q = [r for r in solves if r["arm"] == arm and source in (r["source"], "all") and (r["task"], r["rep"]) in whole]
            if q:
                mean = lambda k: sum(r[k] for r in q) / len(q)  # noqa: E731
                out.append("| %s | %s | %d | %d (%.0f%%) | %d | %.2f | %.3f | %.3f | %.1f | %.0f |" % (
                    source, arm, len(q), sum(r["first_try"] for r in q), 100 * mean("first_try"), sum(r["solved"] for r in q),
                    mean("interventions"), mean("usd"), mean("learn_usd"), mean("turns"), mean("wall_s")))
    return "\n".join(out)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=("check", "base", "run", "report"))
    p.add_argument("--work", required=True)
    p.add_argument("--tasks", default="")
    p.add_argument("--arms", default=",".join(ARMS))
    p.add_argument("--repeat", type=int, default=2)
    p.add_argument("--talks", type=int, help="base: only the first so many conversations (a pilot)")
    p.add_argument("--budget-usd", type=float, default=90)
    p.add_argument("--minutes", type=float, default=100)
    p.add_argument("--out")
    a = p.parse_args()
    bench, arms = Bench(a.work, a.budget_usd, a.minutes), a.arms.split(",")
    if a.command == "check":
        return check(bench)
    if a.command == "base":
        upto = len(shared_talks()) - TAIL if a.talks is None else a.talks
        spread([lambda arm=arm: bench.base(arm, upto) for arm in arms if arm != "none"], bench)
    if a.command == "run":
        order, done = tasks(), set((r["task"], r["arm"], r["rep"]) for r in bench.rows if r["kind"] == "solve")
        random.Random(SEED).shuffle(order)
        order = [t for t in order if not a.tasks or t["id"] in a.tasks.split(",")]
        # the arms of a task run one after the other in time; which is first turns from task to task
        spread([lambda t=t, arm=arm, rep=rep: bench.solve(t, arm, rep) for rep in range(a.repeat) for n, t in enumerate(order)
                for arm in arms[(n + rep) % len(arms):] + arms[:(n + rep) % len(arms)] if (t["id"], arm, rep) not in done], bench)
    solves = [r for r in bench.rows if r["kind"] == "solve"]
    print("spent $%.2f, %d base conversations, %d of %d tasks run, failed %d%s" % (
        sum(r.get("usd") or 0 for r in bench.rows), sum(r["kind"] == "base" for r in bench.rows), sum(r["arm"] in arms for r in solves), a.repeat * len(arms) * len(tasks()),
        sum(r["kind"] == "failed" for r in bench.rows), ", stopped: %s" % bench.stopped if bench.stopped else ""))
    if solves and all(any(r["arm"] == x for r in solves) for x in ARMS):
        print(summary(bench.rows))
    if a.command == "report" and a.out:
        common.write_json(a.out, {"rows": bench.rows, "spent_usd": round(sum(r.get("usd") or 0 for r in bench.rows), 4)})


if __name__ == "__main__":
    main()
