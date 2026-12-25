# -*- coding: utf-8 -*-
"""Tests of sde.py without a model and without the dataset: python3 -m unittest test_sde"""
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.modules.setdefault("run", types.ModuleType("run"))  # the original harness
import sde  # noqa: E402

TALK = [{"role": "user", "text": "one"}, {"role": "assistant", "text": "two"}, {"role": "user", "text": "three"}, {"role": "assistant", "text": "four"}]


def result(usd, **more):
    return json.dumps(dict({"type": "result", "subtype": "success", "total_cost_usd": usd, "num_turns": 2, "session_id": "s"}, **more))


class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bench = sde.Bench.__new__(sde.Bench)
        self.bench.work, self.bench.rows, self.bench.budget, self.bench.held, self.bench.stopped = self.tmp.name, [], 9, 0.0, None
        self.bench.lock, self.bench.end = sde.threading.Lock(), sde.time.time() + 99
        self.bench.log = os.path.join(self.tmp.name, "rows.jsonl")
        self.home = os.path.join(self.tmp.name, "home")
        self.repo = os.path.join(self.home, sde.REPO)
        os.makedirs(self.repo)
        os.makedirs(os.path.join(self.home, ".claude", "projects", sde.SLUG, "memory"))
        with open(os.path.join(self.repo, "a.py"), "w") as f:
            f.write("old\n")
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start")

    def git(self, *words):
        return subprocess.run(["git", "-C", self.repo] + list(words), check=True, capture_output=True, text=True).stdout

    def test_a_live_conversation_leaves_only_the_memory(self):
        folder, seen = os.path.join(self.home, ".claude", "projects", sde.SLUG), {}

        def inside(home, command, stdin="", wall=0):
            seen.update(command=command, prompt=stdin, before=[f for f in os.listdir(folder) if f.endswith(".jsonl")])
            seen["told"] = sde.common_read(os.path.join(folder, seen["before"][0]))
            with open(os.path.join(self.repo, "a.py"), "w") as f:
                f.write("new\n")
            self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "the session's own")
            os.makedirs(home + "-tmp", exist_ok=True)
            open(os.path.join(home + "-tmp", "left"), "w").close()
            with open(os.path.join(folder, "memory", "MEMORY.md"), "w") as f:
                f.write("a fact\n")
            return 0, result(0.1), 1.0
        self.bench.inside = inside
        row = self.bench.learn("auto", self.home, "t", TALK, 0)
        self.assertEqual((seen["prompt"], "--resume" in seen["command"]), ("three", True))
        self.assertIn("two", seen["told"])
        self.assertNotIn("four", seen["told"])
        self.assertTrue(row["saved"])
        self.assertEqual(os.listdir(folder), ["memory"])
        self.assertEqual(sde.common_read(os.path.join(self.repo, "a.py")), "old\n")
        self.assertEqual(self.git("log", "--format=%s").split("\n")[0], "start")
        self.assertFalse(os.path.exists(self.home + "-tmp"))

    def test_a_later_conversation_has_later_times(self):
        times = [[json.loads(l)["timestamp"] for l in sde.transcript(TALK * 20, "s", n).splitlines()] for n in range(5)]
        for one, next_one in zip(times, times[1:]):
            self.assertLess(one[-1], next_one[0])

    def test_nothing_saved_is_reported_as_such(self):
        self.bench.inside = lambda *a, **k: (0, result(0.1), 1.0)
        self.assertFalse(self.bench.learn("auto", self.home, "t", TALK, 0)["saved"])

    def test_a_usage_limit_stops_the_work_and_gives_no_row(self):
        self.bench.inside = lambda *a, **k: (1, result(0, is_error=True, api_error_status=429), 1.0)
        with self.assertRaises(sde.Stop):
            self.bench.claude(self.home, "solve", "p", [], os.path.join(self.tmp.name, "x.jsonl"))
        self.assertTrue(self.bench.stopped)

    def test_feedback_rounds_are_neither_counted_nor_paid_twice(self):
        task = {"id": "t", "repo": "r", "bug_report": "b", "talks": [], "source": "history", "tier": "planted"}
        costs, grades = iter([0.10, 0.15]), iter([False, True])
        sde.R.PROMPT, sde.R.VARIANTS = "{repo}{bug_report}{instruction}", {"base": ""}
        sde.R.Path, sde.R.capture_source_patch = str, lambda repo: "patch"
        sde.R.build_repo = lambda task, repo, history: os.makedirs(repo, exist_ok=True)
        sde.R.build_feedback = lambda g: "again"
        self.bench.template, make = "", sde.two.make_home
        sde.two.make_home = lambda template, arm, home: os.makedirs(home)
        self.addCleanup(setattr, sde.two, "make_home", make)
        self.bench.inside = lambda *a, **k: (0, result(next(costs)), 1.0)
        self.bench.grade = lambda *a: {"resolved": next(grades)}
        self.bench.solve(task, "none", 0)
        row = self.bench.rows[-1]
        self.assertEqual((row["usd"], row["turns"], row["interventions"], row["first_try"], row["solved"]), (0.15, 4, 1, False, True))

    def test_aged_memory_has_only_the_tasks_own_lines_dated_back(self):
        sid = str(sde.uuid.uuid5(sde.uuid.NAMESPACE_OID, "own-t-0"))
        for name in ("base/claudentity", "tasks/t-0/claudentity/home"):
            sde.common.write_json(os.path.join(self.tmp.name, name, ".claudentity", "wiki", "x", ".meta.json"), {"lines": {
                "a": {"session": sid, "said": "new"}, "b": {"session": "other", "said": "new"}}})
        sde.common.write_text(os.path.join(self.tmp.name, "tasks/t-0/claudentity/home/.claudentity/config.json"), "{}")
        sde.common.write_text(os.path.join(self.tmp.name, "tasks/t-0/claudentity/home/.claude/projects/p/old.jsonl"), "the solution")
        out = os.path.join(self.tmp.name, "out")
        self.bench.aged({"id": "t", "talks": [TALK]}, 0, out)
        lines = sde.common.read_json(os.path.join(out, ".claudentity", "wiki", "x", ".meta.json"))["lines"]
        self.assertEqual((lines["a"]["said"], lines["b"]["said"]), (sde.AGED, "new"))
        self.assertFalse(os.path.exists(os.path.join(out, ".claude")))

    def test_the_table_compares_only_what_every_arm_ran(self):
        row = dict(kind="solve", rep=0, source="history", solved=True, first_try=True, interventions=0, usd=0.1, learn_usd=0, turns=1, wall_s=1)
        rows = [dict(row, arm=a, task=t) for a, t in (("none", "x"), ("none", "y"), ("auto", "x"))]
        self.assertEqual([l.split("|")[3].strip() for l in sde.summary(rows).splitlines()[2:]], ["1"] * 4)


if __name__ == "__main__":
    unittest.main()
