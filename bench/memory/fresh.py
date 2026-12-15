# -*- coding: utf-8 -*-
"""1c: staleness eval (no model). A toy repo of 12 files with 24 facts anchored to a file and a symbol; each mutation is
applied to a fresh copy and every freshness policy says flagged or not. `baseline` is the product today: it never flags.
The three candidate policies are implemented here so Phase 2 can compare the product's prov.status against them."""
import hashlib
import os
import shutil
import sys

import common
import metrics

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "claudentity", "bin"))
import prov  # noqa: E402 -- the product's own freshness, scored beside the candidate policies

T0 = 1764800000.0
FILES = ["cart", "orders", "catalog", "billing", "shipping", "inventory", "reviews", "coupons", "accounts", "reports", "search", "mail"]


def source(name):
    return ("import os\n\nSETTING_%s = os.environ.get('%s_MODE', 'a')\n\n\ndef load_%s():\n    return SETTING_%s\n\n\n"
            "def save_%s(value):\n    return value\n" % (name.upper(), name.upper(), name, name.upper(), name))


def facts():
    """24 facts: (id, file, symbol)."""
    out = []
    for n in FILES:
        out.append(("%s-load" % n, "src/%s.py" % n, "load_%s" % n))
        out.append(("%s-setting" % n, "src/%s.py" % n, "SETTING_%s" % n.upper()))
    return out


def norm_sha(data):
    return hashlib.sha1(data.replace(b"\r\n", b"\n")).hexdigest()


def record(root, fact):
    """What claudentity would store when it learned the fact: size, mtime, normalised sha1, the symbol."""
    _, rel, symbol = fact
    path = os.path.join(root, rel)
    with open(path, "rb") as f:
        data = f.read()
    info = {"repo": {"name": os.path.basename(root), "root": root.replace("\\", "/")}}
    files = prov.anchors("%s holds %s" % (rel, symbol), info)  # what the curator stores for the same sentence
    return {"path": rel, "size": len(data), "mtime": os.path.getmtime(path), "sha1": norm_sha(data), "symbol": symbol, "root": root,
            "prov": {"repo": info["repo"], "files": files}}


def status(policy, rec, root):
    """True when the policy flags the fact (file gone, changed, or its symbol gone); "unknown" when the repo root is missing."""
    if policy == "baseline":
        return False
    if policy == "product":
        got = prov.check(rec["prov"])["status"]
        return "unknown" if got == "unknown" else got != "fresh"
    if not os.path.isdir(rec["root"]) or not os.path.isdir(root):
        return "unknown"
    path = os.path.join(root, rec["path"])
    if not os.path.isfile(path):
        return True
    with open(path, "rb") as f:
        data = f.read()
    same_stat = (len(data), os.path.getmtime(path)) == (rec["size"], rec["mtime"])
    if policy == "P_mtime":
        return not same_stat
    if policy == "P_hash":
        return norm_sha(data) != rec["sha1"]
    if same_stat or norm_sha(data) == rec["sha1"]:  # P_symbol
        return False
    return rec["symbol"].encode("utf-8") not in data


def build_repo(root):
    files = dict(("src/%s.py" % n, source(n)) for n in FILES)
    for rel, text in files.items():
        common.write_text(os.path.join(root, rel), text)
        os.utime(os.path.join(root, rel), (T0, T0))


def mutate(name, root, git_ok):
    """Apply mutation `name`; return (should_flag(fact) -> True/False/None (unknown expected), applicable)."""
    def edit(rel, fn, bump=10):
        p = os.path.join(root, rel)
        with open(p, "rb") as f:
            data = f.read()
        with open(p, "wb") as f:
            f.write(fn(data))
        os.utime(p, (T0 + bump, T0 + bump))
    target = "src/cart.py"
    on_file = lambda fact: fact[1] == target  # noqa: E731
    if name == "none":
        return (lambda f: False), True
    if name == "touch":
        os.utime(os.path.join(root, target), (T0 + 10, T0 + 10))
        return (lambda f: False), True
    if name == "unrelated":
        edit(target, lambda d: d + b"\n\ndef other_helper():\n    return 1\n")
        return (lambda f: False), True
    if name == "symbol_removed":
        edit(target, lambda d: d.replace(b"def load_cart", b"def fetch_cart"))
        return (lambda f: f[0] == "cart-load"), True
    if name == "file_deleted":
        os.remove(os.path.join(root, target))
        return on_file, True
    if name == "file_renamed":
        os.rename(os.path.join(root, target), os.path.join(root, "src/cart_v2.py"))
        return on_file, True
    if name == "crlf":
        edit(target, lambda d: d.replace(b"\n", b"\r\n"))
        return (lambda f: False), True
    if name == "branch_checkout":
        if not git_ok:
            return None, False
        base = ["-c", "user.name=bench", "-c", "user.email=bench@example.com"]
        common.git(["add", "-A"], root)
        common.git(base + ["commit", "-q", "-m", "base"], root)
        common.git(["checkout", "-q", "-b", "other"], root)
        edit(target, lambda d: d.replace(b"def load_cart", b"def fetch_cart"))
        common.git(["add", "-A"], root)
        common.git(base + ["commit", "-q", "-m", "other"], root)
        common.git(["checkout", "-q", "main"], root)
        common.git(["checkout", "-q", "other"], root)
        os.utime(os.path.join(root, target), (T0 + 20, T0 + 20))
        return (lambda f: f[0] == "cart-load"), True
    if name == "moved":
        return None, True
    raise ValueError(name)


MUTATIONS = ["none", "touch", "unrelated", "symbol_removed", "file_deleted", "file_renamed", "branch_checkout", "moved", "crlf"]
POLICIES = ["baseline", "P_mtime", "P_hash", "P_symbol", "product"]


def run(tmp):
    git_ok = common.have_git()
    results = dict((p, []) for p in POLICIES)
    skipped = []
    for name in MUTATIONS:
        root = os.path.join(tmp, "repo-" + name)
        build_repo(root)
        if git_ok:
            common.init_repo(root, {})
        recs = dict((f[0], record(root, f)) for f in facts())
        should, ok = mutate(name, root, git_ok)
        if not ok:
            skipped.append(name)
            continue
        check_root = root
        if name == "moved":
            moved = root + "-moved"
            shutil.move(root, moved)
            check_root = root  # the recorded root is gone
        for fact in facts():
            for policy in POLICIES:
                got = status(policy, recs[fact[0]], check_root)
                results[policy].append({"mutation": name, "fact": fact[0], "should": None if name == "moved" else should(fact),
                                        "flagged": got is True, "unknown": got == "unknown"})
    return {"policies": metrics.score_fresh(results), "mutations": [m for m in MUTATIONS if m not in skipped],
            "skipped": skipped, "facts": len(facts()), "files": len(FILES)}
