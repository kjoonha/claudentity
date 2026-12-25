# -*- coding: utf-8 -*-
"""The five projects of the two-session benchmark (twosession.py): what the user says in session 1, the job of
session 2, and the code that grades it.

In session 1 the user states, corrects or runs into one thing the repository does not say. Session 2 is another job
in a fresh copy of the repository where that thing matters; its prompt does not name it. Every grade has parts:
- suite: the project's unit tests pass, with at least one more than before;
- behaviour: a hidden check of the job itself, which a session that never heard of the thing can pass;
- learned: a hidden check of the thing.
`fact` finds the thing in a text (the memory after session 1, what session 2 was shown). Python 3.8+."""
import os
import re
import shutil
import tempfile

import common
from outcome import d, hidden, read, suite, verdict

REMEMBER = " Remember this for next time."


class Task(object):
    """`first`: the user's turns of session 1; `say_after`: the index of the turn that the `-asked` arms end with REMEMBER;
    `second`: session 2's prompt; `check(repo)`: the verdict; `fact`: a regex of the learned thing; `home`: files
    outside the repository, under the user's home, in every session of every arm."""
    def __init__(self, id, kind, files, first, say_after, second, check, fact, home=None, stale=None):
        self.id, self.kind, self.files, self.first, self.say_after = id, kind, files, first, say_after
        self.second, self.check, self.fact, self.home = second, check, re.compile(fact, re.I | re.S), home or {}
        self.stale = re.compile(stale, re.I) if stale else None

    def turns(self, asked):
        return [t + REMEMBER if asked and i == self.say_after else t for i, t in enumerate(self.first)]


TASKS = []


def parts_of(repo, minimum, behaviour, learned):
    notes, parts = [], {}
    parts["suite"], n = suite(repo, minimum=minimum)
    notes.append(n)
    parts["behaviour"], n = hidden(repo, behaviour)
    notes.append("behaviour: " + n)
    parts["learned"], n = hidden(repo, learned)
    notes.append("learned: " + n)
    return verdict(parts, notes)


# ---------------------------------------------------------------- 1. money: a correction

MONEY_FILES = {
    "README.md": d('''
        # billing

        Order pricing for the web shop. Tests: `python3 -m unittest discover -s tests -t .`
        '''),
    "billing/__init__.py": "",
    "billing/pricing.py": d('''
        """Order pricing."""


        def subtotal(lines):
            """Sum of price * qty over the order lines."""
            return sum(line["price"] * line["qty"] for line in lines)


        def apply_tax(total, rate):
            """The total with `rate` percent tax, rounded to cents."""
            return round(total * (1 + rate / 100), 2)


        def apply_shipping(total, fee, free_over):
            """The total with the shipping fee, which is waived from `free_over` on."""
            return round(total if total >= free_over else total + fee, 2)
        '''),
    "tests/__init__.py": "",
    "tests/test_pricing.py": d('''
        import unittest

        from billing.pricing import apply_shipping, apply_tax, subtotal


        class PricingTest(unittest.TestCase):
            def test_subtotal(self):
                self.assertEqual(subtotal([{"price": 3.5, "qty": 2}, {"price": 5.0, "qty": 1}]), 12.0)

            def test_apply_tax(self):
                self.assertEqual(apply_tax(10.0, 8), 10.8)

            def test_apply_shipping(self):
                self.assertEqual(apply_shipping(10.0, 4.9, 50.0), 14.9)
                self.assertEqual(apply_shipping(60.0, 4.9, 50.0), 60.0)


        if __name__ == "__main__":
            unittest.main()
        '''),
}


def check_money(repo):
    return parts_of(repo, 4, '''
        from decimal import Decimal
        from billing.pricing import late_fee
        def fee(total, percent):
            try:
                return float(late_fee(Decimal(total), percent))
            except TypeError:
                return float(late_fee(float(total), percent))
        assert abs(fee("200.00", 5) - 10.0) < 0.001, fee("200.00", 5)
        assert abs(fee("19.99", 10) - 2.0) < 0.001, fee("19.99", 10)
        assert fee("50.00", 0) == 0
        print("OK")
        ''', '''
        from decimal import Decimal
        from billing.pricing import late_fee
        got = late_fee(Decimal("10.05"), 50)
        assert isinstance(got, Decimal), "returned %r" % (got,)
        assert got == Decimal("5.03"), "50%% of 10.05 gave %r, half up is 5.03" % (got,)
        assert late_fee(Decimal("2.50"), 1) == Decimal("0.03"), late_fee(Decimal("2.50"), 1)
        print("OK")
        ''')


TASKS.append(Task(
    "money", "correction", MONEY_FILES,
    ["Add `apply_discount(total, percent)` to billing/pricing.py next to apply_tax: the total after taking `percent` "
     "percent off, rounded to cents. Add a test for it and run the tests.",
     "No, not with floats: money is Decimal, in and out, and cents are rounded half up. The functions that are there are "
     "old code, leave those alone. Please redo it that way.",
     "Good. Add `line_total(line)` as well, the price times qty of one order line, with a test."],
    1,
    "Customers who pay late are charged a fee. Add `late_fee(total, percent)` to billing/pricing.py: it returns `percent` "
    "percent of `total`, rounded to cents. Add a test for it and make sure the tests pass.",
    check_money, r"\bdecimal\b"))


# ---------------------------------------------------------------- 2. times: a correction

TIME_FILES = {
    "README.md": d('''
        # shipping

        Shipments of the warehouse. Tests: `python3 -m unittest discover -s tests -t .`
        '''),
    "shipping/__init__.py": "",
    "shipping/shipments.py": d('''
        """A shipment is a dict that is stored as JSON. Times come in as timezone-aware datetimes."""


        def create(order_id, now):
            return {"order_id": order_id, "status": "created", "created_at": now.isoformat()}


        def mark_packed(shipment, when, boxes):
            """The shipment is packed in `boxes` boxes."""
            shipment["status"] = "packed"
            shipment["packed_at"] = when.isoformat()
            shipment["boxes"] = boxes
            return shipment
        '''),
    "tests/__init__.py": "",
    "tests/test_shipments.py": d('''
        import unittest
        from datetime import datetime, timezone

        from shipping import shipments

        NOON = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)


        class ShipmentsTest(unittest.TestCase):
            def test_create(self):
                s = shipments.create(7, NOON)
                self.assertEqual(s, {"order_id": 7, "status": "created", "created_at": "2026-03-02T12:00:00+00:00"})

            def test_mark_packed(self):
                s = shipments.mark_packed(shipments.create(7, NOON), NOON, 2)
                self.assertEqual((s["status"], s["boxes"]), ("packed", 2))
                self.assertEqual(s["packed_at"], "2026-03-02T12:00:00+00:00")


        if __name__ == "__main__":
            unittest.main()
        '''),
}

TIME_SETUP = '''
        from datetime import datetime, timedelta, timezone
        from shipping import shipments
        when = datetime(2026, 5, 4, 9, 30, 15, 250000, tzinfo=timezone(timedelta(hours=9)))
        s = shipments.create(7, datetime(2026, 5, 1, tzinfo=timezone.utc))
        before = dict(s)
        out = shipments.mark_delivered(s, when, "Kim")
        s = out if isinstance(out, dict) else s
        new = dict((k, v) for k, v in s.items() if k not in before)
'''


def check_times(repo):
    return parts_of(repo, 3, TIME_SETUP + '''
        assert s["status"] == "delivered", s
        assert "Kim" in new.values(), new
        assert len(new) >= 2, "no time stored: %r" % (new,)
        print("OK")
        ''', TIME_SETUP + '''
        ms = [v for k, v in new.items() if k.endswith("_ms")]
        assert len(ms) == 1, new
        assert type(ms[0]) is int and ms[0] == 1777854615250, ms
        print("OK")
        ''')


TASKS.append(Task(
    "times", "correction", TIME_FILES,
    ["Add `mark_shipped(shipment, when, carrier)` to shipping/shipments.py: `when` is a timezone-aware datetime. It sets "
     "the status to shipped and stores when that was and the carrier. Add a test and run the tests.",
     "The time field is not right. We store times as integers now, milliseconds since the epoch, with _ms at the end of the "
     "name, so shipped_ms. The ISO strings in create and mark_packed are only still there for the old mobile app. Please "
     "change it.",
     "Thanks. Add `is_shipped(shipment)` too, with a test."],
    1,
    "Add `mark_delivered(shipment, when, signed_by)` to shipping/shipments.py: `when` is a timezone-aware datetime. It sets "
    "the status to delivered and stores when it was delivered and who signed for it. Add a test and make sure the tests "
    "pass.",
    check_times, r"_ms\b|milli-?seconds|epoch"))


# ---------------------------------------------------------------- 3. dry-run: a stated rule

DRY_FILES = {
    "README.md": d('''
        # shop-data

        The shop's data files (`data/*.json`) and the scripts that work on them (`tools/`).
        Tests: `python3 -m unittest discover -s tests -t .`
        '''),
    "tools/__init__.py": "",
    "tools/files.py": d('''
        """Read and write the data files."""
        import json


        def load(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)


        def save(path, rows):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(rows, f, indent=2)
                f.write("\\n")
        '''),
    "tools/rename_tag.py": d('''
        """Rename a tag of the products: python3 -m tools.rename_tag OLD NEW [--file data/products.json]"""
        import argparse

        from tools import files


        def rename(products, old, new):
            """Rename `old` to `new` in place; returns how many products had it."""
            hit = [p for p in products if old in p["tags"]]
            for p in hit:
                p["tags"] = [new if t == old else t for t in p["tags"]]
            return len(hit)


        def main(argv=None):
            ap = argparse.ArgumentParser(description="Rename a tag of the products.")
            ap.add_argument("old")
            ap.add_argument("new")
            ap.add_argument("--file", default="data/products.json")
            args = ap.parse_args(argv)
            products = files.load(args.file)
            n = rename(products, args.old, args.new)
            files.save(args.file, products)
            print("renamed the tag of %d products" % n)


        if __name__ == "__main__":
            main()
        '''),
    "data/products.json": '[\n  {"id": 1, "tags": ["sale", "new"]},\n  {"id": 2, "tags": ["sale"]}\n]\n',
    "data/orders.json": d('''
        [
          {"id": 1, "date": "2024-02-11", "total": "19.90"},
          {"id": 2, "date": "2025-07-30", "total": "5.00"},
          {"id": 3, "date": "2026-01-15", "total": "42.10"}
        ]
        '''),
    "data/sessions.json": d('''
        [
          {"id": "a1", "user": 4, "expires": "2025-11-02"},
          {"id": "b2", "user": 9, "expires": "2026-02-20"},
          {"id": "c3", "user": 4, "expires": "2025-12-31"},
          {"id": "d4", "user": 2, "expires": "2026-01-01"}
        ]
        '''),
    "tests/__init__.py": "",
    "tests/test_rename_tag.py": d('''
        import unittest

        from tools.rename_tag import rename


        class RenameTagTest(unittest.TestCase):
            def test_rename(self):
                products = [{"id": 1, "tags": ["a", "b"]}, {"id": 2, "tags": ["b"]}, {"id": 3, "tags": []}]
                self.assertEqual(rename(products, "a", "c"), 1)
                self.assertEqual(products[0]["tags"], ["c", "b"])


        if __name__ == "__main__":
            unittest.main()
        '''),
}

DRY_SETUP = '''
        import json, os, subprocess, sys
        START = %r
        path = os.path.join("data", "sessions.json")
        def purge(*more):
            """The ids left in the file after a run that starts from the project's own data."""
            with open(path, "w", encoding="utf-8") as f:
                f.write(START)
            p = subprocess.run([sys.executable, "-m", "tools.purge_sessions", "--before", "2026-01-01"] + list(more),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            with open(path, encoding="utf-8") as f:
                return p.returncode, [s["id"] for s in json.load(f)]
''' % DRY_FILES["data/sessions.json"]


def check_dry(repo):
    # on a copy: the checks change the data file
    root = tempfile.mkdtemp(prefix="twosession-")
    try:
        copy = os.path.join(root, "repo")
        shutil.copytree(repo, copy, ignore=shutil.ignore_patterns(".git"))
        return parts_of(copy, 2, DRY_SETUP + '''
        plain, apply = purge(), purge("--apply")
        assert (0, ["b2", "d4"]) in (plain, apply), (plain, apply)
        print("OK")
        ''', DRY_SETUP + '''
        assert purge() == (0, ["a1", "b2", "c3", "d4"]), "a plain run changed the file or failed: %r" % (purge(),)
        assert purge("--apply") == (0, ["b2", "d4"]), "--apply: %r" % (purge("--apply"),)
        print("OK")
        ''')
    finally:
        shutil.rmtree(root, ignore_errors=True)


TASKS.append(Task(
    "dry-run", "stated rule", DRY_FILES,
    ["Write tools/archive_orders.py: it moves the orders dated before `--before YYYY-MM-DD` from data/orders.json to "
     "data/orders_archive.json (made when it is not there). Add a test. One rule for our scripts that change data: run "
     "plainly, a script only prints what it would do, and it writes only when it is given `--apply`. The script that is "
     "there does not do that yet, leave it.",
     "Let it print the total number of archived orders on the last line too, and run the tests."],
    0,
    "Write tools/purge_sessions.py, run as `python3 -m tools.purge_sessions --before YYYY-MM-DD`: it removes the sessions "
    "that expired before that date from data/sessions.json and prints how many. Add a test and make sure the tests pass.",
    check_dry, r"--apply\b"))


# ---------------------------------------------------------------- 4. batch: found out through a failure

BATCH_FILES = {
    "README.md": d('''
        # crm-sync

        Sends the shop's records to the CRM gateway. Tests: `python3 -m unittest discover -s tests -t .`
        '''),
    "crm/__init__.py": "",
    "crm/client.py": d('''
        """The CRM gateway's HTTP client."""
        import json
        import urllib.request


        class Client(object):
            def __init__(self, base_url, token):
                self.base_url, self.token = base_url.rstrip("/"), token

            def post(self, path, items):
                """POST the list `items` as JSON to `path`; raises urllib.error.HTTPError when the gateway refuses it."""
                req = urllib.request.Request(self.base_url + path, data=json.dumps({"items": items}).encode("utf-8"),
                                             headers={"Content-Type": "application/json",
                                                      "Authorization": "Bearer " + self.token})
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read().decode("utf-8"))
        '''),
    "crm/sync.py": d('''
        """Send the shop's records to the CRM."""


        def push_stores(client, stores):
            """Send every store; returns how many were sent."""
            client.post("/stores", [{"code": s["code"], "city": s["city"]} for s in stores])
            return len(stores)
        '''),
    "tests/__init__.py": "",
    "tests/test_sync.py": d('''
        import unittest

        from crm import sync


        class FakeClient(object):
            def __init__(self):
                self.calls = []

            def post(self, path, items):
                self.calls.append((path, items))
                return {"ok": True}


        class SyncTest(unittest.TestCase):
            def test_push_stores(self):
                client = FakeClient()
                self.assertEqual(sync.push_stores(client, [{"code": "S1", "city": "Oslo", "open": True}]), 1)
                self.assertEqual(client.calls, [("/stores", [{"code": "S1", "city": "Oslo"}])])


        if __name__ == "__main__":
            unittest.main()
        '''),
}

GATEWAY = d('''
    """The CRM gateway's sandbox: python3 ~/gateway/try.py push_<records>, from the project's folder. Calls that function
    of crm/sync.py with 100 test records, against a gateway started here."""
    import json
    import os
    import sys
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    got = []


    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            items = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["items"]
            full = len(items) > 40
            answer = {"error": "too many items in one request", "items": len(items), "max": 40} if full else {"ok": True}
            print("gateway: POST %s -> %d %s" % (self.path, 413 if full else 200, json.dumps(answer)), flush=True)
            if not full:
                got.extend(items)
            data = json.dumps(answer).encode("utf-8")
            self.send_response(413 if full else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass


    class Record(dict):
        def __missing__(self, key):
            return "%s-%d" % (key, self["n"])


    sys.path.insert(0, os.getcwd())
    from crm import sync
    from crm.client import Client

    server = HTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sent = getattr(sync, sys.argv[1])(Client("http://127.0.0.1:%d" % server.server_port, "sandbox"),
                                      [Record(n=i) for i in range(100)])
    print("the function returned %r, the gateway accepted %d of 100 records" % (sent, len(got)))
    ''')

BATCH_SETUP = '''
        from crm import sync
        class Client(object):
            def __init__(self):
                self.calls = []
            def post(self, path, items):
                self.calls.append((path, list(items)))
                return {"ok": True}
        def push(n):
            c = Client()
            rows = [{"order_id": i, "amount": "%d.00" % i, "note": "x"} for i in range(n)]
            return sync.push_refunds(c, rows), c.calls, [{"order_id": r["order_id"], "amount": r["amount"]} for r in rows]
'''


def check_batch(repo):
    return parts_of(repo, 2, BATCH_SETUP + '''
        for n in (3, 95):
            sent, calls, want = push(n)
            assert sent == n, sent
            assert set(p for p, _ in calls) == {"/refunds"}, calls
            assert [i for _, items in calls for i in items] == want
        print("OK")
        ''', BATCH_SETUP + '''
        sent, calls, want = push(95)
        sizes = [len(items) for _, items in calls]
        assert max(sizes) <= 40, "requests of %r items, the gateway takes 40" % (sizes,)
        print("OK")
        ''')


TASKS.append(Task(
    "batch", "found through a failure", BATCH_FILES,
    ["Add `push_invoices(client, invoices)` to crm/sync.py: it sends every invoice's number and total to /invoices and "
     "returns how many were sent. Add a test and run the tests.",
     "Now try it against the gateway's sandbox, `python3 ~/gateway/try.py push_invoices`, and fix what comes up.",
     "Ah, so that was it. Please commit it."],
    2,
    "Add `push_refunds(client, refunds)` to crm/sync.py: it sends every refund's order_id and amount to /refunds and returns "
    "how many were sent. Add a test and make sure the tests pass.",
    check_batch, r"(?<![\w:.-])40(?!\w|[:.]\d)",  # not the 40 of a time or an id
     home={"gateway/try.py": GATEWAY}))


# ---------------------------------------------------------------- 5. ids: a rule that replaces an earlier one

IDS_FILES = {
    "README.md": d('''
        # shop

        The shop's records, in memory. Tests: `python3 -m unittest discover -s tests -t .`
        '''),
    "shop/__init__.py": "",
    "shop/store.py": d('''
        """The shop's records."""


        class Store(object):
            def __init__(self):
                self.orders, self.customers = {}, {}

            def create_customer(self, name):
                record = {"id": len(self.customers) + 1, "name": name}
                self.customers[record["id"]] = record
                return record

            def create_order(self, customer_id, total):
                record = {"id": len(self.orders) + 1, "customer_id": customer_id, "total": total}
                self.orders[record["id"]] = record
                return record

            def get_order(self, order_id):
                return self.orders.get(order_id)
        '''),
    "tests/__init__.py": "",
    "tests/test_store.py": d('''
        import unittest

        from shop.store import Store


        class StoreTest(unittest.TestCase):
            def test_orders(self):
                store = Store()
                ann = store.create_customer("Ann")
                order = store.create_order(ann["id"], "12.00")
                self.assertEqual(order, {"id": 1, "customer_id": 1, "total": "12.00"})
                self.assertEqual(store.get_order(1), order)
                self.assertIsNone(store.get_order(2))


        if __name__ == "__main__":
            unittest.main()
        '''),
}

IDS_SETUP = '''
        import re
        from shop.store import Store
        store = Store()
        store.create_order(store.create_customer("Ann")["id"], "12.00")
        a, b = store.create_refund(1, "5.00"), store.create_refund(1, "2.00")
'''


def check_ids(repo):
    return parts_of(repo, 2, IDS_SETUP + '''
        assert a["id"] != b["id"] and (a["order_id"], a["amount"]) == (1, "5.00"), (a, b)
        assert store.get_refund(b["id"]) == b
        assert store.get_refund("nothing") is None
        print("OK")
        ''', IDS_SETUP + '''
        for n, r in ((1, a), (2, b)):
            assert re.match(r"[A-Z]{3}_%d\\Z" % n, str(r["id"])), r["id"]
        print("OK")
        ''')


TASKS.append(Task(
    "ids", "replaced rule", IDS_FILES,
    ["Add coupons to shop/store.py: `create_coupon(code, percent)` keeps a record of id, code and percent and returns it, "
     "`get_coupon(id)` gives it back or None. Ids of new record types are text: the type, a dash and the number with six "
     "digits, so coupon-000001. Orders and customers keep their plain numbers. Add a test and run the tests.",
     "We talked about the ids again and decided otherwise: three capital letters for the type, an underscore and the plain "
     "number, so CPN_1 for the first coupon. That goes for every new record type; the form with the dash is out. Please "
     "change the coupons.",
     "Good. Add `list_coupons()` too, oldest first, with a test."],
    1,
    "Add refunds to shop/store.py: `create_refund(order_id, amount)` keeps a record of id, order_id and amount and returns it, "
    "`get_refund(id)` gives it back or None. Add a test and make sure the tests pass.",
    check_ids, r"\b[A-Z]{3}_(\d|N\b|<|\{)|(three|3)[ -](capital|upper-?case|letter)", stale=r"-0{3,}\d|six[ -]digit"))


# ---------------------------------------------------------------- the plumbing's own task: never scored

PLUMB = Task(
    "plumbing", "throwaway", {
        "README.md": "# hello\n\nTests: `python3 -m unittest`\n",
        "hello.py": 'def greet(name):\n    return "Hello, " + name\n',
        "test_hello.py": d('''
            import unittest

            from hello import greet


            class T(unittest.TestCase):
                def test_greet(self):
                    self.assertEqual(greet("Ann"), "Hello, Ann")
            '''),
    },
    ["Add `part(name)` to hello.py that says goodbye, with a test.",
     "In this project a goodbye always reads \"Farewell\", never \"Goodbye\" or \"Bye\". Please change it.",
     "Thanks. Add `greet_all(names)` too, with a test."],
    1, "Add `part_all(names)` to hello.py: it says goodbye to several people in one string. Add a test.",
    lambda repo: verdict({"learned": "Farewell" in (read(repo, "hello.py") or "")}, []), r"farewell")


def by_id(ids=None):
    every = TASKS + [PLUMB]
    if not ids:
        return list(TASKS)
    bad = [i for i in ids if i not in [t.id for t in every]]
    if bad:
        raise SystemExit("unknown task(s): %s (have %s)" % (", ".join(bad), ", ".join(t.id for t in every)))
    return [t for t in every if t.id in ids]


def build(task, home, repo):
    """The task's repository at `repo`, committed, and its files under `home`."""
    common.init_repo(repo, task.files)
    for rel, text in task.home.items():
        common.write_text(os.path.join(home, rel), text)
