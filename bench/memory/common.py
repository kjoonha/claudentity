# -*- coding: utf-8 -*-
"""Shared parts of the memory benchmark: loading the product code, the cost ledger, result metadata."""
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BIN = os.path.join(ROOT, "claudentity", "bin")
CASES = os.path.join(HERE, "cases")
RESULTS = os.path.join(HERE, "results")
for _p in (HERE, BIN):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# USD per million tokens (input, output): used only by --dry-run, the real cost is what claude -p reports
PRICES = {"haiku": (1.0, 5.0), "sonnet": (3.0, 15.0), "opus": (5.0, 25.0)}
OVERHEAD_TOKENS = 500  # what `claude -p --tools ""` adds around the prompt; calibrated on the first real run (15 cases, sonnet)
OUTPUT_TOKENS = 400


class Product(object):
    """The product modules, with CLAUDENTITY_HOME pointed at a temp folder (`use(home)` switches it)."""
    def __init__(self):
        import basic, core, curator, extractor, learnbase, learner, lookup, prov, recall, transcripts, undolog, wiki  # noqa: E401
        claudentity = core  # the command line (core.main), the identities and the wikis' paths
        self.claudentity, self.core, self.wiki, self.basic, self.prov, self.recall = claudentity, core, wiki, basic, prov, recall
        self.learnbase, self.transcripts, self.extractor, self.learner = learnbase, transcripts, extractor, learner
        self.curator, self.undolog, self.lookup = curator, undolog, lookup

    def use(self, home, config=None):
        if not os.path.isdir(home):
            os.makedirs(home)
        os.environ["CLAUDENTITY_HOME"] = home
        if config is not None:
            write_json(os.path.join(home, "config.json"), config)
        return self


def write_json(path, data):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + u"\n")


def read_json(path):
    with io.open(path, encoding="utf-8") as f:
        return json.load(f)


def write_text(path, text):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def sha1_files(paths):
    out = {}
    for p in sorted(paths):
        with open(p, "rb") as f:
            out[os.path.relpath(p, HERE).replace("\\", "/")] = hashlib.sha1(f.read().replace(b"\r\n", b"\n")).hexdigest()
    return out


def cost_log_total(home):
    """Sum of the cost.log of an CLAUDENTITY_HOME (what learner.run_model logged)."""
    total, path = 0.0, os.path.join(home, "learn", "cost.log")
    try:
        with io.open(path, encoding="utf-8") as f:
            for l in f:
                try:
                    total += float(json.loads(l).get("cost") or 0)
                except (ValueError, TypeError, AttributeError):
                    continue
    except (IOError, OSError):
        pass
    return total


class Ledger(object):
    """Spend across homes; `room()` is what a call may still cost before the cap."""
    def __init__(self, budget):
        self.budget, self.spent, self.calls, self._seen = float(budget), 0.0, 0, {}

    def settle(self, home):
        total = cost_log_total(home)
        self.spent += max(0.0, total - self._seen.get(home, 0.0))
        self._seen[home] = total
        self.calls += 1

    def exhausted(self):
        return self.spent >= self.budget


def estimate_cost(model, chars):
    pin, pout = PRICES.get(model, PRICES["sonnet"])
    tokens_in = chars / 3.2 + OVERHEAD_TOKENS
    return round((tokens_in * pin + OUTPUT_TOKENS * pout) / 1e6, 4)


def git(args, cwd):
    p = subprocess.run(["git"] + args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout.decode("utf-8", "replace").strip()


def have_git():
    return shutil.which("git") is not None


def init_repo(path, files):
    """A toy repo with `files` ({relative path: text}) committed; returns the commit or None without git."""
    for rel, text in files.items():
        write_text(os.path.join(path, rel), text)
    if not have_git():
        return None
    base = ["-c", "user.name=bench", "-c", "user.email=bench@example.com"]
    if not os.path.isdir(os.path.join(path, ".git")):
        git(["init", "-q", "-b", "main"], path)
    git(["add", "-A"], path)
    git(base + ["commit", "-q", "-m", "toy", "--allow-empty"], path)
    return git(["rev-parse", "HEAD"], path)[1]


def meta(model=None, case_files=(), extra=None):
    rc, commit = git(["rev-parse", "HEAD"], ROOT) if have_git() else (1, None)
    dirty = git(["status", "--porcelain", "--", "claudentity"], ROOT)[1] if rc == 0 else None
    out = {"commit": commit if rc == 0 else None, "product_dirty": bool(dirty), "os": platform.platform(),
           "python": platform.python_version(), "model": model, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "case_sha1": sha1_files(case_files)}
    out.update(extra or {})
    return out


def temp_root(prefix="claudentity-bench-"):
    return tempfile.mkdtemp(prefix=prefix)
