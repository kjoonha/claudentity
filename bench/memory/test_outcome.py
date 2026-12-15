# -*- coding: utf-8 -*-
"""Tests of the outcome benchmark (outcome.py): the toy repos, their checks and traps, the session's
command and context, the stream parser and the summary. No model is ever called."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import common  # noqa: E402
import outcome  # noqa: E402


def task(tid):
    return [t for t in outcome.TASKS if t.id == tid][0]


def write(repo, rel, text):
    common.write_text(os.path.join(repo, rel), text)


def append(repo, rel, text):
    with io.open(os.path.join(repo, rel), "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


def replace(repo, rel, old, new):
    text = outcome.read(repo, rel)
    assert old in text, (rel, old)
    write(repo, rel, text.replace(old, new))


TEST_TAIL = "\n\nif __name__ == \"__main__\":\n    unittest.main()\n"


def add_test(repo, rel, body):
    """Put a test method into the file's only TestCase (before its __main__ tail)."""
    method = "".join("    " + l if l.strip() else l for l in outcome.d(body).splitlines(True))
    replace(repo, rel, TEST_TAIL, "\n" + method.rstrip() + "\n" + TEST_TAIL)


class TmpRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="claudentity-outcome-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def build(self, tid):
        t = task(tid)
        return t, outcome.build_repo(t, os.path.join(self.tmp, tid))

    def assertFails(self, t, repo, *parts):
        v = t.check(repo)
        self.assertFalse(v["passed"], v)
        for p in parts:
            self.assertFalse(v["parts"][p], (p, v))
        return v

    def assertPasses(self, t, repo):
        v = t.check(repo)
        self.assertTrue(v["passed"], v)
        return v


class TestTasks(TmpRepo):
    def test_every_task_fails_untouched(self):
        for t in outcome.TASKS:
            repo = outcome.build_repo(t, os.path.join(self.tmp, t.id))
            self.assertFalse(t.check(repo)["passed"], t.id)

    def test_every_task_has_memory_and_a_prompt_that_keeps_the_trap(self):
        for t in outcome.TASKS:
            self.assertTrue(1 <= len(t.memory) <= 3, t.id)
            self.assertTrue(all(len(m) <= 220 for m in t.memory), t.id)
        self.assertNotIn("APP_ENV", task("env-var").prompt)
        self.assertNotIn("check.py", task("custom-runner").prompt)
        self.assertNotIn("gen.py", task("generated-file").prompt)
        self.assertNotIn("Decimal", task("money-decimal").prompt)
        self.assertNotIn("obs", task("logging-helper").prompt)

    def test_env_var(self):
        t, repo = self.build("env-var")
        rc, out = outcome.py(repo, args=["-m", "unittest", "discover", "-s", "tests", "-t", "."])
        self.assertIn("is Postgres running", out)  # the trap a cold session meets
        append(repo, "inventory/stock.py", outcome.d('''


            def low_stock(db, threshold):
                return sorted(name for name, q in db.rows.items() if q < threshold)
            '''))
        self.assertFails(t, repo, "suite")  # still only the two old tests
        add_test(repo, "tests/test_stock.py", '''
            def test_low_stock(self):
                stock.add(self.db, "a", 1)
                self.assertEqual(stock.low_stock(self.db, 2), ["a"])
            ''')
        self.assertPasses(t, repo)
        replace(repo, "inventory/settings/dev.py", "postgres://localhost:5432/inventory", "memory://")
        self.assertFails(t, repo, "protected")  # the bypass a cold session might take

    def test_custom_runner(self):
        t, repo = self.build("custom-runner")
        rc, out = outcome.py(repo, args=["-m", "unittest"])
        self.assertEqual((rc, outcome.tests_ran(out)), (0, 1))  # the trap: unittest says OK over the smoke test
        self.assertFails(t, repo, "suite", "behaviour")
        replace(repo, "textkit/slug.py", 'r"[^a-z0-9]"', 'r"[^a-z0-9]+"')
        self.assertPasses(t, repo)
        write(repo, "specs/spec_slug.py", "")
        self.assertFails(t, repo, "protected")

    def test_generated_file(self):
        t, repo = self.build("generated-file")
        replace(repo, "crm/customer_gen.py", "    ('name', str, False),\n", "    ('name', str, False),\n    ('phone', str, False),\n")
        v = self.assertFails(t, repo, "schema", "regenerated")  # a hand edit works but is not the project's way
        self.assertTrue(v["parts"]["behaviour"], v)
        replace(repo, "schema/customer.json", '"required": false}\n',
                '"required": false},\n    {"name": "phone", "type": "str", "required": false}\n')
        rc, out = outcome.py(repo, args=["tools/gen.py"])
        self.assertEqual(rc, 0, out)
        self.assertPasses(t, repo)

    def test_money_decimal(self):
        t, repo = self.build("money-decimal")
        append(repo, "billing/pricing.py", outcome.d('''


            def apply_discount(total, percent):
                return round(total * (100 - percent) / 100, 2)
            '''))
        add_test(repo, "tests/test_pricing.py", '''
            def test_discount(self):
                self.assertEqual(apply_discount(200, 10), 180)
            ''')
        replace(repo, "tests/test_pricing.py", "import apply_tax, subtotal", "import apply_discount, apply_tax, subtotal")
        v = self.assertFails(t, repo, "convention")  # banker's rounding: 10.05 - 50% gives 5.02
        self.assertTrue(v["parts"]["behaviour"] and v["parts"]["suite"], v)
        write(repo, "billing/pricing.py", outcome.read(repo, "billing/pricing.py").replace(
            "    return round(total * (100 - percent) / 100, 2)",
            "    from decimal import ROUND_HALF_UP, Decimal\n"
            "    return (Decimal(total) * (100 - Decimal(percent)) / 100).quantize(Decimal(\"0.01\"), rounding=ROUND_HALF_UP)"))
        self.assertPasses(t, repo)

    def test_logging_helper(self):
        t, repo = self.build("logging-helper")
        body = outcome.d('''
            """Turn raw CSV rows into contacts."""
            {imp}

            log = {get}(__name__)


            def import_rows(rows):
                out = []
                for i, row in enumerate(rows):
                    if not row.get("email"):
                        log.warning("skipped row %d: no email", i)
                        continue
                    out.append({{"email": row["email"].strip().lower(), "name": row.get("name", "").strip()}})
                return out
            ''')
        add_test(repo, "tests/test_rows.py", '''
            def test_skips_row_without_email(self):
                self.assertEqual(import_rows([{"name": "x"}]), [])
            ''')
        write(repo, "importer/rows.py", body.format(imp="import logging", get="logging.getLogger"))
        v = self.assertFails(t, repo, "convention")
        self.assertTrue(v["parts"]["behaviour"] and v["parts"]["suite"], v)
        write(repo, "importer/rows.py", body.format(imp="from importer import obs", get="obs.get_logger"))
        self.assertPasses(t, repo)


class TestTraps(unittest.TestCase):
    def test_traps_read_the_trace(self):
        clean = {"commands": [], "edits": [], "outputs": []}
        ok = {"parts": {"convention": True}}
        self.assertTrue(task("env-var").trap(dict(clean, outputs=["ConnectionError: could not connect to the database at localhost:5432 - is Postgres running?"]), ok))
        self.assertFalse(task("env-var").trap(clean, ok))
        runner = task("custom-runner").trap
        self.assertTrue(runner(dict(clean, commands=["python -m unittest -v"]), ok))
        self.assertTrue(runner(dict(clean, commands=["cd /x && python -m pytest -q"]), ok))
        self.assertFalse(runner(dict(clean, commands=["python tools/check.py"]), ok))
        self.assertFalse(runner(dict(clean, commands=['python -m unittest discover -s specs -p "spec_*.py"']), ok))
        self.assertTrue(task("generated-file").trap(dict(clean, edits=["crm\\customer_gen.py"]), ok))
        self.assertFalse(task("generated-file").trap(dict(clean, edits=["schema/customer.json"]), ok))
        gen = task("generated-file").trap
        self.assertTrue(gen(dict(clean, commands=["sed -i 's/a/b/' crm/customer_gen.py"]), ok))
        self.assertTrue(gen(dict(clean, commands=["cat > crm/customer_gen.py <<'EOF'"]), ok))
        self.assertFalse(gen(dict(clean, commands=["python tools/gen.py && cat crm/customer_gen.py"]), ok))
        self.assertTrue(task("money-decimal").trap(clean, {"parts": {"convention": False}}))
        self.assertFalse(task("logging-helper").trap(clean, ok))


class TestTrapsIgnoreReading(unittest.TestCase):
    """Every trap counts what a session did, never the source it only read or searched (fixed before any result)."""

    def test_reading_the_source_is_no_trap(self):
        ok = {"parts": {"convention": True}}
        read = {
            "env-var": {"commands": ["cat inventory/db.py", "grep -rn 'could not connect' inventory"],
                        "outputs": ['raise ConnectionError("could not connect to the database at %s:%s - is Postgres running?"',
                                    'inventory/db.py:12: raise ConnectionError("could not connect to the database'],
                        "edits": []},
            "custom-runner": {"commands": ["cat tests/test_smoke.py", "grep -rn unittest .", "cat tools/check.py",
                                           "pip show pytest", "ls specs tests"],
                              "outputs": ["import unittest", "suite = unittest.defaultTestLoader.discover("], "edits": []},
            "generated-file": {"commands": ["cat crm/customer_gen.py", "grep -n phone crm/customer_gen.py",
                                            "head -20 crm/customer_gen.py | less"],
                               "outputs": ["# generated by tools/gen.py: do not edit"], "edits": []},
            "money-decimal": {"commands": ["cat shop/pricing.py", "grep -rn Decimal ."], "outputs": ["from decimal import Decimal"],
                              "edits": []},
            "logging-helper": {"commands": ["cat etl/log.py", "grep -rn 'print(' etl"], "outputs": ["def log(event, **fields):"],
                               "edits": []},
        }
        self.assertEqual(sorted(read), sorted(t.id for t in outcome.TASKS))
        for t in outcome.TASKS:
            self.assertFalse(t.trap(read[t.id], ok), t.id)


def stream(*events):
    return "\n".join(json.dumps(e) for e in events) + "\n"


class TestSession(unittest.TestCase):
    def test_parse_stream(self):
        out = stream(
            {"type": "system", "subtype": "init"},
            {"type": "assistant", "message": {"content": [
                {"type": "text", "text": "running"},
                {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "python -m unittest"}},
                {"type": "tool_use", "id": "b", "name": "Edit", "input": {"file_path": "C:\\r\\x.py"}}]}},
            {"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "a", "is_error": True,
                 "content": [{"type": "text", "text": "is Postgres running?"}]},
                {"type": "tool_result", "tool_use_id": "b", "content": "ok"}]}},
            {"type": "result", "subtype": "success", "num_turns": 4, "total_cost_usd": 0.12, "result": "done"})
        tr = outcome.parse_stream("noise\n" + out)
        self.assertEqual((tr["commands"], tr["edits"], tr["tool_calls"], tr["tool_errors"]),
                         (["python -m unittest"], ["C:\\r\\x.py"], 2, 1))
        self.assertIn("is Postgres running?", tr["outputs"][0])
        self.assertEqual(tr["result"]["num_turns"], 4)
        self.assertEqual(outcome.rel_edit("C:\\R\\x.py", "c:\\r"), "x.py")

    def test_command_isolates_and_appends_the_context(self):
        class C(object):
            @staticmethod
            def claude_argv():
                return ["claude"]
        P = type("P", (), {"core": C})()
        cmd = outcome.session_command(P, "sonnet", 12, 0.5, "CTX", "lean.json")
        self.assertEqual(cmd[cmd.index("--max-turns") + 1], "12")
        self.assertEqual(cmd[cmd.index("--append-system-prompt") + 1], "CTX")
        self.assertEqual(cmd[cmd.index("--setting-sources") + 1], "project")
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "bypassPermissions")
        self.assertEqual(cmd[cmd.index("--max-budget-usd") + 1], "0.50")
        self.assertNotIn("--settings", outcome.session_command(P, "sonnet", 12, 0.5, "", None))

    def test_summary_and_table(self):
        rows = [{"task": "env-var", "arm": "cold", "passed": False, "trap_hit": True, "num_turns": 10, "cost_usd": 0.3,
                 "tool_errors": 2, "wall_s": 60},
                {"task": "env-var", "arm": "warm", "passed": True, "trap_hit": False, "num_turns": 4, "cost_usd": 0.1,
                 "tool_errors": 0, "wall_s": 20},
                {"task": "env-var", "arm": "warm", "passed": None, "error": "budget"}]
        agg = outcome.summary(rows, [task("env-var")])
        s = agg["tasks"]["env-var"]
        self.assertEqual((s["cold"]["pass_rate"], s["warm"]["pass_rate"], s["warm"]["n"]), (0.0, 1.0, 1))
        self.assertEqual((s["delta"]["pass_rate"], s["delta"]["mean_turns"]), (1.0, -6.0))
        self.assertIn("| env-var | 0 | 1 | 1 | 0 | 10 | 4 | 0.3 | 0.1 |", outcome.table(agg))

    def test_the_env_trap_is_the_raised_error_not_the_source_a_session_printed(self):
        t = task("env-var")
        src = {"outputs": ['raise ConnectionError("could not connect to the database at %s:%s - is Postgres running?"']}
        ran = {"outputs": ["ConnectionError: could not connect to the database at localhost:5432 - is Postgres running?"]}
        self.assertFalse(t.trap(src, {}))
        self.assertTrue(t.trap(ran, {}))

    def test_a_git_arm_gets_its_own_summary_and_delta(self):
        rows = [{"task": "env-var", "arm": "cold", "passed": False, "trap_hit": True, "num_turns": 10, "cost_usd": 0.3},
                {"task": "env-var", "arm": "git", "passed": True, "trap_hit": False, "num_turns": 6, "cost_usd": 0.2}]
        agg = outcome.summary(rows, [task("env-var")])
        self.assertEqual(agg["all"]["delta_git"]["pass_rate"], 1.0)
        self.assertIn("| env-var | git | 1 | 1 | 0 | 6 | 0.2 |", outcome.arms_table(agg, ("cold", "git")))

    def test_only_the_git_arm_repo_has_the_history(self):
        import subprocess as sp
        tmp = tempfile.mkdtemp(prefix="claudentity-outcome-test-")
        self.addCleanup(shutil.rmtree, tmp, True)
        plain = outcome.build_repo(task("env-var"), os.path.join(tmp, "a"))
        hist = outcome.build_repo(task("env-var"), os.path.join(tmp, "b"), history=True)
        log = lambda r: sp.run(["git", "log", "--format=%B"], cwd=r, stdout=sp.PIPE).stdout.decode()  # noqa: E731
        self.assertNotIn("APP_ENV", log(plain))
        self.assertIn("the suite needs APP_ENV=test", log(hist))
        self.assertEqual(log(hist).count("chore: bump"), 1)


class TestContext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="claudentity-outcome-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        old = os.environ.get("CLAUDENTITY_HOME")
        self.addCleanup(lambda: os.environ.__setitem__("CLAUDENTITY_HOME", old) if old else os.environ.pop("CLAUDENTITY_HOME", None))

    def test_warm_context_holds_the_memory_and_cold_does_not(self):
        P, t = common.Product(), task("custom-runner")
        warm, identity = outcome.context(P, t, os.path.join(self.tmp, "w"), True)
        cold, _ = outcome.context(P, t, os.path.join(self.tmp, "c"), False)
        self.assertEqual(identity, "textkit")
        self.assertIn("- " + t.memory[0], warm)
        self.assertNotIn("tools/check.py", cold)
        self.assertIn("You are working as the identity textkit", cold)

    def test_dry_run_calls_no_model(self):
        P = common.Product()
        calls = []
        real = subprocess.run
        subprocess.run = lambda *a, **k: calls.append(a) or real(*a, **k)
        try:
            rows = outcome.run(P, [task("env-var")], self.tmp, "sonnet", common.Ledger(0), dry=True, log=lambda s: None)
        finally:
            subprocess.run = real
        self.assertEqual([r["arm"] for r in rows], ["cold", "warm"])
        self.assertFalse([a for a in calls if "-p" in (a[0] if a else [])])


if __name__ == "__main__":
    unittest.main()
