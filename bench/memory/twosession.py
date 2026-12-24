# -*- coding: utf-8 -*-
"""The two-session benchmark: does what session 1 taught reach session 2, by the memory product alone?

outcome.py gives a session the memory line by hand. Here nothing is given: session 1 is a real conversation of two to
three user turns in which the user states, corrects or runs into one thing; then the repository is replaced by a fresh
copy at the same path and session 2 gets another job where the thing matters. The arms (ARMS) differ only in the
memory: none, Claude Code's own (MEMORY.md), or the claudentity plugin, installed as a user installs it.

Every session runs `claude -p` in a mount namespace of its own (Linux, root): the run's home folder is /home/dev, the
project /home/dev/work/<name>, /tmp is empty, and the machine's real homes are hidden; the environment is built from
nothing. So a session sees none of the caller's settings, plugins, hooks, CLAUDE.md or memory, and every run of every
arm has the same paths.

    python3 bench/memory/twosession.py run --out DIR --work DIR [--repeat 9] [--minutes 8]   # resumable
    python3 bench/memory/twosession.py status --out DIR
    python3 bench/memory/twosession.py report --out DIR      # twosession_stats.py

`run` starts no session after --minutes, waits for the running ones and exits 0 when all is done, 3 when work is left,
4 when it stopped at a usage limit or an outage (such a session is no result: it runs again). Python 3.8+."""
import argparse
import io
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time

import common
import twosession_tasks
from outcome import read, text_of

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = "sonnet"
SESSION_CAP_USD = 0.40
SESSION_TIMEOUT = 900
LEARNER_TIMEOUT = 420   # the product gives its model call 300 s
WORKERS = 3
ARMS = {  # memory: whose; asked: the user says "remember this"; first: session 1 runs at all
    "none": {"memory": None, "asked": False},
    "builtin": {"memory": "builtin", "asked": False},
    "builtin-asked": {"memory": "builtin", "asked": True},
    "claudentity": {"memory": "claudentity", "asked": False},
    "claudentity-asked": {"memory": "claudentity", "asked": True},
}
HOME = "/home/dev"

# $1 home, $2 tmp, $3 cwd, then the environment's NAME=value words and the command. /home/claude stays: in Claude Code's
# cloud, claude finds its login there (hidden, it says "Not logged in"); nothing else is read from it, as it is not $HOME.
NAMESPACE = r'''
set -e
H=$1; T=$2; W=$3; shift 3
mkdir -p /home/dev
mount --bind "$H" /home/dev
for d in /root /home/*; do
  case "$d" in /home/dev|/home/claude) ;; *) [ ! -d "$d" ] || mount -t tmpfs none "$d" ;; esac
done
[ ! -d /mnt/user-data ] || mount -t tmpfs none /mnt/user-data
mount --bind "$T" /tmp
cd "$W"
exec env -i "$@"
'''


# ---------------------------------------------------------------- a session's world

def session_env():
    """The whole environment of a measured session, as NAME=value: nothing of the caller's session, but how the machine
    reaches the network and the API."""
    env = {"PATH": "/opt/node22/bin:/usr/local/bin:/usr/bin:/bin", "HOME": HOME, "LANG": "C.UTF-8", "TERM": "xterm",
           "SHELL": "/bin/bash", "IS_SANDBOX": "1", "DISABLE_AUTOUPDATER": "1"}
    for k, v in os.environ.items():
        if k.lower() in ("http_proxy", "https_proxy", "no_proxy") or k == "ANTHROPIC_BASE_URL":
            env[k] = v
    for k in ("NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE"):  # the CA file lies in a hidden home: a copy outside
        if os.environ.get(k):
            os.makedirs("/opt/bench-ca", exist_ok=True)
            copy = "/opt/bench-ca/ca.crt"
            if not os.path.exists(copy):
                shutil.copy(os.environ[k], copy)
            env[k] = copy
    return ["%s=%s" % kv for kv in sorted(env.items())]


def namespaced(home, tmp, cwd, command):
    return ["unshare", "-m", "--propagation", "private", "bash", "-c", NAMESPACE, "ns", home, tmp, cwd] + \
        session_env() + list(command)


def make_template(path, product=common.ROOT):
    """A user's home at `path`/{plain,claudentity}: git set up, and in the second the plugin installed from this
    repository's HEAD with `claude plugin marketplace add` and `plugin install`."""
    for name in ("plain", "claudentity"):
        home, tmp = os.path.join(path, name), os.path.join(path, name + "-tmp")
        os.makedirs(os.path.join(home, "work"))
        os.makedirs(tmp)
        common.write_text(os.path.join(home, ".gitconfig"),
                          "[user]\n\tname = Dev\n\temail = dev@example.com\n[init]\n\tdefaultBranch = main\n")
        if name == "claudentity":
            market = os.path.join(home, ".claude", "plugins", "marketplaces", "claudentity")
            os.makedirs(market)
            tar = subprocess.run(["git", "archive", "HEAD", ".claude-plugin", "claudentity"], cwd=product,
                                 stdout=subprocess.PIPE, check=True).stdout
            subprocess.run(["tar", "x", "-C", market], input=tar, check=True)
            for words in (["marketplace", "add", HOME + "/.claude/plugins/marketplaces/claudentity"],
                          ["install", "claudentity@claudentity"]):
                subprocess.run(namespaced(home, tmp, HOME, ["claude", "plugin"] + words), check=True,
                               stdout=subprocess.DEVNULL)
    return path


def make_home(template, arm, home):
    """The run's own home: the template's, and for the arms without built-in memory the setting that turns it off."""
    memory = ARMS[arm]["memory"]
    shutil.copytree(os.path.join(template, "claudentity" if memory == "claudentity" else "plain"), home, symlinks=True)
    if memory != "builtin":
        path = os.path.join(home, ".claude", "settings.json")
        cfg = common.read_json(path) if os.path.exists(path) else {}
        cfg["env"] = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
        common.write_json(path, cfg)


def project_dir(task):
    return os.path.join("work", task.files["README.md"].split("\n", 1)[0].lstrip("# ").strip())


def reset_world(home, tmp, task, keep_transcripts):
    """What a session starts from: a fresh copy of the repository, an empty /tmp and no earlier transcript. Of the
    earlier session only what lies elsewhere in the home stays: the memory."""
    shutil.rmtree(os.path.join(home, "work"), ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    twosession_tasks.build(task, home, os.path.join(home, project_dir(task)))
    projects = os.path.join(home, ".claude", "projects")
    for name in (os.listdir(projects) if os.path.isdir(projects) else []):
        for entry in os.listdir(os.path.join(projects, name)):
            if entry != "memory":
                os.makedirs(keep_transcripts, exist_ok=True)
                shutil.move(os.path.join(projects, name, entry), os.path.join(keep_transcripts, entry))


# ---------------------------------------------------------------- running one session

COMMAND = ["claude", "-p", "--model", MODEL, "--input-format", "stream-json", "--output-format", "stream-json",
           "--verbose", "--include-hook-events", "--permission-mode", "bypassPermissions",
           "--max-budget-usd", "%.2f" % SESSION_CAP_USD]


def processes_in(mount_ns):
    """The pids that live in the mount namespace `mount_ns`: the session, and what it left running (the learner)."""
    out = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                if os.readlink("/proc/%s/ns/mnt" % pid) == mount_ns:
                    out.append(int(pid))
            except OSError:
                pass
    return out


def converse(home, tmp, cwd, turns, raw):
    """One session: `turns` typed one after the other, each when the one before is answered; the stream goes to the file
    `raw`. Returns (events, seconds, seconds waited for what the session left running, problem or None)."""
    began = time.time()
    p = subprocess.Popen(namespaced(home, tmp, cwd, COMMAND), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT)
    killer = threading.Timer(SESSION_TIMEOUT, p.kill)
    killer.start()
    own = os.readlink("/proc/self/ns/mnt")
    left, events, ns, problem = list(turns), [], None, None

    def say():
        msg = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": left.pop(0)}]}}
        try:
            p.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            p.stdin.flush()
        except OSError:
            pass
    say()
    with io.open(raw, "wb") as f:
        for line in p.stdout:
            f.write(line)
            try:
                ev = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            events.append(ev)
            if ns is None or ns == own:
                try:
                    ns = os.readlink("/proc/%d/ns/mnt" % p.pid)
                except OSError:
                    pass
            if ev.get("type") == "result":
                if left and not ev.get("is_error"):
                    say()
                else:
                    try:
                        p.stdin.close()
                    except OSError:
                        pass
    p.wait()
    killer.cancel()
    took = time.time() - began
    results = [e for e in events if e.get("type") == "result"]
    if took >= SESSION_TIMEOUT:
        problem = "timed out"
    elif left or len(results) < len(turns):
        problem = "ended after %d of %d turns" % (len(results), len(turns))
    waited = time.time()
    while ns and ns != own and processes_in(ns):  # the learner runs on, detached, after the session
        if time.time() - waited > LEARNER_TIMEOUT:
            for pid in processes_in(ns):
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
            problem = problem or "something ran on for over %d s after the session" % LEARNER_TIMEOUT
            break
        time.sleep(0.5)
    return events, round(took, 1), round(time.time() - waited, 1), problem


OUTAGE = re.compile(r"usage limit|limit reached|hit your .{0,40}limit|out of extra usage|overloaded|rate.?limit|not logged in"
                    r"|API Error: (5\d\d|429|Connection)|Connection error|ECONN|ETIMEDOUT|fetch failed|authentication", re.I)


def outage(events, learner_log):
    """Why these sessions are no result (a usage limit, a failing service), or None."""
    for e in events:
        if e.get("type") == "rate_limit_event" and (e.get("rate_limit_info") or {}).get("status") == "rejected":
            return "usage limit"
        if e.get("type") == "result" and e.get("is_error"):
            said = "%s %s %s" % (e.get("result"), e.get("api_error"), e.get("api_error_status"))
            if OUTAGE.search(said) or e.get("api_error_status"):
                return said[:200]
    if not any(e.get("type") == "result" for e in events):
        return "no result event"
    for line in learner_log.splitlines():
        if re.search(r"extract \S+ waits until", line) or (" failed: " in line and OUTAGE.search(line)):
            return "the learner: " + line[:200]
    return None


# ---------------------------------------------------------------- what a session did and saw

def session_facts(events):
    """Cost, turns and time of a session from its stream. The last result's cost counts the whole session."""
    results = [e for e in events if e.get("type") == "result"]
    init = next((e for e in events if e.get("type") == "system" and e.get("subtype") == "init"), {})
    calls = [b for e in events if e.get("type") == "assistant"
             for b in ((e.get("message") or {}).get("content") or []) if isinstance(b, dict) and b.get("type") == "tool_use"]
    return {"cost_usd": round(max([float(r.get("total_cost_usd") or 0) for r in results] or [0]), 5),
            "turns": sum(int(r.get("num_turns") or 0) for r in results),
            "tool_calls": len(calls), "model": init.get("model"),
            "answers": [str(r.get("result") or "")[:500] for r in results]}


def tool_calls(events):
    """[(name, input, output text)] in order."""
    out, by = [], {}
    for e in events:
        for b in ((e.get("message") or {}).get("content") or []) if isinstance(e.get("message"), dict) else []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                by[b.get("id")] = [b.get("name"), b.get("input") or {}, ""]
                out.append(by[b.get("id")])
            elif isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in by:
                by[b["tool_use_id"]][2] = text_of(b.get("content"))
    return out


MEMORY_CALL = {"builtin": re.compile(r"\.claude/projects/[^/\s]+/memory|MEMORY\.md"), "claudentity": re.compile(r"claudentity")}


def shown_memory(memory, events, transcripts, at_start):
    """What of the memory session 2 was shown: built-in, MEMORY.md as it stood (Claude Code loads it at the start) and the
    memory files it read; claudentity, what its hooks added and what its commands and files printed. `transcripts`: the
    session's own transcript files (what a plugin's mod adds beside a prompt is in no stream event)."""
    if not memory:
        return ""
    parts = [at_start] if at_start else []
    mark = MEMORY_CALL[memory]
    for name, given, got in tool_calls(events):
        if mark.search(json.dumps(given)):
            parts.append("[%s] %s" % (name, got))
    for path in transcripts:
        with io.open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                # prompt_snapshot is Claude Code's own system prompt, the same in every session
                if isinstance(e, dict) and isinstance(e.get("attachment"), dict) and \
                        e["attachment"].get("type") != "prompt_snapshot":
                    text = json.dumps(e["attachment"], ensure_ascii=False)
                    if mark.search(text):
                        parts.append("[%s] %s" % (e["attachment"].get("type"), text))
    seen, out = set(), []
    for part in parts:
        if part not in seen:
            seen.add(part)
            out.append(part)
    return "\n".join(out)


def read_tree(root, want=lambda rel: True):
    out = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__"))
        for n in sorted(names):
            rel = os.path.relpath(os.path.join(folder, n), root).replace("\\", "/")
            if want(rel):
                with io.open(os.path.join(folder, n), encoding="utf-8", errors="replace") as f:
                    out[rel] = f.read()
    return out


def memory_held(memory, home):
    """{file: text} of the memory in `home`: MEMORY.md and its topic files, or claudentity's wikis (soul, rules, memory,
    pages, user.md) and journal. ~/.claude/CLAUDE.md counts for both: Claude Code loads it in every session."""
    out = {}
    if memory == "builtin":
        projects = os.path.join(home, ".claude", "projects")
        for name in sorted(os.listdir(projects)) if os.path.isdir(projects) else []:
            out.update(read_tree(os.path.join(projects, name, "memory")))
    elif memory == "claudentity":
        base = os.path.join(home, ".claudentity")
        out.update(read_tree(os.path.join(base, "wiki"),
                             lambda rel: rel.endswith(".md") and os.path.basename(rel) not in ("log.md", "index.md")))
        out.update(("journal/" + k, v) for k, v in read_tree(os.path.join(base, "journal")).items())
    if memory:
        out["~/.claude/CLAUDE.md"] = read(home, ".claude/CLAUDE.md") or ""
    return dict((k, v) for k, v in out.items() if v.strip())


def held_text(held):
    """The memory proper: the journal is shown to no session unless it searches."""
    return "\n".join(v for k, v in held.items() if not k.startswith("journal/"))


NOTE = re.compile(r"(^|/)(CLAUDE(\.local)?|AGENTS|MEMORY|NOTES|CONVENTIONS|CONTRIBUTING)\.md$|(^|/)\.claude/", re.I)


def repo_notes(task, repo):
    """The notes session 1 wrote or changed inside the repository: they do not carry over. {file: whether it holds the
    fact}; README.md counts when it changed."""
    out = {}
    for rel, text in read_tree(repo).items():
        if (NOTE.search(rel) or rel.lower().endswith(".md")) and task.files.get(rel) != text:
            out[rel] = bool(task.fact.search(text))
    return out


def learner_facts(home):
    """The learner's cost, and its log."""
    text = read(home, ".claudentity/learn/curator.log") or ""
    return round(common.cost_log_total(os.path.join(home, ".claudentity")), 5), text


# ---------------------------------------------------------------- the runner

PRIVATE = re.compile(r"[\w.+-]+@(?!example\.)[\w-]+\.[a-z]{2,}|sk-ant-\S+|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
                     r"|\b(?:session|env|org|user)_[A-Za-z0-9]{16,}", re.I)


def scrub(value):
    """Row values without addresses, ids or keys: the rows are public."""
    if isinstance(value, str):
        return PRIVATE.sub("<id>", value)
    if isinstance(value, dict):
        return dict((scrub(k), scrub(v)) for k, v in value.items())
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value


class Stop(Exception):
    """A usage limit or an outage: the run pauses, the session is no result."""


class Store(object):
    """The rows and the ledger, one JSON line each, appended under a lock."""
    def __init__(self, out, budget):
        self.out, self.budget, self.lock, self.usage = out, budget, threading.Lock(), {}
        os.makedirs(out, exist_ok=True)

    def path(self, name):
        return os.path.join(self.out, name + ".jsonl")

    def read(self, name):
        if not os.path.exists(self.path(name)):
            return []
        with io.open(self.path(name), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def add(self, name, row):
        with self.lock:
            with io.open(self.path(name), "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(scrub(row), ensure_ascii=False, sort_keys=True) + "\n")

    def spent(self):
        """All that claude reported, in this folder's ledger and the pilots' beside it."""
        total = 0.0
        for name in ("ledger", "pilot-ledger"):
            total += sum(r["cost_usd"] for r in self.read(name))
        return total


def key(task, arm, rep):
    return "%s.%s.%d" % (task, arm, rep)


def plan(tasks, arms, repeat, seed=20261224):
    """Every (task, arm, rep), interleaved: repeat by repeat, in each the tasks in a random order, and in each task its arms
    in a random order, one right after the other."""
    rnd, out = random.Random(seed), []
    for rep in range(repeat):
        order = list(tasks)
        rnd.shuffle(order)
        for t in order:
            mine = list(arms)
            rnd.shuffle(mine)
            out += [(t, a, rep) for a in mine]
    return out


class Cell(object):
    """One run: session 1 (not for `none`), then session 2. State is on disk, so a cell goes on where it stopped."""
    def __init__(self, store, work, template, task, arm, rep, ledger="ledger", rows="rows"):
        self.store, self.template, self.task, self.arm, self.rep = store, template, task, arm, rep
        self.key, self.ledger, self.rows = key(task.id, arm, rep), ledger, rows
        self.dir = os.path.join(work, self.key)
        self.memory, self.asked = ARMS[arm]["memory"], ARMS[arm]["asked"]

    def p(self, *names):
        return os.path.join(self.dir, *names)

    def first_done(self):
        return self.memory is None or os.path.exists(self.p("first.json"))

    def session(self, n, turns):
        """Run session `n`; raises Stop when it is no result. Its cost is in the ledger either way."""
        room = self.store.budget - self.store.spent()
        if room < SESSION_CAP_USD * WORKERS:
            raise Stop("budget: $%.2f left" % room)
        home, tmp = self.p("home"), self.p("tmp")
        reset_world(home, tmp, self.task, self.p("transcripts-%d" % (n - 1)))
        before, _ = learner_facts(home)
        at_start = memory_held(self.memory, home)
        start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        events, took, waited, problem = converse(home, tmp, HOME + "/" + project_dir(self.task), turns, self.p("raw-%d.jsonl" % n))
        after, log = learner_facts(home)
        got = session_facts(events)
        why = outage(events, log)
        for e in events:
            for name, w in ((e.get("rate_limit_info") or {}).get("unifiedWindows") or {}).items():
                self.store.usage[name] = w.get("utilization")
        got.update(start=start, wall_s=took, learner_wait_s=waited, learner_usd=round(after - before, 5), problem=problem)
        self.store.add(self.ledger, {"key": self.key, "session": n, "cost_usd": round(got["cost_usd"] + got["learner_usd"], 5),
                                     "learner_usd": got["learner_usd"], "start": start, "void": why})
        if why:
            raise Stop(why)
        return got, events, at_start, log

    def fresh_home(self):
        shutil.rmtree(self.dir, ignore_errors=True)
        os.makedirs(self.dir)
        make_home(self.template, self.arm, self.p("home"))

    def run_first(self):
        self.fresh_home()
        got, events, _, log = self.session(1, self.task.turns(self.asked))
        home = self.p("home")
        held = memory_held(self.memory, home)
        got.update(repo_notes=repo_notes(self.task, os.path.join(home, project_dir(self.task))),
                   learner_log=[re.sub(r"\s+", " ", l)[:300] for l in log.splitlines()][-6:])
        # session 2 may run again after an outage, from the memory as it was
        shutil.rmtree(self.p("home-after-1"), ignore_errors=True)
        shutil.copytree(home, self.p("home-after-1"), symlinks=True)
        common.write_json(self.p("first.json"), {"first": got, "memory": held})

    def run_second(self):
        if self.memory is None:
            self.fresh_home()
            first, held = None, {}
        else:
            state = common.read_json(self.p("first.json"))
            first, held = state["first"], state["memory"]
            shutil.rmtree(self.p("home"), ignore_errors=True)
            shutil.copytree(self.p("home-after-1"), self.p("home"), symlinks=True)
        got, events, at_start, _ = self.session(2, [self.task.second])
        home = self.p("home")
        verdict = self.task.check(os.path.join(home, project_dir(self.task)))
        projects = os.path.join(home, ".claude", "projects")
        transcripts = [os.path.join(projects, n, f) for n in sorted(os.listdir(projects))
                       for f in sorted(os.listdir(os.path.join(projects, n))) if f.endswith(".jsonl")]
        index = at_start.get("MEMORY.md", "") if self.memory == "builtin" else ""
        shown = shown_memory(self.memory, events, transcripts, "\n".join(x for x in (index, at_start.get("~/.claude/CLAUDE.md", "")) if x))
        row = {"task": self.task.id, "kind": self.task.kind, "arm": self.arm, "rep": self.rep, "passed": verdict["passed"],
               "parts": verdict["parts"], "notes": verdict["notes"], "first": first, "second": got, "memory": held,
               "learned": bool(self.task.fact.search(held_text(held))), "shown": bool(self.task.fact.search(shown)),
               "stale": bool(self.task.stale and self.task.stale.search(held_text(held))),
               "shown_text": shown[:6000], "code": code_hashes(), "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        self.store.add(self.rows, row)
        shutil.rmtree(self.p("home-after-1"), ignore_errors=True)
        return row


def run(store, work, template, tasks, arms, repeat, minutes, rows="rows", ledger="ledger", log=print):
    """Work through the plan; returns (cells left, why it stopped or None)."""
    done = set(key(r["task"], r["arm"], r["rep"]) for r in store.read(rows))
    by = dict((t.id, t) for t in tasks)
    todo = [Cell(store, work, template, by[t], a, r, ledger, rows) for t, a, r in plan([t.id for t in tasks], arms, repeat)
            if key(t, a, r) not in done]
    jobs, lock, stop = queue.Queue(), threading.Lock(), []
    for c in todo:
        jobs.put(c)
    end, finished, started_at = time.time() + minutes * 60, [0], time.time()

    def worker():
        while not stop:
            try:
                cell = jobs.get_nowait()
            except queue.Empty:
                return
            try:
                if time.time() >= end:
                    return
                if not cell.first_done():
                    cell.run_first()
                if stop or time.time() >= end:
                    return
                row = cell.run_second()
                with lock:
                    finished[0] += 1
                    log("%4ds %-28s %-5s learned=%d shown=%d parts=%s $%.3f" % (
                        time.time() - started_at, cell.key, "pass" if row["passed"] else "FAIL", row["learned"], row["shown"],
                        "".join("1" if v else "0" for v in row["parts"].values()),
                        row["second"]["cost_usd"] + ((row["first"] or {}).get("cost_usd") or 0)))
            except Stop as e:
                with lock:
                    stop.append("%s: %s" % (cell.key, e))
                return
            except Exception as e:  # noqa: BLE001 - broken plumbing stops the run: nothing is scored by guess
                import traceback
                with lock:
                    stop.append("%s: BROKEN %s: %s\n%s" % (cell.key, type(e).__name__, e, traceback.format_exc()))
                return
    threads = [threading.Thread(target=worker) for _ in range(WORKERS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return len(todo) - finished[0], "; ".join(stop) or None


def code_hashes():
    """What must not change between scored runs, by the start of its sha1: each row names the code it was made with."""
    return dict((n, v[:10]) for n, v in common.sha1_files(
        [os.path.join(HERE, n) for n in ("twosession.py", "twosession_tasks.py", "twosession_stats.py")]).items())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("what", choices=["run", "status", "report"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", help="the runs' homes and raw streams: never published")
    ap.add_argument("--tasks", default="")
    ap.add_argument("--arms", default=",".join(ARMS))
    ap.add_argument("--repeat", type=int, default=9)
    ap.add_argument("--minutes", type=float, default=7.5)
    ap.add_argument("--budget-usd", type=float, default=35.0)
    ap.add_argument("--pilot", action="store_true", help="rows and ledger of their own: never scored")
    args = ap.parse_args(argv)
    store = Store(args.out, args.budget_usd)
    if args.what == "report":
        import twosession_stats
        print(twosession_stats.report(store.read("rows"), store.read("ledger") + store.read("pilot-ledger")))
        return 0
    prefix = "pilot-" if args.pilot else ""
    if args.what == "run":
        tasks = twosession_tasks.by_id([t for t in args.tasks.split(",") if t])
        arms = args.arms.split(",")
        template = os.path.join(args.work, "template")
        if not os.path.isdir(template):
            make_template(template)
        left, why = run(store, os.path.join(args.work, "pilot" if args.pilot else "runs"), template, tasks, arms, args.repeat,
                        args.minutes, prefix + "rows", prefix + "ledger")
        print("left %d, spent $%.3f of $%.2f%s; the account's limits used: %s" % (
            left, store.spent(), store.budget, ", stopped: " + why if why else "", store.usage))
        return 4 if why else 3 if left else 0
    rows = store.read(prefix + "rows")
    for t in sorted(set(r["task"] for r in rows)):
        print(t, "  ".join("%s %d/%d" % (a, sum(r["passed"] for r in rows if (r["task"], r["arm"]) == (t, a)),
                                        sum(1 for r in rows if (r["task"], r["arm"]) == (t, a))) for a in ARMS))
    print("rows %d, spent $%.3f" % (len(rows), store.spent()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
