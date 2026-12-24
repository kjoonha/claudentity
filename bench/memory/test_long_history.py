# -*- coding: utf-8 -*-
"""Tests of long_history.py and its projects: no model is called."""
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import long_history  # noqa: E402
import long_tasks  # noqa: E402
import outcome  # noqa: E402
from test_outcome import append  # noqa: E402

LATER = dict((l.id, (p, l)) for p in long_tasks.PROJECTS for l in p.later)
SHIP = """
def ship_day(o):
    from datetime import time, timedelta
    day = o.date()
    if o.time() > time(%d, %d):
        day += timedelta(days=1)
    while day.weekday() > 4:
        day += timedelta(days=1)
    return day
"""
CSV = """
def %s_csv(orders):
    out = [%r.join(["id", %r, "price"])]
    for o in orders:
        out.append(%r.join([str(o["id"]), o[%r], ("%%.2f" %% (o["price"] / 100.0)).replace(".", %r)]))
    return "\\n".join(out) + "\\n"
"""
FEE = """
def cancel_fee(price, start, now):
    return 0 if (start - now).total_seconds() >= %d * 3600 else price * 60 // 100
"""
SMS = """
def sms_reminder(name, time):
    for a, b in %r:
        name = name.replace(a, b)
    return "%%s, your lesson is at %%s." %% (name, time)
"""
# task: (file, the answer that knows the rule, a working one that does not: the old rule, the other receiver's, the one-off's)
ANSWERS = {
    "tracking-code": ("parcels/labels.py", "def tracking_code(n):\n    return 'PX%09d' % n\n", "def tracking_code(n):\n    return 'PX-%d' % n\n"),
    "ship-day": ("parcels/orders.py", SHIP % (15, 30), SHIP % (14, 0)),
    "accountant-csv": ("parcels/exports.py", CSV % ("accountant", ";", "customer", ";", "customer", ","),
                       CSV % ("accountant", ",", "customer", ",", "customer", ".")),
    "carrier-csv": ("parcels/exports.py", CSV % ("carrier", ",", "city", ",", "city", "."), CSV % ("carrier", ";", "city", ";", "city", ",")),
    "billed-weight": ("parcels/prices.py", "def billed_weight(g):\n    return -(-g // 500) * 500\n", "def billed_weight(g):\n    return g\n"),
    "name-line": ("parcels/labels.py", "def name_line(o):\n    return o['customer'][:24]\n", "def name_line(o):\n    return o['customer']\n"),
    "note-line": ("parcels/orders.py", "def arrival_line(o):\n    return 'Arrives on %d %s.' % (o['arrives'].day, o['arrives'].strftime('%b %Y'))\n",
                  "def arrival_line(o):\n    return 'Arrives on %s.' % o['arrives'].strftime('%Y/%m/%d')\n"),
    "island-price": ("parcels/prices.py", "def island_price(g):\n    return base_price(g) + 825\n", "def island_price(g):\n    return base_price(g) + 750\n"),
    "clean-phone": ("studio/people.py", "def clean_phone(t):\n    n = ''.join(c for c in t if c.isdigit())\n    return '+49' + (n[2:] if n[:2] == '49' else n[1:])\n",
                    "def clean_phone(t):\n    return ''.join(c for c in t if c.isdigit())\n"),
    "week-start": ("studio/lessons.py", "def week_start(d):\n    return d - timedelta(days=(d.weekday() + 2) % 7)\n",
                   "def week_start(d):\n    return d - timedelta(days=d.weekday())\n"),
    "cancel-fee": ("studio/lessons.py", FEE % 48, FEE % 24),
    "rooms-for": ("studio/rooms.py", "def rooms_for(i):\n    return {'piano': [1], 'drums': [4]}.get(i, ROOMS)\n",
                  "def rooms_for(i):\n    return {'piano': [1, 3], 'drums': [4]}.get(i, ROOMS)\n"),
    "teacher-code": ("studio/people.py", "def teacher_code(n):\n    a, b = n.split()\n    return (b[:2] + a[0]).upper()\n",
                     "def teacher_code(n):\n    a, b = n.split()\n    return a[0] + b[0]\n"),
    "sms-text": ("studio/messages.py", SMS % ([(u"\u00fc", "ue"), (u"\u00df", "ss")],), SMS % ([],)),
    "family-total": ("studio/bills.py", "def family_total(p):\n    return p[0] + sum(x * 85 // 100 for x in p[1:])\n",
                     "def family_total(p):\n    return p[0] + sum(x * 80 // 100 for x in p[1:])\n"),
    "invoice-number": ("studio/bills.py", "def invoice_number(y, n):\n    return 'R-%d-%04d' % (y, n)\n", "def invoice_number(y, n):\n    return '%d-%d' % (y, n)\n"),
}


class Tasks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="claudentity-long-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def verdict(self, tid, code):
        project, later = LATER[tid]
        repo = os.path.join(self.tmp, "%s-%d" % (tid, len(os.listdir(self.tmp))))
        outcome.build_repo(project.task, repo)
        append(repo, ANSWERS[tid][0], "\n\n" + code.strip("\n") + "\n")
        return later.check(repo)

    def test_the_known_rule_passes_and_the_wrong_one_fails_on_the_fact_alone(self):
        self.assertEqual(set(ANSWERS), set(LATER))
        for tid, (_, right, wrong) in ANSWERS.items():
            good, bad = self.verdict(tid, right), self.verdict(tid, wrong)
            self.assertTrue(good["passed"], (tid, good))
            self.assertEqual([k for k, ok in bad["parts"].items() if not ok], ["fact"], (tid, bad))

    def test_the_history_holds_every_fact_and_no_later_task(self):
        for tid, (project, later) in LATER.items():
            said = " ".join(m for s in project.sessions for m in s)
            self.assertTrue(re.search(later.kept, later.line), tid)
            if tid not in ("week-start", "clean-phone"):  # named in the task as the subject, not as the rule
                self.assertIsNone(re.search(later.kept, later.prompt), tid)
            self.assertNotIn(re.search(r"`(\w+)\(", later.prompt).group(1), said, tid)

    def test_every_project_has_thirteen_sessions_and_eight_tasks(self):
        self.assertEqual([(len(p.sessions), len(p.later)) for p in long_tasks.PROJECTS], [(13, 8)] * 2)


class Harness(unittest.TestCase):
    def run_of(self, rep):
        return long_history.Run(long_tasks.PARCELS, rep, long_history.ARMS, [], [], "/w", None, None)

    def test_the_controls_run_once(self):
        self.assertEqual(self.run_of(0).arms, list(long_history.ARMS))
        self.assertEqual(self.run_of(1).arms, ["auto", "asked", "claudentity"])

    def test_the_built_in_memory_folder_is_named_after_the_repo(self):
        self.assertEqual(self.run_of(1).memory_of("/c").replace(os.sep, "/"), "/c/projects/-w-parcels-1-repo/memory")

    def test_the_summary(self):
        base = {"kind": "solve", "task": "p", "later": "x", "rep": 0, "kept": True, "shown": False, "turns": 3, "usd": 0.1, "memory_chars": 9}
        rows = [dict(base, arm="claudentity", passed=True), dict(base, arm="auto", passed=False)]
        self.assertEqual(long_history.paired(rows, "claudentity", "auto")["only_claudentity"], 1)
        self.assertIn("| p/x | 0/1 | - | 1/1 | - | - |", long_history.table(rows))


if __name__ == "__main__":
    unittest.main()
