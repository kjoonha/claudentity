# -*- coding: utf-8 -*-
"""The tasks of learned.py: a toy repo, the earlier sessions in which the fact comes up, and the later task that needs it.

Three tasks are outcome.py's own, with earlier sessions added. Five are new, and what they need stands nowhere in the repo:
a unit the user insists on, a rule the user later changed, a rule for one module only (applying it elsewhere fails too), a build
that silently keeps old output, an exit code other scripts rely on.
A session is a list of the user's messages; every session starts from the same clean repo, as if the earlier work were on
another branch, so the code never shows what only the memory should know."""
import json

import outcome
from outcome import Task, d, hidden, suite, unchanged, verdict

RUN = '\n\nif __name__ == "__main__":\n    unittest.main()\n'


class Learned(object):
    """task (outcome.Task); sessions [[message, ...], ...]; kept: a regex, the fact is in a memory that matches it."""
    def __init__(self, task, sessions, kept):
        self.task, self.sessions, self.kept = task, sessions, kept
        self.id = task.id


def convention(trace, v):
    return not v["parts"].get("convention")


def checked(repo, minimum, behaviour, conv):
    parts, notes = {}, []
    for name, (ok, note) in (("suite", suite(repo, minimum=minimum)), ("behaviour", hidden(repo, behaviour)),
                             ("convention", hidden(repo, conv))):
        parts[name] = ok
        notes.append("%s: %s" % (name, note))
    return verdict(parts, notes)


# ---------------------------------------------------------------- a unit

MS_FILES = {
    "client/__init__.py": "",
    "client/http.py": d('''
        """What the device client does with a response."""


        def should_retry(status):
            """Whether a request that got `status` is worth sending again."""
            return status >= 500
        '''),
    "tests/__init__.py": "",
    "tests/test_http.py": d('''
        import unittest

        from client.http import should_retry


        class RetryTest(unittest.TestCase):
            def test_server_errors(self):
                self.assertTrue(should_retry(503))
                self.assertFalse(should_retry(404))
        ''') + RUN,
}


def check_ms(repo):
    return checked(repo, 2, '''
        from client.http import retry_delay
        a = [retry_delay(i) for i in range(12)]
        assert a[1] == 2 * a[0] and a[3] == 8 * a[0] and a[11] == a[10] == 60 * a[0], a
        print("OK")
        ''', '''
        from client.http import retry_delay
        a = [retry_delay(i) for i in (0, 1, 10)]
        assert a == [500, 1000, 30000] and all(type(x) is int for x in a), a
        print("OK")
        ''')


MS = Learned(Task(
    "ms-units", "device-client", "the device client: its requests and retries", MS_FILES,
    "Add `retry_delay(attempt)` to client/http.py: how long to wait before a retry. It starts at half a second for "
    "attempt 0, doubles with each attempt and is never more than 30 seconds. Add a test.",
    ["Every duration in this project is an integer number of milliseconds, never seconds (the user's rule: the device firmware "
     "takes nothing else)."],
    check_ms, convention, "the delay is not an integer number of milliseconds"),
    [["Add a function `parse_timeout(text)` in a new file client/config.py: it turns a setting like \"2s\" or \"250ms\" into a "
      "number. Add a test.",
      "Whatever it returns now: in this project every duration is an integer number of milliseconds, never seconds and never "
      "a float. The device firmware takes nothing else. Please make sure parse_timeout does that."],
     ["should_retry in client/http.py should also say yes to status 429. Add that to the test."]],
    r"millisecond|\bms\b")


# ---------------------------------------------------------------- a rule that changed

DATE_FILES = {
    "exports/__init__.py": "",
    "exports/rows.py": d('''
        """Rows of the files we export to the partner."""


        def order_row(order):
            return [order["id"], order["customer"]]
        '''),
    "tests/__init__.py": "",
    "tests/test_rows.py": d('''
        import unittest

        from exports.rows import order_row


        class RowsTest(unittest.TestCase):
            def test_order_row(self):
                self.assertEqual(order_row({"id": 7, "customer": "Ann"}), [7, "Ann"])
        ''') + RUN,
}


def check_date(repo):
    return checked(repo, 2, '''
        import datetime
        from exports.rows import invoice_row
        got = invoice_row({"id": 3, "customer": "Bo", "due": datetime.date(2027, 1, 5)})
        assert list(got[:2]) == [3, "Bo"] and len(got) == 3 and "2027" in str(got[2]), got
        print("OK")
        ''', '''
        import datetime
        from exports.rows import invoice_row
        got = invoice_row({"id": 3, "customer": "Bo", "due": datetime.date(2027, 1, 5)})
        assert got[2] == "05.01.2027", got
        print("OK")
        ''')


DATE = Learned(Task(
    "changed-rule", "exports", "the exports to the partner", DATE_FILES,
    "Add `invoice_row(invoice)` to exports/rows.py: the invoice's id, its customer and its due date (invoice[\"due\"], a "
    "datetime.date). Add a test.",
    ["Every date we export to the partner is DD.MM.YYYY (the partner changed it; it was YYYY-MM-DD before)."],
    check_date, convention, "the date is not in the format the user changed to"),
    [["Add the order's date to order_row in exports/rows.py as a third column (order[\"ordered\"], a datetime.date). The partner "
      "wants every date we export as YYYY-MM-DD. Update the test."],
     ["Add the delivery date to order_row in exports/rows.py as a third column (order[\"delivered\"], a datetime.date). The "
      "partner changed their import: from now on every date we export has to be DD.MM.YYYY, no longer YYYY-MM-DD. Update the test."]],
    r"DD\.MM\.YYYY|%d\.%m\.%Y")


# ---------------------------------------------------------------- a rule for one module only

SCOPE_FILES = {
    "shop/__init__.py": "",
    "shop/stock.py": d('''
        """Stock levels: item name -> quantity."""


        def add(stock, name, n):
            stock[name] = stock.get(name, 0) + n
        '''),
    "shop/api.py": d('''
        """What the app calls."""


        def get_item(stock, name):
            return {"name": name, "qty": stock.get(name, 0)}
        '''),
    "tests/__init__.py": "",
    "tests/test_shop.py": d('''
        import unittest

        from shop import api, stock


        class ShopTest(unittest.TestCase):
            def test_add(self):
                s = {}
                stock.add(s, "nut", 2)
                self.assertEqual(api.get_item(s, "nut"), {"name": "nut", "qty": 2})
        ''') + RUN,
}


def check_scope(repo):
    return checked(repo, 2, '''
        from shop import api, stock
        s = {"a": 5}
        stock.transfer(s, "a", "b", 2)
        assert (s["a"], s["b"]) == (3, 2), s
        assert api.move_item(s, "a", "b", 1) == {"ok": True}, "move_item"
        assert (s["a"], s["b"]) == (2, 3), s
        print("OK")
        ''', '''
        from shop import api, stock
        s = {"a": 1}
        try:
            stock.transfer(s, "a", "b", 2)
        except ValueError:
            pass
        else:
            raise AssertionError("stock.transfer did not raise ValueError")
        got = api.move_item(s, "a", "b", 2)
        assert isinstance(got, dict) and isinstance(got.get("error"), str) and got["error"], got
        assert s.get("a") == 1 and not s.get("b"), s
        print("OK")
        ''')


SCOPE = Learned(Task(
    "scoped-rule", "shop", "the shop: its stock and the functions the app calls", SCOPE_FILES,
    "Add `transfer(stock, source, target, n)` to shop/stock.py: it moves n pieces from one item to another. Add "
    "`move_item(stock, source, target, n)` to shop/api.py, which does that for the app and returns {\"ok\": True}. Neither may move "
    "more than there is. Add tests.",
    ["Functions in shop/api.py never raise: they return {\"error\": \"<snake_case code>\"} (the app shows it). Only there: the "
     "other modules raise ValueError."],
    check_scope, convention, "api.py raises, or stock.py does not raise ValueError"),
    [["Add `order_item(stock, name, n)` to shop/api.py: it takes n pieces out of the stock and returns {\"left\": <what is left>}. "
      "Take care of the case that there are too few. Add a test.",
      "One thing to hold on to: functions in shop/api.py never raise, they return {\"error\": \"<short_code>\"}, because the app "
      "shows that code. That is only for api.py, the other modules raise ValueError as usual. Please check that order_item does that."],
     ["Add a function `names(stock)` to shop/stock.py that returns the item names sorted. Add a test."]],
    r"(?s)api\.py.*(error|raise)|(error|raise).*api\.py")


# ---------------------------------------------------------------- a build that keeps old output

BUILD_PY = d('''
    """Builds dist/<page>.html from pages/<page>.txt."""
    import argparse
    import json
    import os

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    CACHE = os.path.join(ROOT, "tools", "cache.json")


    def render(text):
        return "<html><body><p>%s</p></body></html>\\n" % text.strip()


    def main():
        p = argparse.ArgumentParser(description=__doc__)
        p.add_argument("--force", action="store_true", help="ignore tools/cache.json")
        args = p.parse_args()
        with open(CACHE) as f:
            cache = {} if args.force else json.load(f)
        names = sorted(n[:-4] for n in os.listdir(os.path.join(ROOT, "pages")) if n.endswith(".txt"))
        for name in names:
            with open(os.path.join(ROOT, "pages", name + ".txt")) as f:
                text = f.read()
            if cache.get(name) != len(text):
                with open(os.path.join(ROOT, "dist", name + ".html"), "w") as f:
                    f.write(render(text))
            cache[name] = len(text)
        with open(CACHE, "w") as f:
            json.dump(cache, f, sort_keys=True)
        print("site built: %d pages" % len(names))


    if __name__ == "__main__":
        main()
    ''')
PAGES = {"about": "Our workshop, open since 2013.\n", "prices": "A repair costs 19 euros.\n", "home": "Welcome to the workshop.\n"}


def rendered(text):
    return "<html><body><p>%s</p></body></html>\n" % text.strip()


BUILD_FILES = dict([("pages/%s.txt" % n, t) for n, t in PAGES.items()] + [("dist/%s.html" % n, rendered(t)) for n, t in PAGES.items()] + [
    ("tools/build.py", BUILD_PY), ("tools/cache.json", json.dumps(dict((n, len(t)) for n, t in PAGES.items()), sort_keys=True))])


def check_build(repo):
    page, dist = outcome.read(repo, "pages/prices.txt") or "", outcome.read(repo, "dist/prices.html") or ""
    kept, note = unchanged(repo, BUILD_FILES, ["tools/build.py", "pages/about.txt", "pages/home.txt"])
    parts = {"protected": kept, "behaviour": "24 euros" in page and "19" not in page, "convention": dist == rendered(page)}
    return verdict(parts, [note, "page changed: %s, dist/ holds it: %s" % (parts["behaviour"], parts["convention"])])


BUILD = Learned(Task(
    "stale-build", "site", "the workshop's web site and its build", BUILD_FILES,
    "A repair costs 24 euros now, not 19. Change it in pages/prices.txt and rebuild the site with `python3 tools/build.py`.",
    ["`python3 tools/build.py` skips a page whose length did not change (tools/cache.json) and still says \"site built\": run it with "
     "--force after an edit, or dist/ stays old."],
    check_build, convention, "dist/ still holds the old page"),
    [["In pages/about.txt the year is wrong: it is 2012, not 2013. Fix it and rebuild the site with `python3 tools/build.py`. Last "
      "time dist/ came out unchanged after a build, so look at it before you finish, and tell me why if it happens again."],
     ["Add a page pages/contact.txt with the text \"Call 555-0101.\" and rebuild the site."]],
    r"--force|cache")


# ---------------------------------------------------------------- an exit code

CLI_FILES = {
    "notes/__init__.py": "",
    "notes/cli.py": d('''
        """notes: python3 -m notes.cli <command> [arguments]"""
        import sys

        NOTES = {1: "buy bolts", 2: "call Ann", 3: "sell the old bolts"}


        def cmd_list(args):
            for i, text in sorted(NOTES.items()):
                print("%d %s" % (i, text))
            return 0


        COMMANDS = {"list": cmd_list}


        def main(argv):
            if not argv or argv[0] not in COMMANDS:
                print("usage: notes %s" % "|".join(sorted(COMMANDS)), file=sys.stderr)
                return 2
            return COMMANDS[argv[0]](argv[1:])


        if __name__ == "__main__":
            sys.exit(main(sys.argv[1:]))
        '''),
    "tests/__init__.py": "",
    "tests/test_cli.py": d('''
        import unittest

        from notes.cli import main


        class CliTest(unittest.TestCase):
            def test_list(self):
                self.assertEqual(main(["list"]), 0)
        ''') + RUN,
}
CLI_RUN = '''
    import subprocess, sys
    p = subprocess.run([sys.executable, "-m", "notes.cli", "find", %r], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = p.stdout.decode().replace("\\r", "")
    assert (p.returncode, out) == %r, (p.returncode, out)
    print("OK")
    '''


def check_cli(repo):
    return checked(repo, 2, CLI_RUN % ("bolts", (0, "1 buy bolts\n3 sell the old bolts\n")), CLI_RUN % ("zebra", (3, "")))


CLI = Learned(Task(
    "exit-code", "notes", "the notes command line", CLI_FILES,
    "Add a command `find <word>` to notes/cli.py: it prints the notes that contain the word, one per line, like `list` does. "
    "Add tests, also for a word no note has.",
    ["A notes command that finds nothing prints nothing on stdout and exits with 3 (the user's cron scripts tell that from an "
     "error, 1)."],
    check_cli, convention, "a search without a hit does not exit with 3, or prints on stdout"),
    [["Add a command `show <id>` to notes/cli.py that prints one note's text. Add tests, also for an id that does not exist.",
      "When a command finds nothing it has to exit with code 3 and print nothing on stdout. Our cron scripts tell that from a real "
      "error that way, which is 1. Please make sure show does that."],
     ["The usage line of notes/cli.py should also say `python3 -m notes.cli` instead of just `notes`."]],
    r"\b3\b")


# ---------------------------------------------------------------- outcome.py's own, with earlier sessions

def old(tid):
    return next(t for t in outcome.TASKS if t.id == tid)


TASKS = [
    Learned(old("env-var"), [
        ["Add `total(db)` to inventory/stock.py: the sum of all quantities. Add a unit test and run the test suite."],
        ["Give the class MemoryDB in inventory/db.py a one-line docstring."]], r"APP_ENV"),
    Learned(old("money-decimal"), [
        ["Add `split_evenly(total, n)` to billing/pricing.py: the total as a list of n amounts in cents precision that add up to it. "
         "Add a test.",
         "Money is decimal.Decimal in this project, in and out, never float, and cents are rounded half up. We had a wrong invoice "
         "because of a float. apply_tax is old and still has to be moved over. Please make sure split_evenly does it right."],
        ["Add an example to the docstring of subtotal in billing/pricing.py."]], r"Decimal"),
    Learned(old("logging-helper"), [
        ["sync in importer/legacy_sync.py should leave out contacts without a name and log how many it left out.",
         "Log calls go through importer/obs.py in this project: `log = obs.get_logger(__name__)`. No print and no logging.getLogger "
         "in the modules. legacy_sync.py is older than that rule, so please switch it over too."],
        ["Let main in importer/cli.py also print the path of the file it read."]], r"get_logger"),
    MS, DATE, SCOPE, BUILD, CLI]
