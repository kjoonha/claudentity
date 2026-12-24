"""This machine's files of a team: its wiki here, what the last sync left, and the lines held back."""
import os

import core
import files
import prov
import teamfacts
import teamgit
import wiki

LOCK_WAIT = 60  # seconds a sync waits for another sync of the same team
RECORDS_WAIT = 30  # ... and for the records lock
TRIES = 3  # times a sync starts over because somebody else pushed first
MESSAGE = "claudentity: sync [skip ci]"


def _state(ident, name):
    return os.path.join(core.team_dir(ident), name)


def hold(ident, rel, text, why):
    """Note in held.json that the line `text` of file `rel` (with its bullet or without; or a page's name) stays on this
    machine, and why:
    "secret" (its text is not kept), "word", "env", "me", "folder", "review" or "conflict". For a caller that holds the
    records lock."""
    entry = {"tag": prov.fact_tag(rel, text), "rel": rel, "text": None if why == "secret" else prov.norm(text),
             "why": why, "time": wiki.stamp()}
    rows = [r for r in core.user_list(_state(ident, "held.json"), dict) if r.get("tag") != entry["tag"]]
    core.write_json_atomic(_state(ident, "held.json"), rows + [entry])


def held_gone(ident, before, after):
    """The entries of held.json whose lines are gone from the own notes (`before`, `after`: their prov.texts)."""
    was, now = (set(prov.norm(l) for text in side.values() for l in text.splitlines()) for side in (before, after))
    return [r for r in core.user_list(_state(ident, "held.json"), dict)
            if isinstance(r.get("text"), str) and r["text"] in was - now]


def change_held(ident, gone, back=()):
    """Take the entries `gone` out of held.json, as their lines do not wait to be shared any more, and put `back` those
    whose lines are in the own notes again. For a caller that holds the records lock."""
    path = _state(ident, "held.json")
    rows = core.user_list(path)
    left = [r for r in rows if r not in gone]
    tags = set(r.get("tag") for r in left if isinstance(r, dict))
    left += [r for r in back if isinstance(r, dict) and r.get("tag") not in tags]
    if left != rows:
        core.write_json_atomic(path, left)


def _approved(ident):
    """The tags of what the user let pass the check."""
    return set(core.user_list(_state(ident, "approved.json"), str))


def both(ident):
    """The keys of the lines here that a teammate learned too, as far as the syncs saw: one record of the two is left in
    the end, which does not tell."""
    return set(core.user_list(_state(ident, "both.json"), str))


def _note_both(ident, base, mine, shown, kept):
    """Add to both.json what came in with somebody else's record for a line that is here too (see `both`); lines that are
    gone leave it."""
    old, there, now = teamfacts._keys(base), teamfacts._keys(shown), teamfacts._keys(kept)
    came = set(k for k in teamfacts._keys(mine) if k in there and teamfacts._whose(shown, k) != teamfacts._whose(mine, k)
               and not (k in old and teamfacts._whose(shown, k) == teamfacts._whose(base, k)))
    known = both(ident)
    if (known | came) & set(now) != known:
        core.write_json_atomic(_state(ident, "both.json"), sorted((known | came) & set(now)))


def _to_own(own, rel, rows, when, records):
    """Write the lines `rows` of the team's file `rel` to the user's own notes: to memory.md, or to the own page of that
    name (`when`: the first line of a new one, unless `rows` has one), with their `records`. A line that is there is left
    as it is; a code block is written whole, unless it is there whole."""
    placed = []  # (file, line, the line's key in the team's wiki)

    def to_page(name, pieces, when):
        cur = wiki.read(own, name)
        if cur["text"] is None and wiki.WHEN.match(pieces[0][0].strip()):
            when = pieces[0][0]
        head = (cur["text"] or when or wiki.default_when(name)).rstrip("\n")
        have = set(prov.norm(l) for l in head.split("\n"))
        blocks, add = set(teamfacts._pieces(rel, head.split("\n"))), []
        for p in pieces:
            if p in blocks if len(p) > 1 else prov.norm(p[0]) in have:
                continue
            # a page has one `when:` line, the first: another one stands there as a note
            add += ["- " + p[0].strip()] if wiki.WHEN.match(p[0].strip()) else p
        try:
            if add or cur["text"] is None:
                wiki.write(own, name, "\n".join([head] + add) + "\n", cur["base"], "team", "lines that are not shared",
                           dup_ok=True)
        except wiki.WikiError:  # the page is full
            return False
        placed.extend(("pages/" + name, l, prov.key(rel, l)) for p in pieces for l in p)
        return True

    pieces = teamfacts._pieces(rel, rows)
    if rel != "memory.md" and to_page(rel[6:], pieces, when):
        pieces = []
    for p in [p for p in pieces if len(p) > 1]:  # memory.md, which has no cap, holds single lines: another page
        names = ("%s-%d.md" % (rel[6:-3][:36], n) for n in range(2, 10))
        if any(to_page(n, [p], when) for n in names):
            pieces.remove(p)
    for l in teamfacts._lines(pieces):
        text = prov.norm(l)
        try:
            wiki.memory_add(own, "memory", text, "team", dup_ok=True)
            placed.append(("memory.md", teamfacts._bullet(text), prov.key(rel, l)))
        except wiki.WikiError:
            pass  # refused there too: held.json has it

    def go(meta):
        for to, line, k in placed:
            if isinstance(records.get(k), dict):
                meta["lines"].setdefault(prov.key(to, line), dict(records[k], text=prov.norm(line)[:prov.MAX_TEXT]))
    wiki.meta_update(own, go)


def _with_blanks(rows, text):
    """The lines `rows`, which were held of the page `text`, with the blank lines of its code blocks."""
    full = dict((tuple(l for l in unit if l.strip()), unit) for _, unit in teamfacts._units(text.split("\n")) if len(unit) > 1)
    return teamfacts._lines(full.get(p, p) for p in teamfacts._pieces("", rows))


def _write_wiki(folder, facts):
    """Make the team's wiki `folder` hold `facts`, writing only what differs. Its other files (.roots, log.md) stay."""
    there = os.path.join(folder, "pages")
    os.makedirs(there, exist_ok=True)
    for name in sorted(os.listdir(there)):
        if teamfacts._page_name(name) and name not in facts["pages"]:
            os.remove(os.path.join(there, name))
    texts = dict(("pages/" + n, text) for n, text in facts["pages"].items())
    texts["memory.md"] = "".join(teamfacts._bullet(e) + "\n" for e in facts["memory"])
    for rel, text in sorted(texts.items()):
        path = os.path.join(folder, *rel.split("/"))
        if not os.path.exists(path) or files.read_text(path, errors="replace") != text:
            wiki._write(path, text)
    lines = teamfacts._keys(facts)
    wiki.meta_update(folder, lambda meta: meta.update(lines=dict(
        (k, dict(r, text=prov.norm(lines[k])[:prov.MAX_TEXT])) for k, r in facts["lines"].items())))
    if core.read_json(os.path.join(folder, "forgotten.json"), None) != facts["forgotten"]:
        core.write_json_atomic(os.path.join(folder, "forgotten.json"), facts["forgotten"])
    wiki.rebuild_index(folder)


def _read_base(ident):
    """base.json: {"commit", "facts"} what the team's wiki was last level with, "log" learned.log's size then, and what an
    unfinished sync left open (see _settled): "incoming" {"commit", "facts"}, the team's facts it was writing here, or
    "pending", those of a push whose outcome is not known. None before the first sync."""
    path = _state(ident, "base.json")
    if not os.path.exists(path):
        return None
    base = core.user_json(path)
    ok = all(isinstance(x, dict) and isinstance(x.get("facts"), dict) and
             all(type(x["facts"].get(k)) is type(v) for k, v in teamfacts._empty().items())
             for x in (base, base.get("pending") or base, base.get("incoming") or base))
    if not ok:  # without it, what others removed cannot be told from what was added here, and would go back to them
        raise teamgit.TeamError("%s is damaged: nothing was received or sent. Leave the team (`claudentity team leave`) and "
                                "join it again" % prov.fwd(path))
    return base


def _write_base(ident, commit, facts, **more):
    import learnlog
    base = {"commit": commit, "facts": facts, "log": learnlog.learned_size()}
    core.write_json_atomic(_state(ident, "base.json"), dict(base, **more))


def _settled(ident, remote, base):
    """(`base`, what base.json says, with what an unfinished sync left open decided, the keys of lines only that push may
    have sent). A push that arrived: what it held is no change of this machine any more. One that did not: nothing was sent.
    When nobody can tell, as the branch was made anew since: its lines may have been there and been taken out, so they do
    not go again by themselves."""
    came, pending = base.get("incoming"), base.get("pending")
    if pending and remote.facts_commit():
        if remote.holds(pending["commit"]):
            return dict(base, **pending), set()
        if not (base.get("commit") and remote.holds(base["commit"])):
            came = pending
    if not came:
        return base, set()
    with core.locked(timeout=RECORDS_WAIT):
        facts = teamfacts._level(base["facts"], teamfacts.load(_state(ident, "wiki"), base["facts"]), came["facts"])
    return dict(base, facts=facts), set(teamfacts._keys(came["facts"])) - set(teamfacts._keys(base["facts"])) if came is pending else set()


def _slug_at(root):
    """The slug of the checkout at `root` (its origin's), or None."""
    try:
        p = teamgit._run(["-C", root, "config", "--get", "remote.origin.url"], teamgit._env())
        return teamgit.slug(p.stdout.decode("utf-8", "replace")) if p.returncode == 0 else None
    except teamgit.TeamError:
        return None


def _checkout(cwd, link):
    """{slug: checkout} of the checkout holding `cwd` when its pointer names the team, else {}."""
    there = teamgit.pointer(cwd) if cwd else None
    if not teamgit.names_team(there, link):
        return {}
    root = prov.git_info(cwd)["main_root"]
    return {_slug_at(root) or teamgit.slug(there["url"]): root}


def _outgoing(facts, base, author, roots):
    """`facts` as teammates get them: the records this machine wrote become team records, `by` the author. `roots` gets
    {slug: checkout} of their repositories: the records do not say any more where those are here."""
    lines, slugs = teamfacts._keys(facts), {}
    out = dict(facts, lines={})
    for k, rec in facts["lines"].items():
        if rec.get("session") or not rec.get("by") and k not in base["lines"]:
            repo = rec.get("repo") if isinstance(rec.get("repo"), dict) else {}
            root = repo.get("main_root") or repo.get("root")
            if isinstance(root, str) and root not in slugs:
                slugs[root] = _slug_at(root) if os.path.isdir(root) else None
                if slugs[root]:
                    roots[slugs[root]] = prov.fwd(root)
            rec = prov.team_record(rec, author, slugs.get(root))
        rec = teamfacts._clean_record(rec, prov.norm(lines[k]))  # the form it comes back in
        if rec is not None:
            out["lines"][k] = rec
    return out


def whole(ident):
    """Whether all files of the team's wiki here are there, so that one may be changed: a sync reads a file that a
    session made anew as one from which all else was taken out."""
    folder = _state(ident, "wiki")
    return os.path.isfile(os.path.join(folder, "memory.md")) and os.path.isdir(os.path.join(folder, "pages"))
