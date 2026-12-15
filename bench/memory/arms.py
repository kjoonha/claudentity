# -*- coding: utf-8 -*-
"""What the session sees under each arm of the pick eval (the A/B harness).
Arm 1: today's snapshot (memory.md, user.md, index with when: lines).
Arm 2: the same wiki with `keys:` lines under the pages' when: lines (Phase 3 format).
Arm 3: arm 2 plus a per-prompt lexical injection. Its injection lives ONLY here: the product has none.
At baseline arms 2 and 3 are unavailable (no recall.py): build_arm says so."""
import collections
import os
import shutil

import common
import targets

Arm = collections.namedtuple("Arm", "snapshot inject reason")
MEMORY_IDS = dict((m[1], m[0]) for m in targets.MEMORY)
INJECT_LINES, INJECT_CHARS = 3, 600


def memory_id(entry):
    return MEMORY_IDS.get(entry) or "m%08x" % (abs(hash(entry)) % (1 << 32))


def wiki_docs(folder):
    """[(key, text)] for the lexical reference: one doc per memory entry (key memory.md#id) and per page line
    (key pages/<name>.md, the text carrying the page's name and `when:` line as context)."""
    docs = []
    try:
        with open(os.path.join(folder, "memory.md"), encoding="utf-8") as f:
            for l in f.read().splitlines():
                if l.startswith("- "):
                    docs.append(("memory.md#" + memory_id(l[2:].strip()), l[2:].strip()))
    except IOError:
        pass
    pdir = os.path.join(folder, "pages")
    for name in sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []:
        with open(os.path.join(pdir, name), encoding="utf-8") as f:
            rows = f.read().splitlines()
        context = "%s %s" % (name[:-3].replace("-", " "), rows[0][5:].strip() if rows and rows[0].startswith("when:") else "")
        for l in rows[1:]:
            if l.strip() and not l.startswith("keys:"):
                docs.append(("pages/" + name, "%s %s" % (l.strip(" -"), context)))
    return docs


def wiki_key_docs(folder):
    """[(key, line, keys text, context)] for the product's scorer: the page lines without the `when:` and `keys:`
    lines, each with its page's keys and its name and `when:` text."""
    docs = []
    for key, text in wiki_docs(folder):
        if not key.startswith("pages/"):
            docs.append((key, text, "", ""))
            continue
        with open(os.path.join(folder, key), encoding="utf-8") as f:
            rows = f.read().splitlines()
        when = rows[0][5:].strip() if rows and rows[0].startswith("when:") else ""
        keys = rows[1][5:].strip() if len(rows) > 1 and rows[1].startswith("keys:") else ""
        line = text.rsplit(" " + key[6:-3].replace("-", " "), 1)[0]
        docs.append((key, line, keys, "%s %s" % (key[6:-3].replace("-", " "), when)))
    return docs


def add_keys(folder, keys):
    """Write each page's keys (`{"testing.md": ["pytest", ...]}`) as a `keys:` line under its `when:` line."""
    for name, terms in keys.items():
        path = os.path.join(folder, "pages", name)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            rows = f.read().splitlines()
        rows.insert(1, "keys: " + ", ".join(terms))
        common.write_text(path, "\n".join(rows) + "\n")


def write_index(P, folder, keys):
    """index.md with each page's keys after its `when:` text (bench only: the product's index has no keys)."""
    lines = []
    for page in P.wiki.pages(folder):
        when = P.wiki._when_or(P.wiki._read(P.wiki.page_path(folder, page)))
        terms = keys.get(page) or []
        lines.append("- %s: %s%s\n" % (page, when, "  (keys: %s)" % ", ".join(terms) if terms else ""))
    P.wiki._write(os.path.join(folder, "index.md"), "".join(lines))


def build_arm(P, arm, root, folder, shared, identity, keys=None):
    """Arm(snapshot text, inject(query) -> text or "", reason when unavailable)."""
    if arm == 1:
        return Arm(P.wiki.snapshot(shared, folder, identity, True), None, None)
    if not keys:
        return Arm(None, None, "needs cases/pick-keys.json (eval.py pick --make-keys)")
    copy = os.path.join(root, "arm%d-wiki" % arm)
    if os.path.isdir(copy):
        shutil.rmtree(copy)
    shutil.copytree(folder, copy)
    add_keys(copy, keys)
    write_index(P, copy, keys)
    snap = P.wiki.snapshot(shared, copy, identity, True)
    if arm == 2:
        return Arm(snap, None, None)
    try:
        import recall  # noqa: F401  (Phase 3b)
    except ImportError:
        return Arm(None, None, "needs Phase 3b: no recall.py")
    return Arm(snap, lambda query: injection(recall, copy, query), None)


def injection(recall, folder, query):
    """Arm 3 only: the lexical hits above threshold as at most INJECT_LINES lines / INJECT_CHARS characters."""
    docs = [recall.Doc(key, key.split("#")[0], text, context) for key, text, keys, context in wiki_key_docs(folder)]
    # the page's keys score like words of the line
    scored = [d._replace(text="%s %s" % (d.text, k)) for d, (_, _, k, _) in zip(docs, wiki_key_docs(folder))]
    scorer = recall.Lexical()
    scorer.fit(scored)
    out, used = [], 0
    for i, conf in scorer.rank(query, INJECT_LINES):
        line = "- %s: %s" % (docs[i].rel, docs[i].text)
        if used + len(line) > INJECT_CHARS:
            break
        out.append(line)
        used += len(line)
    return "\n".join(out)
