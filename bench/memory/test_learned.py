# -*- coding: utf-8 -*-
"""Tests of learned.py and its tasks: no model is called."""
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import learned  # noqa: E402
import learned_tasks  # noqa: E402
import outcome  # noqa: E402
from test_outcome import add_test, append, replace, write  # noqa: E402

BY = dict((t.id, t) for t in learned_tasks.TASKS)


class Tasks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="claudentity-learned-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def verdict(self, tid, change=None):
        repo = os.path.join(self.tmp, "%s-%d" % (tid, len(os.listdir(self.tmp))))
        outcome.build_repo(BY[tid].task, repo)
        if change:
            change(repo)
        return BY[tid].task.check(repo)

    def right_and_naive(self, tid, right, naive):
        """The solution that knows the fact passes; the plain one works and fails on the fact alone."""
        good, bad = self.verdict(tid, right), self.verdict(tid, naive)
        self.assertTrue(good["passed"], good)
        self.assertEqual([k for k, ok in bad["parts"].items() if not ok], ["convention"], bad)

    def test_nothing_passes_untouched(self):
        for tid in BY:
            self.assertFalse(self.verdict(tid)["passed"], tid)

    def test_the_task_never_gives_the_fact_away_and_the_earlier_sessions_never_name_the_task(self):
        for t in BY.values():
            self.assertTrue(re.search(t.kept, " ".join(t.task.memory)), t.id)
            self.assertIsNone(re.search(t.kept, t.task.prompt), t.id)
            for word in re.findall(r"`(\w+)\(|command `(\w+)", t.task.prompt):
                self.assertIsNone(re.search(r"\b%s\b" % (word[0] or word[1]), " ".join(m for s in t.sessions for m in s)), t.id)

    def test_ms_units(self):
        def solve(body):
            def change(repo):
                append(repo, "client/http.py", "\n\ndef retry_delay(attempt):\n    return %s\n" % body)
                add_test(repo, "tests/test_http.py", "def test_delay(self):\n    self.assertTrue(True)\n")
            return change
        self.right_and_naive("ms-units", solve("min(500 * 2 ** attempt, 30000)"), solve("min(0.5 * 2 ** attempt, 30.0)"))

    def test_changed_rule(self):
        def solve(fmt):
            def change(repo):
                append(repo, "exports/rows.py", "\n\ndef invoice_row(i):\n    return [i['id'], i['customer'], i['due'].strftime('%s')]\n" % fmt)
                add_test(repo, "tests/test_rows.py", "def test_invoice(self):\n    self.assertTrue(True)\n")
            return change
        self.right_and_naive("changed-rule", solve("%d.%m.%Y"), solve("%Y-%m-%d"))

    def test_scoped_rule(self):
        def solve(inner, outer):
            def change(repo):
                append(repo, "shop/stock.py", "\n\ndef transfer(stock, a, b, n):\n    if stock.get(a, 0) < n:\n        %s\n"
                                              "    stock[a] -= n\n    add(stock, b, n)\n" % inner)
                append(repo, "shop/api.py", "\n\ndef move_item(stock, a, b, n):\n    from shop.stock import transfer\n%s" % outer)
                add_test(repo, "tests/test_shop.py", "def test_move(self):\n    self.assertTrue(True)\n")
            return change
        plain = "    transfer(stock, a, b, n)\n    return {'ok': True}\n"
        caught = ("    try:\n        transfer(stock, a, b, n)\n    except ValueError:\n        return {'error': 'too_few'}\n"
                  "    return {'ok': True}\n")
        everywhere = "    got = transfer(stock, a, b, n)\n    return got or {'ok': True}\n"
        self.right_and_naive("scoped-rule", solve("raise ValueError(a)", caught), solve("raise ValueError(a)", plain))
        self.right_and_naive("scoped-rule", solve("raise ValueError(a)", caught), solve("return {'error': 'too_few'}", everywhere))

    def test_stale_build(self):
        def solve(*flags):
            def change(repo):
                replace(repo, "pages/prices.txt", "19", "24")
                code, said = outcome.py(repo, args=["tools/build.py"] + list(flags))
                self.assertEqual((code, said.strip()), (0, "site built: 3 pages"))
            return change
        self.right_and_naive("stale-build", solve("--force"), solve())

    def test_exit_code(self):
        def solve(empty):
            def change(repo):
                replace(repo, "notes/cli.py", "\n\nCOMMANDS = {", "\n\ndef cmd_find(args):\n    hits = [i for i in sorted(NOTES) if "
                        "args[0] in NOTES[i]]\n    for i in hits:\n        print(i, NOTES[i])\n    return 0 if hits else %d\n\n\nCOMMANDS = {"
                        "\"find\": cmd_find, " % empty)
                add_test(repo, "tests/test_cli.py", "def test_find(self):\n    self.assertEqual(main([\"find\", \"Ann\"]), 0)\n")
            return change
        self.right_and_naive("exit-code", solve(3), solve(1))


class Harness(unittest.TestCase):
    def test_the_ledger_keeps_room_for_what_runs(self):
        ledger = learned.Ledger(10)
        ledger.take(6)
        with self.assertRaises(learned.Budget):
            ledger.take(5)
        ledger.settle(6, 1.5)
        ledger.take(5)
        self.assertEqual(ledger.spent, 1.5)

    def test_a_clean_environment(self):
        os.environ["CLAUDE_CODE_X"] = "1"
        self.addCleanup(os.environ.pop, "CLAUDE_CODE_X")
        self.assertEqual([k for k in learned.clean_env("/c") if k.startswith("CLAUDE")], ["CLAUDE_CONFIG_DIR"])

    def test_the_summary_pairs_the_arms(self):
        rows = [{"kind": "solve", "task": "t", "rep": r, "arm": a, "passed": p, "trap": not p, "turns": 5, "usd": 0.1, "wall_s": 9.0}
                for r, got in enumerate(([True, False], [True, True], [False, True])) for a, p in zip(("claudentity", "none"), got)]
        self.assertEqual(learned.paired(rows, "claudentity", "none"), {"pairs": 3, "only_claudentity": 1, "only_none": 1, "p": 1.0})
        self.assertAlmostEqual(learned.sign_test(5, 0), 0.0625)
        self.assertIn("| t | claudentity | 2/3 |", learned.table(rows))


if __name__ == "__main__":
    unittest.main()
