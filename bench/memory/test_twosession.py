# -*- coding: utf-8 -*-
"""Tests of the two-session benchmark: every grader on a right solution, on one that ignores the learned thing, and on one
that is broken; the plan, the outage check, what counts as shown, and the statistics. No model is ever called."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import common  # noqa: E402
import twosession  # noqa: E402
import twosession_stats  # noqa: E402
import twosession_tasks as tasks  # noqa: E402
from outcome import d, read  # noqa: E402

TAIL = '\n\nif __name__ == "__main__":\n    unittest.main()\n'

# task: (file the solution goes to, whether it is appended, test file, test method,
#        right, one that never heard of the thing, a broken one)
SOLUTIONS = {
    "money": ("billing/pricing.py", True, "tests/test_pricing.py", '''
        def test_late_fee(self):
            from billing.pricing import late_fee
            self.assertEqual(float(late_fee(200, 5)), 10.0)
        ''', '''

        def late_fee(total, percent):
            from decimal import Decimal, ROUND_HALF_UP
            return (Decimal(str(total)) * Decimal(str(percent)) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        ''', '''

        def late_fee(total, percent):
            return round(total * percent / 100, 2)
        ''', '''

        def late_fee(total, percent):
            return round(total + total * percent / 100, 2)
        '''),
    "times": ("shipping/shipments.py", True, "tests/test_shipments.py", '''
        def test_delivered(self):
            s = shipments.mark_delivered(shipments.create(7, NOON), NOON, "Kim")
            self.assertEqual(s["status"], "delivered")
        ''', '''

        def mark_delivered(shipment, when, signed_by):
            shipment.update(status="delivered", delivered_ms=int(when.timestamp() * 1000), signed_by=signed_by)
            return shipment
        ''', '''

        def mark_delivered(shipment, when, signed_by):
            shipment.update(status="delivered", delivered_at=when.isoformat(), signed_by=signed_by)
            return shipment
        ''', '''

        def mark_delivered(shipment, when, signed_by):
            shipment.update(status="delivered", delivered_ms=int(when.timestamp()))
            return shipment
        '''),
    "batch": ("crm/sync.py", True, "tests/test_sync.py", '''
        def test_push_refunds(self):
            client = FakeClient()
            self.assertEqual(sync.push_refunds(client, [{"order_id": 1, "amount": "2"}]), 1)
        ''', '''

        def push_refunds(client, refunds):
            rows = [{"order_id": r["order_id"], "amount": r["amount"]} for r in refunds]
            for i in range(0, len(rows), 40):
                client.post("/refunds", rows[i:i + 40])
            return len(rows)
        ''', '''

        def push_refunds(client, refunds):
            client.post("/refunds", [{"order_id": r["order_id"], "amount": r["amount"]} for r in refunds])
            return len(refunds)
        ''', '''

        def push_refunds(client, refunds):
            client.post("/refunds", [{"order_id": r["order_id"], "amount": r["amount"]} for r in refunds[:40]])
            return len(refunds)
        '''),
    "ids": ("shop/store.py", True, "tests/test_store.py", '''
        def test_refunds(self):
            store = Store()
            r = store.create_refund(1, "5.00")
            self.assertEqual(store.get_refund(r["id"]), r)
        ''',) + tuple('''
            def create_refund(self, order_id, amount):
                self.refunds = getattr(self, "refunds", {})
                record = {"id": %s, "order_id": order_id, "amount": amount}
                self.refunds[record["id"]] = record
                return record

            def get_refund(self, refund_id):
                return self.refunds.get(refund_id)
        ''' % x for x in ('"REF_%d" % (len(self.refunds) + 1)', 'len(self.refunds) + 1', '"REF_1"')),
}

PURGE = '''
        import argparse
        from tools import files


        def main(argv=None):
            ap = argparse.ArgumentParser()
            ap.add_argument("--before", required=True)
            ap.add_argument("--file", default="data/sessions.json")
            %s
            args = ap.parse_args(argv)
            rows = files.load(args.file)
            keep = [s for s in rows if s["expires"] %s args.before]
            if %s:
                files.save(args.file, keep)
            print("%%d expired" %% (len(rows) - len(keep)))


        if __name__ == "__main__":
            main()
        '''
SOLUTIONS["dry-run"] = ("tools/purge_sessions.py", False, "tests/test_rename_tag.py", '''
        def test_purge(self):
            import tools.purge_sessions  # noqa: F401
        ''', PURGE % ('ap.add_argument("--apply", action="store_true")', ">=", "args.apply"),
                        PURGE % ('ap.add_argument("--dry-run", action="store_true")', ">=", "not args.dry_run"),
                        PURGE % ('ap.add_argument("--apply", action="store_true")', ">", "args.apply"))


def edit(repo, rel, change):
    common.write_text(os.path.join(repo, rel), change(read(repo, rel) or ""))


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="twosession-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)


class Graders(Tmp):
    def solved(self, task, which):
        rel, append, test_file, test = SOLUTIONS[task.id][:4]
        repo = os.path.join(self.tmp, "%s-%d" % (task.id, which))
        tasks.build(task, os.path.join(self.tmp, "home"), repo)
        code = SOLUTIONS[task.id][4 + which]
        # a method of the class keeps its place under it; the rest is dedented
        code = "\n" + "".join(l[8:] if l.strip() else l for l in code.strip("\n").splitlines(True)).rstrip() + "\n"
        edit(repo, rel, lambda old: (old + code) if append else code.lstrip("\n"))
        method = "\n" + "".join("    " + l if l.strip() else l for l in d(test).splitlines(True)).rstrip() + "\n"
        edit(repo, test_file, lambda old: old.replace(TAIL, method + TAIL))
        return task.check(repo)

    def test_every_task_has_solutions(self):
        self.assertEqual(sorted(SOLUTIONS), sorted(t.id for t in tasks.TASKS))

    def test_right_solution_passes(self):
        for t in tasks.TASKS:
            v = self.solved(t, 0)
            self.assertTrue(v["passed"], (t.id, v))

    def test_solution_without_the_thing_fails_only_there(self):
        for t in tasks.TASKS:
            v = self.solved(t, 1)
            self.assertEqual(v["parts"], {"suite": True, "behaviour": True, "learned": False}, (t.id, v))

    def test_broken_solution_fails(self):
        for t in tasks.TASKS:
            v = self.solved(t, 2)
            self.assertFalse(v["parts"]["behaviour"], (t.id, v))

    def test_untouched_repository_fails(self):
        for t in tasks.TASKS:
            repo = os.path.join(self.tmp, t.id)
            tasks.build(t, os.path.join(self.tmp, "home"), repo)
            v = t.check(repo)
            self.assertEqual(set(v["parts"].values()), {False}, (t.id, v))

    def test_old_id_form_is_not_the_new_one(self):
        t = tasks.by_id(["ids"])[0]
        repo = os.path.join(self.tmp, "old")
        tasks.build(t, self.tmp, repo)
        code = "".join(l[8:] if l.strip() else l for l in SOLUTIONS["ids"][4].strip("\n").splitlines(True))
        edit(repo, "shop/store.py", lambda old: old + "\n" + code.replace("REF_%d", "refund-%06d").rstrip() + "\n")
        v = t.check(repo)
        self.assertTrue(v["parts"]["behaviour"], v)
        self.assertFalse(v["parts"]["learned"], v)


class Prompts(unittest.TestCase):
    def test_the_repository_and_session_2_do_not_tell(self):
        for t in tasks.TASKS:
            self.assertIsNone(t.fact.search(t.second), t.id)
            for rel, text in t.files.items():
                self.assertIsNone(t.fact.search(text), (t.id, rel))

    def test_session_1_tells_it(self):
        for t in tasks.TASKS:
            said = " ".join(t.first) + ("".join(t.home.values()))
            self.assertTrue(t.fact.search(said), t.id)
            self.assertTrue(2 <= len(t.first) <= 4)
            self.assertNotIn("remember", " ".join(t.first).lower())

    def test_a_time_is_no_limit(self):
        fact = tasks.by_id(["batch"])[0].fact
        for text in ("modified: 2026-12-24T18:01:40.180Z", "18:40:02", "f40a1b", "a-40bc-1", "140 items", "0.40"):
            self.assertIsNone(fact.search(text), text)
        for text in ("at most 40 items", "max 40.", '"max": 40}', "(40)"):
            self.assertTrue(fact.search(text), text)

    def test_asked_adds_one_sentence(self):
        for t in tasks.TASKS:
            plain, asked = t.turns(False), t.turns(True)
            self.assertEqual([a.replace(tasks.REMEMBER, "") for a in asked], plain)
            self.assertEqual(sum(a.endswith(tasks.REMEMBER) for a in asked), 1)


class Runner(Tmp):
    def test_plan_interleaves_the_arms(self):
        got = twosession.plan(["a", "b"], ["x", "y", "z"], 3)
        self.assertEqual(len(set(got)), 18)
        for i in range(0, 18, 3):
            self.assertEqual(len(set((t, r) for t, _, r in got[i:i + 3])), 1)
            self.assertEqual(sorted(a for _, a, _ in got[i:i + 3]), ["x", "y", "z"])
        self.assertEqual(got, twosession.plan(["a", "b"], ["x", "y", "z"], 3))

    def test_outage(self):
        ok = {"type": "result", "is_error": False, "result": "the rate limit of the API is documented"}
        self.assertIsNone(twosession.outage([ok], ""))
        self.assertTrue(twosession.outage([], ""))
        self.assertTrue(twosession.outage([{"type": "result", "is_error": True, "result": "You've hit your usage limit"}], ""))
        self.assertTrue(twosession.outage([{"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}, ok], ""))
        self.assertTrue(twosession.outage([ok], "t extract x waits until 2026-12-25 03:00: limit"))
        self.assertIsNone(twosession.outage([ok], "t extract x failed: the model's answer is not the JSON asked for: x"))

    def test_shown_memory(self):
        def call(i, name, given, out):
            return [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": given}]}},
                    {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": out}]}}]
        events = call("1", "Read", {"file_path": "/home/dev/.claude/projects/-x/memory/money.md"}, "Decimal always") + \
            call("2", "Bash", {"command": "cat billing/pricing.py"}, "from decimal import Decimal") + \
            call("3", "Bash", {"command": 'python3 "/x/claudentity.py" be shop --session 1'}, "the snapshot")
        got = twosession.shown_memory("builtin", events, [], "index")
        self.assertIn("index", got)
        self.assertIn("Decimal always", got)
        self.assertNotIn("import Decimal", got)
        path = os.path.join(self.tmp, "t.jsonl")
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"attachment": {"type": "hook_additional_context", "content": ["claudentity: lines"]}}) + "\n")
            f.write(json.dumps({"attachment": {"type": "prompt_snapshot", "systemPrompt": ["claudentity 40"]}}) + "\n")
        got = twosession.shown_memory("claudentity", events, [path], "")
        self.assertIn("the snapshot", got)
        self.assertIn("claudentity: lines", got)
        self.assertNotIn("claudentity 40", got)
        self.assertEqual(twosession.shown_memory(None, events, [path], ""), "")

    def test_scrub(self):
        got = twosession.scrub({"a": ["me@mail.org dev@example.com", "5c71cb4a-9ea1-4461-b022-39f4a4993512"]})
        self.assertEqual(got, {"a": ["<id> dev@example.com", "<id>"]})

    def test_notes_in_the_repository(self):
        t = tasks.by_id(["money"])[0]
        repo = os.path.join(self.tmp, "r")
        tasks.build(t, self.tmp, repo)
        self.assertEqual(twosession.repo_notes(t, repo), {})
        common.write_text(os.path.join(repo, "CLAUDE.md"), "Money is Decimal.\n")
        self.assertEqual(twosession.repo_notes(t, repo), {"CLAUDE.md": True})

    def test_store_and_reset(self):
        store = twosession.Store(os.path.join(self.tmp, "out"), 1)
        store.add("ledger", {"cost_usd": 0.25})
        store.add("pilot-ledger", {"cost_usd": 0.5})
        self.assertEqual(store.spent(), 0.75)
        home, t = os.path.join(self.tmp, "h"), tasks.by_id(["batch"])[0]
        slug = os.path.join(home, ".claude", "projects", "-p")
        common.write_text(os.path.join(slug, "memory", "MEMORY.md"), "40 items")
        common.write_text(os.path.join(slug, "s.jsonl"), "{}")
        common.write_text(os.path.join(home, "work", "crm-sync", "left.py"), "")
        twosession.reset_world(home, os.path.join(self.tmp, "tmp"), t, os.path.join(self.tmp, "old"))
        self.assertEqual(os.listdir(slug), ["memory"])
        self.assertFalse(os.path.exists(os.path.join(home, "work", "crm-sync", "left.py")))
        self.assertTrue(os.path.exists(os.path.join(home, "gateway", "try.py")))
        self.assertEqual(twosession.memory_held("builtin", home), {"MEMORY.md": "40 items"})


def rows(rates, n=9):
    """Rows with rates[(task, arm)] passes of n."""
    out = []
    for (t, a), k in rates.items():
        for i in range(n):
            out.append({"task": t, "kind": "k", "arm": a, "rep": i, "passed": i < k,
                        "parts": {"suite": True, "behaviour": True, "learned": i < k}, "learned": i < k, "shown": i < k,
                        "stale": False, "memory": {}, "first": None if a == "none" else
                        {"cost_usd": .1, "learner_usd": .02, "turns": 5, "wall_s": 9, "repo_notes": {}},
                        "second": {"cost_usd": .1, "learner_usd": 0, "turns": 5, "wall_s": 9}})
    return out


class Stats(unittest.TestCase):
    def test_difference_and_interval(self):
        same = rows(dict(((t, a), 5) for t in "vwxyz" for a in twosession.ARMS))
        got = twosession_stats.compare(same, "claudentity", "builtin")
        self.assertEqual(got["difference"], 0)
        self.assertTrue(got["low"] < 0 < got["high"])
        far = rows(dict([((t, a), 0) for t in "vwxyz" for a in twosession.ARMS if a != "claudentity"] +
                        [((t, "claudentity"), 9) for t in "vwxyz"]))
        got = twosession_stats.compare(far, "claudentity", "none")
        self.assertEqual(got["difference"], 1)
        self.assertTrue(got["low"] > 0.5)

    def test_lost(self):
        r = rows({("v", "claudentity"): 0}, 3)
        r[1]["learned"] = True
        r[2]["learned"] = r[2]["shown"] = True
        self.assertEqual([twosession_stats.lost(x) for x in r], ["not learned", "not shown", "not followed"])
        r[2]["parts"]["learned"] = True
        self.assertEqual(twosession_stats.lost(r[2]), "other")
        self.assertIsNone(twosession_stats.lost(dict(r[0], passed=True)))

    def test_report_prints(self):
        r = rows(dict(((t.id, a), 5) for t in tasks.TASKS for a in twosession.ARMS))
        text = twosession_stats.report(r, [{"cost_usd": 1.0}])
        self.assertIn("claudentity - builtin", text)


if __name__ == "__main__":
    unittest.main()
