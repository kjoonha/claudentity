# -*- coding: utf-8 -*-
"""A seeded, synthetic identity wiki written as real wiki files: the hand-written targets of targets.py plus
template filler with near-miss topics. `build(folder, ...)` is deterministic for a given size."""
import io
import os
import random

import targets

SEED = 7
MODULES = ["cart", "orders", "catalog", "billing", "shipping", "inventory", "reviews", "coupons", "accounts", "reports"]
TEAMS = ["platform", "payments", "growth", "data", "mobile"]
FILLER = [
    "Keep {m} changes small: one concern per pull request",
    "The {m} module has its own README under src/shop/{m}/",
    "Ask the {t} team before changing the {m} contract",
    "{m} tests are slow: mark them with @pytest.mark.slow",
    "Do not import {m} from the {n} package: it creates a cycle",
    "The {m} owner on call this quarter is the {t} team",
    "Public functions of {m} carry type hints and a one-line docstring",
    "A {m} change that touches {n} needs a note in CHANGELOG.md",
]
SUFFIXES = ["legacy", "admin", "v1", "notes", "checklist", "mobile", "batch", "internal"]
MEMORY_FILLER = [
    "The repo root is the folder with pyproject.toml; run every command from there",
    "Product names in the UI come from locales, never from code",
    "The staging database is shared: do not run destructive scripts on it",
    "Review comments are answered in the PR, not in chat",
]
USER_ENTRIES = [
    "The user prefers answers in Korean unless the code or a quote is in English",
    "Ask before deleting files or branches",
    "The user reads diffs, not summaries: show the diff for non-trivial changes",
]
CAP_MEMORY = 2200
CAP_PAGE = 6000


def _w(path, text):
    d = os.path.dirname(path)
    if not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _filler_lines(rng, count):
    out = []
    while len(out) < count:
        line = "- " + rng.choice(FILLER).format(m=rng.choice(MODULES), n=rng.choice(MODULES), t=rng.choice(TEAMS))
        if line not in out:
            out.append(line)
    return out


def page_texts(rng, filler_per_page=4):
    """{page name: text} of the 32 target pages, each with `filler_per_page` filler lines."""
    pages = {}
    for name, when, lines, _, _, _ in targets.PAGES:
        body = [l if l[:1].isdigit() else "- " + l for l in lines]
        pages[name] = "\n".join(["when: " + when] + body + _filler_lines(rng, filler_per_page)) + "\n"
    return pages


def filler_page(rng, index):
    """A near-miss page: a target's topic with a suffix and generic lines. (name, text)"""
    base = targets.PAGES[index % len(targets.PAGES)]
    suffix = SUFFIXES[(index // len(targets.PAGES)) % len(SUFFIXES)]
    stem = base[0][:-3]
    name = ("%s-%s.md" % (stem, suffix))[:43]
    when = "before touching the %s %s: notes" % (suffix, stem.replace("-", " "))
    text = "\n".join(["when: " + when] + _filler_lines(rng, rng.randint(4, 7))) + "\n"
    return name, text


QUALIFIERS = ["the legacy admin tool", "the mobile app", "the nightly batch jobs", "the internal dashboard",
              "the partner API", "the data warehouse export", "the staging cluster", "the v1 endpoints",
              "the vendor SDK", "the demo environment", "the support scripts", "the marketing site"]


def stress_page(rng, index):
    """A near-miss page for the stress corpus: the `when:` line of a target page with another subject, so the
    index holds many lines that read alike. (name, text)"""
    base = targets.PAGES[index % len(targets.PAGES)]
    q = QUALIFIERS[(index // len(targets.PAGES)) % len(QUALIFIERS)]
    head, _, tail = base[1].partition(":")
    when = ("%s for %s:%s" % (head, q, tail))[:120]
    name = ("%s-%s.md" % (base[0][:-3], "-".join(q.split()[1:]).lower()))[:43]
    return name, "\n".join(["when: " + when] + _filler_lines(rng, rng.randint(4, 7))) + "\n"


def memory_text(rng):
    entries = [m[1] for m in targets.MEMORY] + MEMORY_FILLER
    return "".join("- %s\n" % e for e in entries)


def build(folder, shared=None, lines=None, large=False, rebuild_index=None, stress=False):
    """Write the wiki into `folder` (and user.md into `shared`). `large`: ~90 pages; `stress`: 200 pages, 168 of them near-miss pages whose `when:` reads like a target's; `lines`: add filler pages
    until the wiki holds about that many lines. Returns {"pages": n, "lines": n}."""
    rng = random.Random(SEED)
    pages = page_texts(rng)
    want_pages = 200 if stress else 90 if large else 0
    i = 0
    while True:
        total = sum(t.count("\n") for t in pages.values()) + len(memory_text(rng).splitlines()) + len(pages)
        if lines is not None and total >= lines and len(pages) >= (32 if lines >= 300 else 0):
            break
        if lines is None and len(pages) >= max(want_pages, 32):
            break
        if lines is not None and lines < 300 and len(pages) <= 32 and total >= lines:
            break
        name, text = stress_page(rng, i) if stress else filler_page(rng, i)
        i += 1
        if name not in pages:
            pages[name] = text
        if i > 5000:
            break
    if lines is not None and lines < 300:  # a small wiki: drop target pages from the end to fit
        while len(pages) > 3 and (sum(t.count("\n") for t in pages.values()) + len(pages) + 12) > lines:
            pages.pop(sorted(pages)[-1])
    for name in sorted(pages):
        _w(os.path.join(folder, "pages", name), pages[name])
    _w(os.path.join(folder, "memory.md"), memory_text(rng))
    if shared:
        _w(os.path.join(shared, "user.md"), "".join("- %s\n" % e for e in USER_ENTRIES))
    if rebuild_index:
        rebuild_index(folder)
    n_lines = sum(t.count("\n") for t in pages.values()) + len(memory_text(rng).splitlines()) + len(pages)
    return {"pages": len(pages), "lines": n_lines}
