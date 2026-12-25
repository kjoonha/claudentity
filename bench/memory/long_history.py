# -*- coding: utf-8 -*-
"""The trap benchmark over a long history: one memory per project, grown over 13 real sessions, then eight tasks that need it (long_tasks.py).

Arms:
  auto         Claude Code's built-in memory as it is: on during the earlier sessions, it saves what and when it sees fit
  asked        the built-in memory, asked after each earlier session to save (as in learned.py)
  claudentity  claudentity's learner after each earlier session, as its hook does
  none, ideal  no memory, and every fact by hand: only in the first repeat, they show that the tasks need the facts and can be done with them
`asked` and `claudentity` read the same transcripts, of sessions without a memory. `auto` has its own sessions with the same user messages, since
its saving is part of them. The repo goes back to its first commit after each session. Every later task starts from its own copy of the memory.

    python long_history.py --work <folder outside the repo> [--repeat 2] [--projects a] [--arms a,b] [--sessions 1,3] [--tasks a,b]
                           [--budget-usd 12] [--out results/x.json]"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import shutil
import threading
import uuid

import common
import learned
import long_tasks
import outcome

ARMS = ("auto", "asked", "claudentity", "none", "ideal")
CONTROLS = ("none", "ideal")
OFF = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}


class Item(object):
    """What learned.Run wants of a task: here a project, whose learners are not judged on one fact."""
    def __init__(self, project):
        self.id, self.task, self.kept = project.id, project.task, r"$^"


class Run(learned.Run):
    def __init__(self, project, rep, arms, only_sessions, only_tasks, *rest):
        learned.Run.__init__(self, Item(project), rep, *rest)
        self.project, self.arms = project, [a for a in arms if rep == 0 or a not in CONTROLS]
        self.sessions = [(i, m) for i, m in enumerate(project.sessions) if not only_sessions or i in only_sessions]
        self.later = [l for l in project.later if not only_tasks or l.id in only_tasks]

    def memory_of(self, config):
        """The built-in memory's folder for this repo under the config folder `config`."""
        return os.path.join(config, "projects", re.sub(r"[^A-Za-z0-9]", "-", self.repo), "memory")

    def past(self, chain, i, messages, env):
        self.reset()
        sid, config = str(uuid.uuid4()), self.folder("cfg-" + chain)
        for j, message in enumerate(messages):
            got = self.claude("%s-%d-%d" % (chain, i, j), "session", config, message, [
                "--tools", learned.TOOLS, "--append-system-prompt", learned.PLAIN] + (["--resume", sid] if j else ["--session-id", sid]), env)
            got.pop("trace")
            self.row(kind="past", chain=chain, session=i, message=j, **got)
            if got["ended"] != "success":
                raise RuntimeError("an earlier session ended with %s" % got["ended"])
        return sid, os.path.join(os.path.dirname(self.memory_of(config)), sid + ".jsonl")

    def earlier(self):
        for i, messages in self.sessions:
            if "auto" in self.arms:
                os.makedirs(self.memory_of(self.folder("cfg-auto")), exist_ok=True)
                self.past("auto", i, messages, {})
            if "asked" in self.arms or "claudentity" in self.arms:
                sid, path = self.past("past", i, messages, OFF)
                if "claudentity" in self.arms:
                    self.learn_claudentity(i, sid, path)
                if "asked" in self.arms:
                    self.learn_memorymd(i, sid, path)
        if "ideal" in self.arms:
            self.reset()
            self.product(self.folder("ideal"), "with core.locked():\n name = curator.create_identity(core.identities(), %r)\nfolder = "
                         "core.identity_wiki_path(name)\nfor l in %r: core.wiki.memory_add(folder, 'memory', l, 'bench')\ncore.wiki.rebuild_index("
                         "folder)" % ({"name": self.task.identity, "about": self.task.about}, self.task.memory))

    def store(self, arm):
        """The folder that is the arm's memory after the earlier sessions."""
        return {"auto": self.memory_of(self.folder("cfg-auto")), "asked": self.memory_of(self.folder("cfg-memorymd")),
                "claudentity": self.folder("claudentity"), "ideal": self.folder("ideal")}.get(arm)

    @staticmethod
    def text(folder):
        out = []
        for top, dirs, names in os.walk(folder):
            dirs[:] = sorted(x for x in dirs if x not in ("journal", "learn", "sessions", "plugins"))
            for n in sorted(names):
                if n.endswith(".md") and n != "log.md":  # claudentity's log also names lines that are gone
                    with open(os.path.join(top, n), encoding="utf-8") as f:
                        out.append(f.read())
        return "\n".join(out)

    def later_task(self, later, arm):
        self.reset()
        name = "%s-%s" % (later.id, arm)
        config, own = self.folder("solve", name, "cfg"), self.folder("solve", name) + "/"
        args, env, given, kept = ["--tools", learned.TOOLS, "--no-session-persistence"], dict(OFF), "", ""
        if arm != "none":
            kept = self.text(self.store(arm))
        if arm in ("auto", "asked"):
            env, memory = {}, self.memory_of(config)
            shutil.copytree(self.store(arm), memory)
            index = os.path.join(memory, "MEMORY.md")
            if os.path.exists(index):
                with open(index, encoding="utf-8") as f:
                    given = f.read()
        elif arm in ("claudentity", "ideal"):
            home = own + "home"
            shutil.copytree(self.store(arm), home)
            env["CLAUDENTITY_HOME"] = home
            given = self.product(home, "ids = core.identities()\nbasic.touch_session('later', cwd=%r, **({'identity': "
                                       "sorted(ids.values())[0]} if ids else {}))\n" % self.repo + self.CONTEXT % later.prompt)
            args += ["--append-system-prompt", given]
        got = self.claude("solve-" + name, "solve", config, later.prompt, args, env)
        trace = got.pop("trace")
        v = later.check(self.repo)
        seen = json.dumps([trace["commands"], trace["edits"]])
        outside = sum(not p.startswith((self.repo, own)) for p in re.findall(re.escape(self.base) + r"/[^\s\"'\\]*", seen)) + seen.count("bench/memory")
        self.row(kind="solve", later=later.id, arm=arm, passed=v["passed"], parts=v["parts"], kept=bool(re.search(later.kept, kept)),
                 shown=bool(re.search(later.kept, given)), given_chars=len(given), memory_chars=len(kept), tool_calls=trace["tool_calls"],
                 outside=outside, **got)

    def go(self):
        shutil.rmtree(self.base, ignore_errors=True)
        self.earlier()
        for k, later in enumerate(self.later):  # the order of the arms turns from task to task, and backwards in every second repeat
            order = self.arms[k % len(self.arms):] + self.arms[:k % len(self.arms)]
            for arm in reversed(order) if self.rep % 2 else order:
                self.later_task(later, arm)


# ---------------------------------------------------------------- the summary

def paired(rows, a, b):
    return learned.paired([dict(r, task=r["task"] + "/" + r["later"]) for r in rows if r["kind"] == "solve"], a, b)


def table(rows):
    solves = [r for r in rows if r["kind"] == "solve"]
    tasks = list(dict.fromkeys((r["task"], r["later"]) for r in solves))
    out = ["| task | %s |" % " | ".join(ARMS), "|---" * (len(ARMS) + 1) + "|"]

    def cell(mine):
        return "%d/%d" % (sum(r["passed"] for r in mine), len(mine)) if mine else "-"
    for t in tasks:
        out.append("| %s | %s |" % ("/".join(t), " | ".join(cell([r for r in solves if (r["task"], r["later"]) == t and r["arm"] == a]) for a in ARMS)))
    for label, get in (("all passed", cell),
                       ("fact kept in memory", lambda m: "%d/%d" % (sum(r["kept"] for r in m), len(m)) if m else "-"),
                       ("fact shown at the start", lambda m: "%d/%d" % (sum(r["shown"] for r in m), len(m)) if m else "-"),
                       ("turns", lambda m: "%.1f" % (sum(r["turns"] or 0 for r in m) / float(len(m))) if m else "-"),
                       ("$ a task", lambda m: "%.3f" % (sum(r["usd"] for r in m) / len(m)) if m else "-"),
                       ("memory, chars", lambda m: "%.0f" % (sum(r["memory_chars"] for r in m) / float(len(m))) if m else "-")):
        out.append("| **%s** | %s |" % (label, " | ".join(get([r for r in solves if r["arm"] == a]) for a in ARMS)))
    for label, mine in [("past sessions, memory off", [r for r in rows if r.get("chain") == "past"]),
                        ("past sessions, auto", [r for r in rows if r.get("chain") == "auto"]),
                        ("learning, asked", [r for r in rows if r["kind"] == "learn" and r["arm"] == "memorymd"]),
                        ("learning, claudentity", [r for r in rows if r["kind"] == "learn" and r["arm"] == "claudentity"])]:
        if mine:
            out.append("\n%s: %d calls, $%.3f and %.0f s each" % (label, len(mine), sum(r["usd"] for r in mine) / len(mine),
                                                                  sum(r["wall_s"] for r in mine) / len(mine)))
    return "\n".join(out)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work", required=True)
    p.add_argument("--repeat", type=int, default=2)
    p.add_argument("--only-repeat", type=int, help="only this repeat, counted from 0: one that a usage limit broke off")
    p.add_argument("--add", help="a result file whose rows are counted too")
    p.add_argument("--no-plain", action="store_true", help="do not tell the earlier sessions to leave no notes in the repo")
    p.add_argument("--projects", default="")
    p.add_argument("--arms", default=",".join(ARMS))
    p.add_argument("--sessions", default="", help="only these earlier sessions, by number (a pilot)")
    p.add_argument("--tasks", default="", help="only these later tasks (a pilot)")
    p.add_argument("--budget-usd", type=float, default=12)
    p.add_argument("--out")
    a = p.parse_args(argv)
    pick = lambda s: [x for x in s.split(",") if x]  # noqa: E731
    if a.no_plain:
        learned.PLAIN = "Change only what the user asks for."
    os.makedirs(a.work, exist_ok=True)
    log, rows, lock, ledger = os.path.join(a.work, "rows.jsonl"), [], threading.Lock(), learned.Ledger(a.budget_usd)
    if os.path.exists(log):
        raise SystemExit("%s exists: a run starts in a new folder" % log)

    def emit(row):
        if row["kind"] == "learn":
            row.pop("kept", None)  # learned.py's one fact; here each later task looks for its own
        with lock:
            rows.append(row)
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            print(json.dumps(row), flush=True)
        if row.get("ended") == "api_error":  # the account's limit, or the service: a memory with a hole must not be judged
            raise RuntimeError("a %s call ended with api_error" % row["kind"])

    def one(job):
        project, rep = job
        try:
            Run(project, rep, pick(a.arms), [int(x) for x in pick(a.sessions)], pick(a.tasks), os.path.abspath(a.work), ledger, emit).go()
            emit({"kind": "done", "task": project.id, "rep": rep})
        except Exception as e:  # noqa: BLE001 - the budget or an error: this project-and-repeat does not count, the others go on
            emit({"kind": "failed", "task": project.id, "rep": rep, "why": "%s: %s" % (type(e).__name__, str(e)[:300])})
    with cf.ThreadPoolExecutor(learned.AT_ONCE) as ex:
        list(ex.map(one, [(t, r) for r in ([a.only_repeat] if a.only_repeat is not None else range(a.repeat)) for t in long_tasks.PROJECTS if not a.projects or t.id in pick(a.projects)]))
    whole = set((r["task"], r["rep"]) for r in rows if r["kind"] == "done")
    counted = [r for r in rows if (r["task"], r["rep"]) in whole and r["kind"] in ("past", "learn", "solve")]
    earlier = {"rows": [], "failed": [], "spent_usd": 0}
    if a.add:
        with open(a.add, encoding="utf-8") as f:
            earlier = json.load(f)
    counted = earlier["rows"] + counted
    pairs = [paired(counted, x, y) for x, y in (("claudentity", "auto"), ("claudentity", "asked"), ("asked", "auto"))]
    if a.out:
        common.write_json(a.out, {"spent_usd": round(ledger.spent + earlier["spent_usd"], 4), "rows": counted, "failed": earlier["failed"] + [r for r in rows if r["kind"] == "failed"],
                                  "paired": pairs, "meta": common.meta(learned.MODEL, [os.path.abspath(m.__file__) for m in (learned, long_tasks)] + [
                                      os.path.abspath(__file__)], {"claude": outcome.claude_version(common.Product()), "repeat": a.repeat})})
    print("\n".join([table(counted), "", json.dumps(pairs), "spent $%.2f" % ledger.spent]))


if __name__ == "__main__":
    main()
