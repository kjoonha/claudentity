"""Finding what claudentity keeps: `claudentity recall` and `claudentity why`."""
import datetime
import json
import os
import re
import time

import core
import journals
import learnbase
import learnlog
import prov
import recall
from learnbase import BULLET, NL, SHARED


def page_line_holds(line, piece):
    """(whether page line `line` holds `piece`, whether it is `piece` whole) with spaces collapsed and, for the
    second, its bullet aside: `forget` and a `remove` item pick the one equal line when a piece is on several."""
    flat = " ".join(line.split())
    return piece in flat, BULLET.sub("", flat) == piece


def locate(identity, piece):
    """((item, folder), None) for the one memory entry or page line of identity `identity` (or its team's, or the
    user's) that holds `piece`, else (None, why not). Of a line the identity and its team both hold: the identity's."""
    w = core.wiki
    shared, hits = core.shared_wiki(), []
    mine = [shared] if identity == SHARED else core.identity_folders(identity)
    for target, folder in [(t, f) for f in mine for t in ("memory", "rules")] + [("user", shared)]:
        hits += [({"target": target}, folder, " ".join(e.split()) == piece)
                 for e in w.memory_entries(folder, target) if piece in " ".join(e.split())]
    for folder in mine + [shared] * (shared not in mine):
        for name in w.pages(folder):
            lines = (w.read_text(w.page_path(folder, name)) or "").splitlines()[1:]
            hits += [({"target": "page", "page": name}, folder, whole)
                     for holds, whole in (page_line_holds(l, piece) for l in lines) if holds]
    if len(hits) != 1:  # "Use uv" is also a piece of "Use uv for venvs": the one equal line is the one meant
        whole = [h for h in hits if h[2]]
        if len(whole) > 1:
            whole = [h for h in whole if h[1] not in mine[1:]]
        hits = whole if len(whole) == 1 else hits
    if len(hits) != 1:
        return None, ("%s holds that text on %d lines: give more of it" % (identity, len(hits)) if hits
                      else "nothing in identity %s holds that text" % identity)
    return (hits[0][0], hits[0][1]), None


def why_line(identity, piece):
    """{"identity", "where", "text", "record", "freshness"} for the line `piece` names (see `locate`), or (None, why)."""
    hit, problem = locate(identity, piece)
    if problem:
        return None, problem
    item, folder = hit
    rel = item["target"] + ".md" if item["target"] in ("memory", "rules", "user") else "pages/" + item["page"]
    text = (core.wiki.read_text(os.path.join(folder, *rel.split("/"))) or "")
    mine = [l for l in text.splitlines() if piece in " ".join(l.split()) and prov.eligible(rel, l)]
    line = prov.norm(mine[0]) if len(mine) == 1 else piece
    k = prov.key(rel, line)
    rec = prov.lines(folder).get(k)
    whose = ("shared" if folder == core.shared_wiki() else
             identity if folder == core.identity_wiki_path(identity) else identity + " team")
    out = {"identity": identity, "where": rel, "wiki": whose, "text": line, "key": k, "record": rec}
    out["freshness"] = prov.check(rec, folder) if rec else None
    return out, None


def cmd_why(args):
    """Where a memory entry or page line came from, and whether the files it names still hold."""
    identity, piece = learnbase.pick_identity(args.identity), " ".join(args.text.split())
    if not identity:
        return 1
    if not piece:
        return core.fail("why what?")
    got, problem = why_line(identity, piece)
    if problem:
        return core.fail(problem)
    if args.json:
        print(json.dumps(got, ensure_ascii=False))
        return 0
    rec, fresh = got["record"], got["freshness"]
    print(u"%s (%s): %s" % (got["where"], got["wiki"], got["text"]))
    if not rec:
        print(u"no record: written by hand, or before claudentity kept records")
        return 0
    origin = u"by %s" % rec["by"] if rec.get("by") else u"from session %s" % (rec.get("session") or "?")  # by: a teammate
    print(u"learned %s %s (%s, evidence: %s)" % (rec.get("learned"), origin, rec.get("source"), rec.get("evidence")))
    repo = rec.get("repo") or {}
    if repo:
        print(u"repo %s, branch %s, commit %s" % (repo.get("name") or repo.get("slug"), repo.get("branch") or "-",
                                                    (repo.get("commit") or "-")[:10]))
    for f in rec.get("files") or []:
        print(u"file %s %s" % (f.get("path"), ", ".join(f.get("symbols") or [])))
    for c in prov.shown_commands(rec):
        print(u"command %s" % c)
    detail = " (%s%s)" % (fresh["path"], ", " + fresh["symbol"] if fresh.get("symbol") else "") if fresh.get("path") \
        and fresh["status"] != "fresh" else ""
    print(u"now: %s%s" % (fresh["status"], detail))
    return 0


# ---------------------------------------------------------------- recall

RECALL_LIMIT = 8


def warm_vectors(identity):
    """Encode the lines `claudentity recall` and a session's first prompt search (the identity's wikis and journal) that have no
    vector yet, so no hook waits for it. The curator runs apart from any session; nothing when embeddings are not
    installed, and a failure only logs."""
    try:
        import embed
        if not embed.available():
            return
        docs = recall_docs([identity] if identity and identity != SHARED else [])
        texts = [recall.passage_text(d) for d in docs]
        if embed.uncached(texts):
            embed.encode(texts, "passage")
    except Exception as e:  # noqa: BLE001 - the vectors are extra: recall works without them
        learnbase.note("vectors not warmed for %s: %s: %s" % (identity, type(e).__name__, e))


def rank_docs(docs, query, k):
    """[(doc index, confidence)] of `docs` that fit `query`, best first: recall.hybrid (words and, when installed,
    meaning)."""
    return recall.hybrid(docs, query, k) if docs else []


def recall_docs(identities, journal=True, times=None, standing=True, unbound=False):
    """recall.Doc for every memory entry and page line of the identities `identities` (names) and of the
    shared wiki (user.md too), and, with `journal`, every journal entry of those identities and the shared journal, and with
    `unbound` the journal of sessions bound to no identity; with `standing`, the rules.md and user.md entries too (a
    session is shown those whole). `rel` is "<wiki> <file>" (a team's wiki: "<identity> team <file>"), which
    `claudentity recall` prints. `times` (a list) gets each doc's time in seconds: when its line was
    learned (its record), when its journal entry was written, or None (a line written by hand)."""
    w, docs = core.wiki, []
    times = [] if times is None else times
    ids = dict(core.identities(), shared=SHARED) if journal else {}
    forgot = learnlog.forgotten_tags() if journal else set()

    def shown(text, hide):  # a journal entry as a session reads it: no tags, no line resting on a forgotten fact
        return " ".join(" ".join(journals.untagged(l) for l in text.split(NL) if not journals.line_tags(l) & hide).split())

    def add(label, text, context, when=None):
        docs.append(recall.Doc(str(len(docs)), label, text, context))
        times.append(when)
    wikis = [(identity + label, folder) for identity in identities
             for folder, label in zip(core.identity_folders(identity), ("", " team"))]
    for name, folder in wikis + [("shared", core.shared_wiki())]:
        recs = prov.lines(folder)

        def learned(rel, line):
            rec = recs.get(prov.key(rel, line)) or {}
            return learnbase.parse_stamp(rec.get("learned"))
        for target in (("memory", "rules", "user") if name == "shared" else ("memory", "rules")) if standing \
                else ("memory",):
            for e in w.memory_entries(folder, target):
                add("%s %s.md" % (name, target), " ".join(e.split()), target, learned(target + ".md", e))
        for page in w.pages(folder):
            body = w.read_text(w.page_path(folder, page)) or ""
            try:
                when = w.when_of(body)
            except w.WikiError:
                when = ""
            for l in body.splitlines():
                if prov.eligible("pages/" + page, l):  # the lines that get a record: short steps too
                    add("%s pages/%s" % (name, page), " ".join(l.split()), "%s %s" % (page, when),
                        learned("pages/" + page, l))
        if journal and name in ids:  # a team has no journal
            hide = forgot if name == "shared" else forgot | learnlog.forgotten_tags(ids[name])
            for head, text, at in journals.journal_entries(ids[name]):
                if shown(text, hide):
                    add("%s journal %s" % (name, head), shown(text, hide), head, at)
    if journal and unbound:
        for head, text, at in journals.journal_entries(None):
            if shown(text, forgot):
                add("unbound journal %s" % head, shown(text, forgot), head, at)
    return docs


def parse_when(text, now=None, end=False):
    """Seconds since the epoch for `--since`/`--until`: `<N>d` or `<N>h` ago, or a local date YYYY-MM-DD: its start,
    or with `end` the start of the next day (local midnight, so a day of 23 or 25 hours ends where it does).
    Raises ValueError."""
    text = str(text or "").strip()
    now = time.time() if now is None else now
    m = re.match(r"^(\d+)\s*([dh])$", text)
    if m:
        return now - int(m.group(1)) * (86400 if m.group(2) == "d" else 3600)
    day = datetime.datetime.strptime(text, "%Y-%m-%d").date() + datetime.timedelta(days=1 if end else 0)
    return time.mktime(day.timetuple())


def cmd_recall(args):
    """The memory entries, page lines and journal entries that best fit the words, best first (read-only). With
    `--since`/`--until` only what was learned or written in that time; with them and no words, the newest first."""
    learnbase.warn_shared_ids()
    query = " ".join(" ".join(args.query).split())
    try:
        since = parse_when(args.since) if args.since else None
        until = parse_when(args.until, end=True) if args.until else None  # a date as --until includes that day
    except ValueError:
        return core.fail("--since and --until take 7d, 12h or a date like 2026-12-01")
    if not query and since is None and until is None:
        return core.fail("recall what? give words, or --since / --until")
    identities = sorted(core.identities())
    if args.identity:
        if args.identity not in identities:
            return core.fail("no identity %s; the identities: %s" % (args.identity, ", ".join(identities) or "(none)"))
        identities = [args.identity]
    times = []
    docs = recall_docs(identities, journal=not args.no_journal, times=times, unbound=not args.identity)
    limit = args.limit if args.limit and args.limit > 0 else RECALL_LIMIT
    keep = [i for i in range(len(docs)) if (since is None and until is None) or (
        times[i] is not None and (since is None or times[i] >= since) and (until is None or times[i] < until))]
    if query:
        sub = [docs[i] for i in keep]
        hits = [(keep[j], c) for j, c in rank_docs(sub, query, limit)]
    else:
        hits = [(i, 1.0) for i in sorted(keep, key=lambda i: -times[i])[:limit]]
    rows = [{"where": docs[i].rel, "text": docs[i].text, "score": round(c, 3)} for i, c in hits]
    if args.json:
        print(json.dumps({"query": query, "hits": rows}, ensure_ascii=False))
        return 0
    if not rows:
        print(u"nothing claudentity keeps matches%s" % (": " + query if query else " in that time"))
        return 0
    for r in rows:
        print(u"%s: %s" % (r["where"], r["text"]))
    if any(" pages/" in r["where"] for r in rows):
        print(u"(a page whole: claudentity wiki read <page> --wiki <identity>)")
    return 0
