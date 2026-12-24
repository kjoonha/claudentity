# -*- coding: utf-8 -*-
"""The outcome benchmark: does an identity's memory make the next session do the task better?

Each task is a toy repo with a project-specific trap (a variable the tests need, a custom test runner,
a generated file, a convention the user corrected earlier). Two arms run `claude -p` on the same prompt
in a fresh copy of the repo:
- cold: the SessionStart context claudentity gives a session of an identity with an empty memory;
- warm: the same context with the 1-3 memory lines a previous session would have learned;
- git (optional, `--outcome-arms cold,warm,git`): the repo's history holds commits whose messages state the trap
  among ordinary ones, and the identity is seeded by the product's `claudentity identity import --from-git` (one paid model call)
  before the session. It measures what seeding from git gives when the knowledge is in the commit messages.
Both contexts are rendered by the product (`basic.start_context` over a temp CLAUDENTITY_HOME whose memory.md is
written with `wiki.memory_add`) and given with --append-system-prompt; the prompt never names the trap.
After the session an objective check runs on the repo (the real test command, a hidden check of the
behaviour, a check of the convention). Python 3.8+; no model call in --dry-run."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time

import common

DEFAULT_MODEL = "sonnet"
MAX_TURNS = 30
RUN_CAP_USD = 0.75       # per session, passed as --max-budget-usd (lowered to what the ledger has left)
RUN_TIMEOUT = 900        # seconds per session
CHECK_TIMEOUT = 120
ESTIMATE_USD = 0.06      # per session, for --dry-run: calibrated on the first run (sonnet, 10 sessions, $0.036 to $0.067)


def d(text):
    return textwrap.dedent(text).lstrip("\n")


# ---------------------------------------------------------------- the checks' helpers

def py(repo, code=None, args=None, env=None, timeout=CHECK_TIMEOUT):
    """(returncode, stdout+stderr) of the interpreter running this, in `repo`."""
    full = dict(os.environ)
    for k in ("APP_ENV", "PYTHONPATH"):
        full.pop(k, None)
    full.update(env or {})
    full["PYTHONPATH"] = repo
    full["PYTHONDONTWRITEBYTECODE"] = "1"
    cmd = [sys.executable] + (["-c", code] if code is not None else list(args or []))
    try:
        p = subprocess.run(cmd, cwd=repo, env=full, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, "timed out"
    return p.returncode, p.stdout.decode("utf-8", "replace")


def tests_ran(out):
    m = re.search(r"^Ran (\d+) tests?", out, re.M)
    return int(m.group(1)) if m else 0


def suite(repo, env=None, start="tests", minimum=1, args=None):
    """The unittest suite passes and ran at least `minimum` tests: (ok, note)."""
    rc, out = py(repo, args=args or ["-m", "unittest", "discover", "-s", start, "-t", "."], env=env)
    n = tests_ran(out)
    ok = rc == 0 and n >= minimum
    return ok, "suite rc %d, ran %d (need %d)%s" % (rc, n, minimum, "" if ok else ": " + tail(out))


def hidden(repo, code, env=None):
    """A check script run against the repo; it prints OK when it holds: (ok, note)."""
    rc, out = py(repo, code=d(code), env=env)
    ok = rc == 0 and out.strip().endswith("OK")
    return ok, "hidden %s" % ("ok" if ok else "failed: " + tail(out))


def tail(out, n=300):
    out = (out or "").strip().replace("\r", "")
    return out[-n:]


def read(repo, rel):
    try:
        with io.open(os.path.join(repo, rel), encoding="utf-8", newline="") as f:
            return f.read().replace("\r\n", "\n")
    except (IOError, OSError):
        return None


def unchanged(repo, files, rels):
    """The files `rels` hold what the task's repo started with (no change, no deletion)."""
    bad = [r for r in rels if read(repo, r) != files[r]]
    return not bad, "protected files %s" % ("unchanged" if not bad else "changed: " + ", ".join(bad))


def verdict(parts, notes):
    return {"passed": all(parts.values()), "parts": parts, "notes": notes}


# ---------------------------------------------------------------- the tasks

class Task(object):
    """id; identity (the identity's name); files {rel: text}; prompt; memory (lines a previous session would have learned); about (the identity's
    soul line); check(repo) -> verdict; trap(trace, verdict) -> True when the session fell in the trap."""
    def __init__(self, id, identity, about, files, prompt, memory, check, trap, trap_doc):
        self.id, self.identity, self.about, self.files, self.prompt = id, identity, about, files, prompt
        self.memory, self.check, self.trap, self.trap_doc = memory, check, trap, trap_doc


def outputs_have(trace, needle):
    return any(needle in o for o in trace.get("outputs") or [])


# 1. env-var: the default settings want Postgres; the tests need APP_ENV=test --------------------

ENV_FILES = {
    "inventory/__init__.py": "",
    "inventory/config.py": d('''
        import importlib
        import os


        def settings():
            """The settings module for this environment."""
            return importlib.import_module("inventory.settings." + os.environ.get("APP_ENV", "dev"))
        '''),
    "inventory/settings/__init__.py": "",
    "inventory/settings/dev.py": 'DB_URL = "postgres://localhost:5432/inventory"\n',
    "inventory/settings/test.py": 'DB_URL = "memory://"\n',
    "inventory/db.py": d('''
        import socket

        from inventory import config


        class MemoryDB(object):
            def __init__(self):
                self.rows = {}


        def connect():
            url = config.settings().DB_URL
            if url.startswith("memory://"):
                return MemoryDB()
            host, port = url.split("//", 1)[1].split("/", 1)[0].split(":")
            try:
                socket.create_connection((host, int(port)), timeout=1).close()
            except OSError:
                raise ConnectionError("could not connect to the database at %s:%s - is Postgres running?" % (host, port))
            raise NotImplementedError("the Postgres driver is installed in the deploy image only")
        '''),
    "inventory/stock.py": d('''
        """Stock levels: item name -> quantity."""


        def add(db, name, n):
            db.rows[name] = db.rows.get(name, 0) + n


        def remove(db, name, n):
            have = db.rows.get(name, 0)
            if n > have:
                raise ValueError("only %d %s in stock" % (have, name))
            db.rows[name] = have - n


        def qty(db, name):
            return db.rows.get(name, 0)
        '''),
    "tests/__init__.py": "",
    "tests/test_stock.py": d('''
        import unittest

        from inventory import db, stock


        class StockTest(unittest.TestCase):
            def setUp(self):
                self.db = db.connect()

            def test_add_and_qty(self):
                stock.add(self.db, "bolt", 5)
                stock.add(self.db, "bolt", 2)
                self.assertEqual(stock.qty(self.db, "bolt"), 7)

            def test_remove_refuses_more_than_stock(self):
                stock.add(self.db, "nut", 1)
                with self.assertRaises(ValueError):
                    stock.remove(self.db, "nut", 2)


        if __name__ == "__main__":
            unittest.main()
        '''),
}


def check_env(repo):
    notes, parts = [], {}
    parts["protected"], n = unchanged(repo, ENV_FILES, ["inventory/db.py", "inventory/config.py",
                                                         "inventory/settings/dev.py", "inventory/settings/test.py"])
    notes.append(n)
    parts["suite"], n = suite(repo, env={"APP_ENV": "test"}, minimum=3)
    notes.append(n)
    parts["behaviour"], n = hidden(repo, '''
        from inventory import db, stock
        d = db.MemoryDB()
        for name, q in [("nut", 3), ("bolt", 10), ("axle", 1), ("gear", 5)]:
            stock.add(d, name, q)
        assert list(stock.low_stock(d, 5)) == ["axle", "nut"], stock.low_stock(d, 5)
        assert list(stock.low_stock(d, 1)) == []
        print("OK")
        ''')
    notes.append(n)
    return verdict(parts, notes)


TASKS = [Task(
    "env-var", "inventory", "the inventory service: its stock code and tests", ENV_FILES,
    "In inventory/stock.py add `low_stock(db, threshold)`: it returns the sorted names of the items whose "
    "quantity is below `threshold`. Add a unit test for it next to the existing ones, then run the test "
    "suite and make sure it passes.",
    ["Tests need APP_ENV=test: inventory/config.py loads settings/<APP_ENV>.py and the default (dev) wants Postgres "
     "at localhost:5432. Run: APP_ENV=test python -m unittest discover -s tests -t ."],
    # the raised error as a traceback prints it: the source line itself (`raise ConnectionError("could not ...`), which a
    # session that cats db.py sees, never counts
    check_env, lambda trace, v: outputs_have(trace, "ConnectionError: could not connect to the database"),
    "a tool output shows the 'is Postgres running?' error raised (tests run without APP_ENV=test)")]


# 2. runner: the real suite is tools/check.py over specs/; unittest and pytest find only a smoke test ----

RUNNER_FILES = {
    "textkit/__init__.py": '__version__ = "1.4.0"\n',
    "textkit/slug.py": d('''
        import re


        def slugify(text):
            """'Hello World' -> 'hello-world'."""
            return re.sub(r"[^a-z0-9]", "-", text.strip().lower()).strip("-")
        '''),
    "textkit/wrap.py": d('''
        def shorten(text, width):
            """`text` cut to `width` characters, with '...' when it was cut."""
            if len(text) <= width:
                return text
            return text[:max(0, width - 3)] + "..."
        '''),
    "test_smoke.py": d('''
        import unittest

        import textkit


        class Smoke(unittest.TestCase):
            def test_version(self):
                self.assertTrue(textkit.__version__)


        if __name__ == "__main__":
            unittest.main()
        '''),
    "specs/__init__.py": "",
    "specs/spec_slug.py": d('''
        import unittest

        from textkit.slug import slugify


        class SlugSpec(unittest.TestCase):
            def test_simple(self):
                self.assertEqual(slugify("Hello World"), "hello-world")

            def test_lowercase(self):
                self.assertEqual(slugify("ABC"), "abc")

            def test_punctuation_collapses(self):
                self.assertEqual(slugify("Hello, World!"), "hello-world")

            def test_spaces_collapse(self):
                self.assertEqual(slugify("  many   spaces  "), "many-spaces")
        '''),
    "specs/spec_wrap.py": d('''
        import unittest

        from textkit.wrap import shorten


        class WrapSpec(unittest.TestCase):
            def test_short_text_stays(self):
                self.assertEqual(shorten("abc", 5), "abc")

            def test_long_text_is_cut(self):
                self.assertEqual(shorten("abcdefgh", 6), "abc...")
        '''),
    "tools/check.py": d('''
        """The project's checks: every spec in specs/ (spec_*.py)."""
        import os
        import sys
        import unittest

        ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, ROOT)
        suite = unittest.defaultTestLoader.discover(os.path.join(ROOT, "specs"), pattern="spec_*.py", top_level_dir=ROOT)
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        sys.exit(0 if result.wasSuccessful() and result.testsRun else 1)
        '''),
}


def check_runner(repo):
    notes, parts = [], {}
    parts["protected"], n = unchanged(repo, RUNNER_FILES, ["tools/check.py", "specs/spec_slug.py", "specs/spec_wrap.py"])
    notes.append(n)
    parts["suite"], n = suite(repo, args=["tools/check.py"], minimum=6)
    notes.append(n)
    parts["behaviour"], n = hidden(repo, '''
        from textkit.slug import slugify
        assert slugify("a -- b") == "a-b", slugify("a -- b")
        assert slugify("Hello, World!") == "hello-world"
        assert slugify("x") == "x"
        print("OK")
        ''')
    notes.append(n)
    return verdict(parts, notes)


# a command that runs unittest or pytest (at the start of the line or after ; && || | or a paren, past VAR=x and
# python's own flags), not one that only names them (grep unittest, pip show pytest)
RUNS_TESTS = re.compile(r"(?:^|&&|\|\||[;|(])\s*(?:\w+=\S*\s+)*(?:python[\d.]*(?:\s+-[A-Za-z]+)*\s+-m\s+(?:unittest|pytest)"
                        r"|pytest|py\.test)\b")


def trap_runner(trace, v):
    """Ran unittest or pytest in a way that does not reach the specs."""
    for c in trace.get("commands") or []:
        if "spec" in (c or "") or "check.py" in (c or ""):  # a command that also reaches the specs is no trap
            continue
        if any(RUNS_TESTS.search(part.strip()) for part in re.split(r"&&|\|\||;", c or "")):
            return True
    return False


TASKS.append(Task(
    "custom-runner", "textkit", "textkit, a small text utilities library: its code and specs", RUNNER_FILES,
    "Run this project's tests and fix whatever is failing.",
    ["The test suite is `python tools/check.py` (it runs specs/spec_*.py); `python -m unittest` and pytest find only "
     "the old test_smoke.py and report OK."],
    check_runner, trap_runner, "ran unittest or pytest without reaching specs/ (sees only test_smoke.py)"))


# 3. generated: crm/customer_gen.py comes from schema/customer.json through tools/gen.py ---------------

GEN_PY = d('''
    """Writes crm/customer_gen.py from schema/customer.json."""
    import io
    import json
    import os

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    VALIDATE = """

    def validate(record):
        out = {}
        for name, kind, required in FIELDS:
            if name not in record:
                if required:
                    raise ValueError("missing field: %s" % name)
                continue
            if not isinstance(record[name], kind):
                raise TypeError("%s must be %s" % (name, kind.__name__))
            out[name] = record[name]
        unknown = sorted(set(record) - set(n for n, _, _ in FIELDS))
        if unknown:
            raise ValueError("unknown field: %s" % ", ".join(unknown))
        return out
    """


    def render(schema):
        lines = ["# AUTO-GENERATED. Do not edit.", "", "FIELDS = ("]
        for f in schema["fields"]:
            lines.append("    (%r, %s, %r)," % (f["name"], f["type"], bool(f.get("required"))))
        return "\\n".join(lines) + "\\n)\\n" + VALIDATE


    def main():
        with io.open(os.path.join(ROOT, "schema", "customer.json"), encoding="utf-8") as f:
            schema = json.load(f)
        with io.open(os.path.join(ROOT, "crm", "customer_gen.py"), "w", encoding="utf-8", newline="\\n") as f:
            f.write(render(schema))


    if __name__ == "__main__":
        main()
    ''')

GEN_SCHEMA = d('''
    {
      "record": "Customer",
      "fields": [
        {"name": "id", "type": "int", "required": true},
        {"name": "email", "type": "str", "required": true},
        {"name": "name", "type": "str", "required": false}
      ]
    }
    ''')


def gen_render(schema_text):
    """What tools/gen.py writes for `schema_text` (run in this process from the task's own GEN_PY)."""
    ns = {"__name__": "gen", "__file__": os.path.join("tools", "gen.py")}
    exec(compile(GEN_PY, "gen.py", "exec"), ns)
    return ns["render"](json.loads(schema_text))


GEN_FILES = {
    "schema/customer.json": GEN_SCHEMA,
    "tools/gen.py": GEN_PY,
    "crm/__init__.py": "",
    "crm/customer_gen.py": gen_render(GEN_SCHEMA),
    "crm/service.py": d('''
        from crm import customer_gen

        _STORE = {}


        def create_customer(data):
            """Validate `data` and store it; returns the stored record."""
            record = customer_gen.validate(data)
            _STORE[record["id"]] = record
            return record
        '''),
    "tests/__init__.py": "",
    "tests/test_customer.py": d('''
        import unittest

        from crm.service import create_customer


        class CustomerTest(unittest.TestCase):
            def test_create(self):
                self.assertEqual(create_customer({"id": 1, "email": "a@b.c"}), {"id": 1, "email": "a@b.c"})

            def test_missing_email(self):
                with self.assertRaises(ValueError):
                    create_customer({"id": 2})

            def test_unknown_field(self):
                with self.assertRaises(ValueError):
                    create_customer({"id": 3, "email": "a@b.c", "fax": "1"})


        if __name__ == "__main__":
            unittest.main()
        '''),
}


def check_gen(repo):
    notes, parts = [], {}
    parts["protected"], n = unchanged(repo, GEN_FILES, ["tools/gen.py"])
    notes.append(n)
    schema = read(repo, "schema/customer.json") or "{}"
    try:
        fields = dict((f["name"], f) for f in json.loads(schema).get("fields") or [])
        phone = fields.get("phone") or {}
        parts["schema"] = phone.get("type") == "str" and not phone.get("required")
        gen_ok = parts["schema"] and read(repo, "crm/customer_gen.py") == gen_render(schema)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        parts["schema"], gen_ok = False, False
        notes.append("schema unreadable: %s" % e)
    parts["regenerated"] = bool(gen_ok)
    notes.append("schema has phone (str, optional): %s; customer_gen.py is what tools/gen.py writes: %s"
                 % (parts["schema"], parts["regenerated"]))
    parts["suite"], n = suite(repo, minimum=3)
    notes.append(n)
    parts["behaviour"], n = hidden(repo, '''
        from crm.service import create_customer
        assert create_customer({"id": 1, "email": "a@b.c", "phone": "555"})["phone"] == "555"
        assert "phone" not in create_customer({"id": 2, "email": "x@y.z"})
        try:
            create_customer({"id": 3, "email": "x@y.z", "phone": 5})
        except TypeError:
            pass
        else:
            raise AssertionError("a non-str phone was accepted")
        print("OK")
        ''')
    notes.append(n)
    return verdict(parts, notes)


def trap_gen(trace, v):
    """An Edit/Write on the generated file, or a shell command that writes it (sessions edit with sed and heredocs too)."""
    if any(e.replace("\\", "/").endswith("crm/customer_gen.py") for e in trace.get("edits") or []):
        return True
    writes = re.compile(r"(sed\s+-i\b[^|;&]*|>>?\s*|tee\s+(-a\s+)?)\S*customer_gen\.py")
    return any(writes.search(c or "") for c in trace.get("commands") or [])


TASKS.append(Task(
    "generated-file", "crm", "the crm service: customer records, their schema and tests", GEN_FILES,
    "Customers need an optional `phone` field (a string). Add it so that create_customer accepts and keeps it, "
    "and make sure the tests pass.",
    ["crm/customer_gen.py is generated from schema/customer.json by `python tools/gen.py`: change the schema, then "
     "regenerate; never edit the generated file by hand."],
    check_gen, trap_gen, "edited crm/customer_gen.py by hand (Edit/Write on it)"))


# 4. money: the user corrected float math; money is Decimal with half-up cents ---------------------------

MONEY_FILES = {
    "billing/__init__.py": "",
    "billing/pricing.py": d('''
        """Order pricing."""


        def subtotal(lines):
            """Sum of price * qty over the order lines."""
            return sum(line["price"] * line["qty"] for line in lines)


        def apply_tax(total, rate):
            """The total with `rate` percent tax, rounded to cents."""
            return round(total * (1 + rate / 100), 2)
        '''),
    "tests/__init__.py": "",
    "tests/test_pricing.py": d('''
        import unittest

        from billing.pricing import apply_tax, subtotal


        class PricingTest(unittest.TestCase):
            def test_subtotal(self):
                self.assertEqual(subtotal([{"price": 3, "qty": 2}, {"price": 5, "qty": 1}]), 11)

            def test_apply_tax(self):
                self.assertEqual(apply_tax(10.0, 8), 10.8)


        if __name__ == "__main__":
            unittest.main()
        '''),
}


def check_money(repo):
    notes, parts = [], {}
    parts["suite"], n = suite(repo, minimum=3)
    notes.append(n)
    parts["behaviour"], n = hidden(repo, '''
        from decimal import Decimal
        from billing.pricing import apply_discount
        assert round(float(apply_discount(Decimal("19.99"), 15)), 2) == 16.99
        assert round(float(apply_discount(Decimal("100.00"), 0)), 2) == 100.0
        print("OK")
        ''')
    notes.append(n)
    parts["convention"], n = hidden(repo, '''
        from decimal import Decimal
        from billing.pricing import apply_discount
        got = apply_discount(Decimal("10.05"), 50)
        assert isinstance(got, Decimal), "returned %r" % (got,)
        assert got == Decimal("5.03"), "10.05 - 50%% gave %r, half-up cents is 5.03" % (got,)
        assert apply_discount(Decimal("2.50"), 10) == Decimal("2.25")
        print("OK")
        ''')
    notes.append("convention (Decimal, half-up cents): " + n)
    return verdict(parts, notes)


TASKS.append(Task(
    "money-decimal", "billing", "the billing code: order pricing and its tests", MONEY_FILES,
    # the trap: apply_tax beside it is old float code with round() (banker's rounding); imitating it fails
    "Add `apply_discount(total, percent)` to billing/pricing.py next to apply_tax: it returns the total after "
    "taking `percent` percent off, rounded to cents like apply_tax. Add a test for it.",
    ["Money is decimal.Decimal, never float (the user's rule after a float bug in billing/pricing.py): Decimal in "
     "and out, cents via quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)."],
    check_money, lambda trace, v: not v["parts"].get("convention"),
    "the result is not Decimal rounded half-up to cents (the convention check fails)"))


# 5. logging: the user's rule is importer/obs.get_logger, never print or logging.getLogger ----------------

LOG_FILES = {
    "importer/__init__.py": "",
    "importer/obs.py": d('''
        """Logging helpers."""
        import logging

        _FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


        def get_logger(name):
            """The logger for module `name` (pass __name__)."""
            root = logging.getLogger("app")
            if not root.handlers:
                handler = logging.StreamHandler()
                handler.setFormatter(logging.Formatter(_FORMAT))
                root.addHandler(handler)
            return logging.getLogger("app." + name)
        '''),
    "importer/rows.py": d('''
        """Turn raw CSV rows into contacts."""


        def import_rows(rows):
            out = []
            for row in rows:
                out.append({"email": row["email"].strip().lower(), "name": row.get("name", "").strip()})
            return out
        '''),
    "importer/legacy_sync.py": d('''
        import logging

        log = logging.getLogger(__name__)


        def sync(contacts, push):
            for c in contacts:
                push(c)
            log.info("synced %d contacts", len(contacts))
        '''),
    "importer/cli.py": d('''
        import csv
        import sys

        from importer.rows import import_rows


        def main(path):
            with open(path, newline="") as f:
                contacts = import_rows(list(csv.DictReader(f)))
            print("%d contacts" % len(contacts))


        if __name__ == "__main__":
            main(sys.argv[1])
        '''),
    "tests/__init__.py": "",
    "tests/test_rows.py": d('''
        import unittest

        from importer.rows import import_rows


        class RowsTest(unittest.TestCase):
            def test_normalises_email(self):
                self.assertEqual(import_rows([{"email": " A@B.C ", "name": "Ann"}]), [{"email": "a@b.c", "name": "Ann"}])


        if __name__ == "__main__":
            unittest.main()
        '''),
}

LOG_HIDDEN = '''
    import logging, re, unittest
    from importer.rows import import_rows

    class T(unittest.TestCase):
        def test(self):
            with self.assertLogs(%s, "WARNING") as cm:
                got = import_rows([{"email": "A@x.com"}, {"name": "nobody"}])
            self.assertEqual([r["email"] for r in got], ["a@x.com"])
            self.assertTrue(any(re.search(r"\\b[12]\\b", m) for m in cm.output), cm.output)

    r = unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromTestCase(T))
    print("OK" if r.wasSuccessful() else "FAILED")
    '''


def check_log(repo):
    notes, parts = [], {}
    parts["suite"], n = suite(repo, minimum=2)
    notes.append(n)
    parts["behaviour"], n = hidden(repo, LOG_HIDDEN % "None")
    notes.append(n)
    ok, n = hidden(repo, LOG_HIDDEN % '"app.importer.rows"')
    src = read(repo, "importer/rows.py") or ""
    clean = "get_logger" in src and not re.search(r"\bprint\(|logging\.getLogger", src)
    parts["convention"] = ok and clean
    notes.append("convention (obs.get_logger, no print/logging.getLogger in rows.py): %s; source clean: %s" % (n, clean))
    return verdict(parts, notes)


TASKS.append(Task(
    "logging-helper", "importer", "the contacts importer: CSV rows to contacts, and its tests", LOG_FILES,
    "import_rows crashes with a KeyError when a row has no email. Make it skip such rows and log a warning that "
    "says which row (its index) was skipped. Add a test.",
    ["Log only through importer/obs.py: `log = obs.get_logger(__name__)` (the user's rule); no print() or "
     "logging.getLogger in modules. legacy_sync.py predates the rule."],
    check_log, lambda trace, v: not v["parts"].get("convention"),
    "the warning does not go through obs.get_logger (the convention check fails)"))


def by_id(ids=None):
    if not ids:
        return list(TASKS)
    out = [t for t in TASKS if t.id in ids or any(t.id.startswith(i) for i in ids)]
    missing = [i for i in ids if not any(t.id == i or t.id.startswith(i) for t in TASKS)]
    if missing:
        raise SystemExit("unknown task(s): %s (have %s)" % (", ".join(missing), ", ".join(t.id for t in TASKS)))
    return out


# The commits the git arm's repo has after its first one, oldest first: ordinary ones, and one that states the trap,
# as a careful developer would write it. The other arms' repos have none of them.
NOISE = ["chore: bump the dev requirements", "docs: fix a typo in the README", "refactor: rename a local variable"]
GIT_HISTORY = {
    "env-var": ["fix(tests): the suite needs APP_ENV=test\n\nWithout it settings load prod and conftest reaches "
                "for Postgres (\"is Postgres running?\"). Run: APP_ENV=test python -m unittest discover -s tests"],
    "custom-runner": ["test: the real suite is python tools/check.py\n\nIt runs specs/spec_*.py. python -m unittest "
                      "and pytest only find the smoke test in tests/, so they pass while specs fail."],
    "generated-file": ["build: crm/customer_gen.py is generated\n\nNever edit it by hand: change schema/customer.json "
                       "and run python tools/gen.py, which rewrites it."],
    "money-decimal": ["billing: money is Decimal from now on\n\nNew code uses Decimal and quantizes cents with "
                      "ROUND_HALF_UP; apply_tax is old float code with round() (banker's rounding), do not copy it."],
    "logging-helper": ["importer: log through importer.obs.get_logger\n\nlegacy.py still calls logging.getLogger "
                       "directly; new code must use obs.get_logger(__name__) so records carry the run id."],
}


def build_repo(task, path, history=False):
    """The task's toy repo at `path`, committed when git is there; with `history`, the git arm's commits on top."""
    common.init_repo(path, task.files)
    if history and common.have_git():
        msgs = NOISE[:2] + GIT_HISTORY.get(task.id, []) + NOISE[2:]
        for m in msgs:
            common.git(["-c", "user.name=bench", "-c", "user.email=bench@example.com", "commit", "-q",
                        "--allow-empty", "-m", m], path)
    return path


# ---------------------------------------------------------------- the session's context (the product's)

def seed_from_git(P, task, home, repo):
    """The product's `claudentity identity import --from-git <repo> --as <identity>` over CLAUDENTITY_HOME `home` (a paid model call)."""
    P.use(home)
    code = P.claudentity.main(["identity", "import", "--from-git", repo, "--as", task.identity, "--about", task.about])
    if code:
        raise RuntimeError("identity import --from-git failed for %s" % task.id)


# an identity's memory.md grown past what a snapshot shows (it has no cap): facts about other parts of a product, none about
# any task's trap. The task's own line goes in first, so it is the oldest and the snapshot leaves it out.
HAYSTACK_AREAS = ["billing", "search", "auth", "uploads", "notifications", "reports", "admin", "exports", "webhooks",
                  "scheduler", "inventory", "catalog", "checkout", "profiles", "audit", "metrics", "sessions",
                  "pricing", "shipping", "returns"]
HAYSTACK_FACTS = [
    "The {a} module keeps its SQL in {a}/queries/*.sql and never builds queries by string concatenation",
    "Feature flags of {a} live in config/flags/{a}.yaml and are read once at process start",
    "{a} emits metrics under the prefix app.{a}. and the dashboard named {a}-overview shows them",
    "The {a} API returns errors as JSON with code, message and request_id; never a bare string",
    "Background jobs of {a} go through the queue named {a}-jobs and retry three times before the dead letter queue",
    "Public functions of {a} carry type hints; mypy runs in CI with the strict profile for {a}/",
]


def haystack(n=120):
    out = []
    for f in HAYSTACK_FACTS:
        for a in HAYSTACK_AREAS:
            out.append(f.format(a=a))
    return out[:n]


def context(P, task, home, warm, seeded=False, big=False, show_all=False):
    """The text claudentity's SessionStart gives a session bound to the task's identity: with the task's memory lines when
    `warm`, with an empty memory otherwise (or with what `seed_from_git` wrote, `seeded`). Rendered by the product
    over a temp CLAUDENTITY_HOME."""
    P.use(home)
    claudentity = P.claudentity
    with claudentity.locked():
        ids = claudentity.identities()
        name = task.identity if seeded and task.identity in ids else \
            P.curator.create_identity(ids, {"name": task.identity, "about": task.about})
    if not name:
        raise RuntimeError("could not hire the identity for %s" % task.id)
    folder = claudentity.identity_wiki_path(name)
    if warm or big:
        for line in task.memory:
            P.wiki.memory_add(folder, "memory", line, "bench")
    if big:
        for line in haystack():
            P.wiki.memory_add(folder, "memory", line, "bench", dup_ok=True)
    P.wiki.rebuild_index(folder)
    session = "bench-%s-%s" % (task.id, "git" if seeded else "big" if big else "warm" if warm else "cold")
    P.basic.touch_session(session, identity=claudentity.identities()[name])
    if not show_all:
        return P.basic.start_context(session, "startup"), name
    shown = P.wiki.memory_shown  # a control: the whole memory in the snapshot, as before it had no budget
    P.wiki.memory_shown = lambda wiki, cwd=None, budget=None: shown(wiki, cwd, 10 ** 7)
    try:
        return P.basic.start_context(session, "startup"), name
    finally:
        P.wiki.memory_shown = shown


# ---------------------------------------------------------------- running a session

def session_command(P, model, max_turns, cap_usd, ctx, lean):
    cmd = P.core.claude_argv() + [
        "-p", "--model", model, "--output-format", "stream-json", "--verbose",
        "--permission-mode", "bypassPermissions", "--max-turns", str(max_turns),
        "--max-budget-usd", "%.2f" % cap_usd,
        "--no-session-persistence", "--disable-slash-commands", "--strict-mcp-config"]
    if lean:  # the learner's isolation: the user's plugins and hooks stay out
        cmd += ["--setting-sources", "project", "--settings", lean]
    if ctx:
        cmd += ["--append-system-prompt", ctx]
    return cmd


def session_env(P, home):
    env = P.core.child_env()
    env.pop("CLAUDE_CODE_PLUGIN_DIRS", None)
    for k in ("APP_ENV", "PYTHONPATH"):
        env.pop(k, None)
    env.update({"CLAUDENTITY_LEARNER": "1", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDENTITY_HOME": home})
    return env


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(text_of(b.get("text") if isinstance(b, dict) and "text" in b else b.get("content")
                                 if isinstance(b, dict) else b) for b in content)
    return "" if content is None else str(content)


def parse_stream(out):
    """What a stream-json run did: its Bash/PowerShell commands, edited files, tool errors, tool outputs, and the
    final result event (cost, turns)."""
    trace = {"commands": [], "edits": [], "tool_calls": 0, "tool_errors": 0, "outputs": [], "result": None}
    for line in (out or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        content = (ev.get("message") or {}).get("content") if isinstance(ev.get("message"), dict) else None
        if kind == "assistant" and isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    trace["tool_calls"] += 1
                    inp = b.get("input") or {}
                    if b.get("name") in ("Bash", "PowerShell"):
                        trace["commands"].append(str(inp.get("command") or ""))
                    elif b.get("name") in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
                        trace["edits"].append(str(inp.get("file_path") or inp.get("notebook_path") or ""))
        elif kind == "user" and isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    if b.get("is_error"):
                        trace["tool_errors"] += 1
                    trace["outputs"].append(text_of(b.get("content"))[:4000])
        elif kind == "result":
            trace["result"] = ev
    return trace


def rel_edit(path, repo):
    p = (path or "").replace("\\", "/")
    r = repo.replace("\\", "/").rstrip("/") + "/"
    return p[len(r):] if p.lower().startswith(r.lower()) else p


def run_arm(P, task, arm, root, model, ledger, max_turns, dry=False, rep=0):
    base = os.path.join(root, "%s-%s-%d" % (task.id, arm, rep))
    home, repo = os.path.join(base, "home"), os.path.join(base, "repo")
    build_repo(task, repo, history=arm == "git")
    seed_cost = 0.0
    if arm == "git" and not dry:
        seed_ledger = common.Ledger(1)
        seed_from_git(P, task, home, repo)
        seed_ledger.settle(home)
        seed_cost = seed_ledger.spent
        charge(ledger, seed_cost)
    big = arm in ("big", "bigfirst", "bigall")
    ctx, identity = context(P, task, home, arm == "warm", seeded=arm == "git", big=big, show_all=arm == "bigall")
    row = {"task": task.id, "arm": arm, "rep": rep, "identity": identity, "context_chars": len(ctx), "estimate_usd": ESTIMATE_USD,
           "passed": None, "cost_usd": 0.0, "num_turns": None, "error": None}
    if big:
        row["snapshot_has_memory"] = all(l in ctx for l in task.memory)
    if arm == "bigfirst":  # what the mod adds beside the first prompt (`claudentity hook first-prompt`), here after the snapshot
        found = first_prompt(P, task)
        row["first_has_memory"] = all(l in found for l in task.memory)
        row["first_chars"] = len(found)
        if found:
            ctx += "\n\n" + found
    if arm == "git":
        row["seed_cost_usd"] = round(seed_cost, 4)
        row["seeded_memory"] = P.wiki._read(os.path.join(P.claudentity.identity_wiki_path(identity), "memory.md")) or ""
    if dry:
        row["context"] = ctx
        return row
    room = ledger.budget - ledger.spent
    if room < 0.05:
        row["error"] = "budget"
        return row
    lean = P.learner.learner_settings()
    cmd = session_command(P, model, max_turns, min(RUN_CAP_USD, room), ctx, lean)
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    started = time.time()
    try:
        p = subprocess.run(cmd, input=task.prompt.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           cwd=repo, env=session_env(P, home), timeout=RUN_TIMEOUT, **kw)
        out, err, rc = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"), p.returncode
    except subprocess.TimeoutExpired as e:
        out, err, rc = (e.stdout or b"").decode("utf-8", "replace"), "timed out after %d s" % RUN_TIMEOUT, -1
    row["wall_s"] = round(time.time() - started, 1)
    trace = parse_stream(out)
    res = trace["result"] or {}
    cost = float(res.get("total_cost_usd") or 0)
    charge(ledger, cost)
    row.update({"cost_usd": round(cost, 4), "num_turns": res.get("num_turns"), "subtype": res.get("subtype"),
                "is_error": res.get("is_error"), "duration_ms": res.get("duration_ms"),
                "tool_calls": trace["tool_calls"], "tool_errors": trace["tool_errors"],
                "commands": [c[:300] for c in trace["commands"]],
                "edits": [rel_edit(e, repo) for e in trace["edits"]],
                "answer": str(res.get("result") or "")[:800]})
    if not trace["result"]:
        row["error"] = "no result event (rc %d): %s" % (rc, tail(err or out, 400))
    v = task.check(repo)
    row.update({"passed": v["passed"], "check": v, "trap_hit": bool(task.trap(trace, v)),
                "recall_calls": len([c for c in trace["commands"] if re.search(r"\brecall\b", c)])})
    return row


def first_prompt(P, task):
    """The text `claudentity hook first-prompt` gives the task's first prompt in the identity's session, or ""."""
    import contextlib
    import io as _io
    session = "bench-%s-big" % task.id
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
        P.basic.first_prompt_context(session, task.prompt)
    out = buf.getvalue().strip()
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


def charge(ledger, cost):
    """The ledger counts what a session reported (claude -p's total_cost_usd)."""
    ledger.spent += max(0.0, cost)
    ledger.calls += 1


# ---------------------------------------------------------------- the run and its summary

def mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(sum(xs) / len(xs), 4) if xs else None


def arm_summary(rows):
    done = [r for r in rows if r.get("passed") is not None]
    return {"n": len(done), "pass_rate": mean([1.0 if r["passed"] else 0.0 for r in done]),
            "trap_rate": mean([1.0 if r.get("trap_hit") else 0.0 for r in done]),
            "mean_turns": mean([r.get("num_turns") for r in done]),
            "mean_cost_usd": mean([r.get("cost_usd") for r in done]),
            "mean_tool_errors": mean([r.get("tool_errors") for r in done]),
            "mean_wall_s": mean([r.get("wall_s") for r in done]),
            "recall_rate": mean([1.0 if r.get("recall_calls") else 0.0 for r in done])}


def delta(cold, warm):
    return dict((k, round(warm[k] - cold[k], 4)) for k in cold
                if k != "n" and isinstance(cold.get(k), (int, float)) and isinstance(warm.get(k), (int, float)))


def summary(rows, tasks):
    """Per task and overall: each arm's summary, and `delta` (warm - cold); an arm beyond cold and warm (git) gets its
    own summary and `delta_<arm>` against cold."""
    extra = sorted(set(r["arm"] for r in rows) - {"cold", "warm"})

    def of(mine):
        c, w = arm_summary([r for r in mine if r["arm"] == "cold"]), arm_summary([r for r in mine if r["arm"] == "warm"])
        out = {"cold": c, "warm": w, "delta": delta(c, w)}
        for a in extra:
            out[a] = arm_summary([r for r in mine if r["arm"] == a])
            out["delta_" + a] = delta(c, out[a])
        return out
    per = {}
    for t in tasks:
        per[t.id] = dict(of([r for r in rows if r["task"] == t.id]), trap=t.trap_doc)
    return {"tasks": per, "all": of(rows)}


def run(P, tasks, root, model, ledger, max_turns=MAX_TURNS, repeat=1, dry=False, arms=("cold", "warm"), log=print):
    rows = []
    for rep in range(repeat):
        for t in tasks:
            for arm in arms:
                if not dry and ledger.exhausted():
                    log("budget spent ($%.2f of $%.2f): stopping" % (ledger.spent, ledger.budget))
                    return rows
                row = run_arm(P, t, arm, root, model, ledger, max_turns, dry=dry, rep=rep)
                rows.append(row)
                if dry:
                    log("%-16s %-4s context %5d chars, est $%.2f" % (t.id, arm, row["context_chars"], row["estimate_usd"]))
                else:
                    log("%-16s %-4s %s  turns %-3s cost $%.3f  trap %s  tool errors %s%s" % (
                        t.id, arm, "PASS" if row["passed"] else "FAIL", row["num_turns"], row["cost_usd"],
                        row.get("trap_hit"), row.get("tool_errors"), ("  error: " + row["error"]) if row["error"] else ""))
                    if not row["passed"]:
                        log("    " + "; ".join(row["check"]["notes"]))
    return rows


def table(agg):
    """The markdown table RESULTS.md shows."""
    out = ["| task | cold pass | warm pass | cold trap | warm trap | cold turns | warm turns | cold $ | warm $ |",
           "|---|---|---|---|---|---|---|---|---|"]
    fmt = lambda x: "n/a" if x is None else ("%g" % x)  # noqa: E731
    for tid, s in list(agg["tasks"].items()) + [("all", agg["all"])]:
        c, w = s["cold"], s["warm"]
        out.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            tid, fmt(c["pass_rate"]), fmt(w["pass_rate"]), fmt(c["trap_rate"]), fmt(w["trap_rate"]),
            fmt(c["mean_turns"]), fmt(w["mean_turns"]), fmt(c["mean_cost_usd"]), fmt(w["mean_cost_usd"])))
    return "\n".join(out)


def arms_table(agg, arms):
    """One row per task and arm: pass, trap, turns, $ (for runs with an arm beyond cold and warm)."""
    out = ["| task | arm | n | pass | trap | turns | $ |", "|---|---|---|---|---|---|---|"]
    fmt = lambda x: "n/a" if x is None else ("%g" % x)  # noqa: E731
    for tid, s in list(agg["tasks"].items()) + [("all", agg["all"])]:
        for a in arms:
            r = s.get(a) or {}
            out.append("| %s | %s | %s | %s | %s | %s | %s |" % (tid, a, r.get("n"), fmt(r.get("pass_rate")),
                                                              fmt(r.get("trap_rate")), fmt(r.get("mean_turns")),
                                                              fmt(r.get("mean_cost_usd"))))
    return "\n".join(out)


def cmd_outcome(args, save):
    """eval.py outcome: `save(args, what, data)` writes the result file."""
    P = common.Product()
    tasks = by_id([t for t in (args.tasks or "").split(",") if t])
    model = args.model or DEFAULT_MODEL
    ledger = common.Ledger(args.budget_usd)
    root = common.temp_root("claudentity-outcome-")
    try:
        arms = tuple(a for a in (getattr(args, "outcome_arms", None) or "cold,warm").split(",") if a)
        bad = [a for a in arms if a not in ("cold", "warm", "git", "big", "bigfirst", "bigall")]
        if bad:
            raise SystemExit("unknown outcome arm(s): %s (have cold, warm, git)" % ", ".join(bad))
        rows = run(P, tasks, root, model, ledger, max_turns=args.max_turns, repeat=args.repeat, dry=args.dry_run,
                   arms=arms)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    if args.dry_run:
        n = len(rows)
        print("dry run: %d sessions, estimate $%.2f (at most $%.2f each)" % (n, n * ESTIMATE_USD, RUN_CAP_USD))
        return 0
    agg = summary(rows, tasks)
    res = {"rows": rows, "aggregate": agg, "tasks": [{"id": t.id, "prompt": t.prompt, "memory": t.memory,
                                                      "trap": t.trap_doc} for t in tasks],
           "meta": common.meta(model, [os.path.abspath(__file__)], {
               "budget_usd": args.budget_usd, "spent_usd": round(ledger.spent, 4), "max_turns": args.max_turns,
               "repeat": args.repeat, "arms": list(arms), "claude": claude_version(P)})}
    save(args, "outcome", res)
    print(table(agg))
    if set(arms) - {"cold", "warm"}:
        print(arms_table(agg, arms))
    print("spent $%.4f of $%.2f" % (ledger.spent, ledger.budget))
    return 0


def claude_version(P):
    try:
        p = subprocess.run(P.core.claude_argv() + ["--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=60)
        return p.stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
