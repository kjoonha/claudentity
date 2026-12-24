"""The curator, the only writer of the wiki from the queue (`claudentity learn apply`): each item is placed, checked and written,
with its provenance, undo record, learned.log row and journal lines."""
import difflib
import io
import json
import os
import re
import time

import basic
import core
import files
import journals
import learnbase
import learnlog
import lookup
import prov
import transcripts
import undolog
from learnbase import BULLET, NL, SHARED, TEAM

MATCH_RATIO = 0.6  # a new identity's soul line this close to an existing identity's is that identity
_changed = {}  # {identity: the folder its session worked in} of the teams' wikis the curator changed in this process


def teams_changed():
    """[(identity, folder)] of the teams' wikis changed since the last call: their syncs are the caller's to start."""
    out = sorted(_changed.items())
    _changed.clear()
    return out


def sync_teams():
    """Sync the teams' wikis that the curator changed. For a caller in the background that holds no lock."""
    for name, cwd in teams_changed():
        import team  # only for a linked identity
        team.sync(name, cwd)


def norm_name(name):
    """An identity name without case and separators: Web_Backend, web backend and web-backend are one."""
    return re.sub(r"[-_\s]+", "-", str(name).strip().lower()).strip("-")


def match_identity(ids, new):
    """The existing identity (of `ids`, core.identities()) a proposed new one is, by name (case and separators aside) or
    by how close the soul lines are."""
    name = norm_name(new.get("name") or "")
    about = " ".join(str(new.get("about") or "").lower().split())
    best, best_ratio = None, 0.0
    for existing in sorted(ids):
        if norm_name(existing) == name:
            return existing
        soul = (core.wiki.soul_about(core.identity_wiki_path(existing)) or "").lower()
        ratio = difflib.SequenceMatcher(None, about, soul).ratio() if about and soul else 0.0
        if ratio >= MATCH_RATIO and ratio > best_ratio:
            best, best_ratio = existing, ratio
    return best


def create_identity(ids, new):
    """`identity add` for the curator (the records lock is held by the caller): the identity's name (added to `ids`),
    or None."""
    name, about = norm_name(new.get("name") or "")[:24].strip("-"), str(new.get("about") or "")
    problem = core.identity_name_problem(name) or core.about_problem(about)
    if problem or os.path.exists(core.identity_wiki_path(name)):
        learnbase.note("dropped a new identity %r: %s" % (name, problem or "it exists"))
        return None
    try:
        core.wiki.scan(about)  # before the folder is made: a refused soul leaves nothing behind
        ids[name] = core.new_identity(name)
        core.wiki.write_soul(core.identity_wiki_path(name), name, about)
    except core.wiki.WikiError as e:
        learnbase.note("dropped a new identity %r: %s" % (name, e))
        return None
    return name


def choose_identity(ids, entry):
    """The name of the identity an extraction's items belong to (reuse first), or None. A bound session's extraction
    names its identity's id: the identity it was bound to when it was read, whatever it is bound to now."""
    want = entry.get("identity")
    if want and want in ids.values():
        return core.identity_name(want, ids)
    if isinstance(want, str) and core.ID.match(want) and want not in ids:
        return None  # the id of an identity removed since: its learning goes nowhere else
    srec = basic.read_session(entry.get("session")) or {}
    bound = core.identity_name(srec.get("identity"), ids)
    if srec.get("identity") and not bound:
        return None  # its identity was removed meanwhile: dropped, never a near-duplicate new identity
    identity = None
    if bound:
        identity = bound  # the session's own identity, whatever the model named
    elif isinstance(want, str) and want.strip():
        identity = next((n for n in sorted(ids) if norm_name(n) == norm_name(want)), None)
    elif isinstance(want, dict) and isinstance(want.get("new"), dict):
        identity = match_identity(ids, want["new"]) if ids else None
        if identity is None:
            identity = create_identity(ids, want["new"])
    if identity and not bound and entry.get("session") and not srec.get("unbound"):  # `be --none`: the user's, kept
        basic.bind_session(entry["session"], ids[identity])
    return identity


def slug_page(text):
    """A page name for a topic: the first words of its text."""
    body = text.split("\n", 1)[-1] if text.startswith("when:") else text
    name = core.slug(" ".join(body.split()[:4]), 36)
    return (name if name != "x" else "notes") + ".md"


def _whole_line(page_text, replaces, text):
    """(line, new line) when `replaces` is a part of exactly one page line and `text` is that line's new
    form as a whole (as long as the line minus the part, or holding the words around the part): the line
    and `text` with the line's bullet when it has none. Else None: the part is swapped in place."""
    hits = [l for l in page_text.splitlines()[1:] if replaces in l]
    if len(hits) != 1 or page_text.count(hits[0]) != 1 or hits[0].strip() == replaces.strip():
        return None
    line = hits[0]
    body = BULLET.sub("", line)
    at = body.find(replaces)
    if at < 0:
        return None  # the part holds the bullet: the in-place swap handles it
    around = [p.strip() for p in (body[:at], body[at + len(replaces):]) if p.strip()]
    rest = len(body) - len(replaces)
    if not (len(text) >= rest or (around and all(p in text for p in around))):
        return None
    mark = BULLET.match(line)
    return line, text if BULLET.match(text) or not mark else mark.group(0) + text


def put_page(folder, page, text, replaces=None, out=None):
    """Write `text` to a page: a new page, the lines appended to the one there, or `replaces` swapped.
    `out` (a dict) gets `_summary`: the one line learned.log shows for it."""
    w = core.wiki
    out = {} if out is None else out
    page = page if page.endswith(".md") else page + ".md"
    cur = w.read(folder, page)
    if cur["text"] and replaces:
        whole = _whole_line(cur["text"], replaces, text)
        if whole:  # `replaces` was a fragment and `text` the whole new line: the line is replaced, not nested
            line, new = whole
            out["_summary"] = "page %s: %s (changed)" % (page, learnbase.short(new))
            out["_line"] = BULLET.sub("", new).strip()
            return w.patch(folder, page, line, new, "learn", note="learned")
        at = cur["text"].find(replaces)
        mark = BULLET.match(text)
        before = cur["text"][cur["text"].rfind(NL, 0, at) + 1:at] if at >= 0 else ""
        if mark and before.strip() and not BULLET.sub("", before + "x").strip("x"):
            text = text[mark.end():]  # the matched piece sits after the line's own bullet
        out["_summary"] = "page %s: %s (changed)" % (page, learnbase.short(text))
        out["_line"] = BULLET.sub("", text).strip()
        return w.patch(folder, page, replaces, text, "learn", note="learned")
    if cur["text"]:  # the page has its `when:` line; only the new facts go in
        lines = text.splitlines()
        added = lines[1:] if lines and lines[0].startswith("when:") else lines
        add = NL.join(added)
        first = next((l for l in added if l.strip()), "")
        out["_summary"] = "page %s: %s (+%d lines)" % (page, learnbase.short(first), len([l for l in added if l.strip()]))
        out["_line"] = BULLET.sub("", first).strip()
        return w.write(folder, page, cur["text"].rstrip(NL) + NL + add.strip(NL) + NL, cur["base"],
                       "learn", "learned")
    if not text.startswith("when:"):
        text = w.default_when(page) + NL + text
    rows = text.splitlines()
    out["_line"] = next((BULLET.sub("", l).strip() for l in rows[1:] if l.strip()), "")
    out["_summary"] = "page %s: %s (%d lines)" % (page, learnbase.short(rows[0][5:] if rows[0].startswith("when:") else rows[0]),
                                                      len([l for l in rows[1:] if l.strip()]))
    return w.write(folder, page, text.rstrip(NL) + NL, "new", "learn", "learned")


# removals one extraction may make: a model that turns on the wiki takes out a few lines, never the lot
MAX_REMOVALS = 3


def session_folder(meta):
    """The folder a conversation worked in, by its meta; None when it was in more than one checkout, or when its folders
    are not all known: `cwds` is there only for a session of a linked identity, the one whose prompt asks for a scope."""
    cwds, roots = meta.get("cwds"), set()
    if not isinstance(cwds, list) or not cwds:
        return None
    for cwd in cwds + [meta.get("cwd")]:
        info = prov.git_info(cwd) if isinstance(cwd, str) and os.path.isdir(cwd) else None
        roots.add(info["root"] if info else None)
    return meta["cwd"] if len(roots) == 1 and None not in roots else None


def page_file(item):
    """The file name of the page an item names; "" when it names none."""
    page = str(item.get("page") or "")
    return page if not page or page.endswith(".md") else page + ".md"


def names_line(folder, item, piece):
    """Whether the `replaces` or `remove` text `piece` of an item names a line of the wiki `folder`: 2 when it is all of
    one, 1 when it is a part, 0 when it is in none."""
    flat, w = " ".join(piece.split()), core.wiki
    if not folder or not flat:
        return 0
    if item["target"] == "memory":
        entries = [" ".join(e.split()) for e in w.memory_entries(folder)]
        return 2 if flat in entries else int(any(flat in e for e in entries))
    text = w.read(folder, page_file(item))["text"] or "" if item.get("page") else ""
    marks = [lookup.page_line_holds(l, flat) for l in text.splitlines()[1:]]
    return 2 if any(equal for _, equal in marks) else int(any(holds for holds, _ in marks) or piece in text)


def reworded(folder, item, piece, text):
    """The whole line that the line of `folder` which `piece` names would become with `text` in its place."""
    if item["target"] == "memory":
        return fragment_text(core.wiki, folder, "memory", piece, text)
    body = core.wiki.read(folder, page_file(item))["text"] or ""
    hits = [l for l in body.splitlines()[1:] if piece in l]
    if len(hits) != 1:
        return text
    whole = _whole_line(body, piece, text)
    if whole:
        return whole[1]
    mark = BULLET.match(hits[0])
    bare = BULLET.sub("", hits[0])
    return (mark.group(0) if mark else "") + bare.replace(piece, BULLET.sub("", text), 1) if piece in bare else text


def not_in_team(folder, item, text):
    """`text` without the lines that the team's wiki `folder` has already, "" when nothing is left to write: only the same
    words count, as one that is merely close may say what differs on this machine."""
    import teamfacts
    known = dict((rel, set(prov.norm(l) for l in body.splitlines())) for rel, body in prov.texts(folder).items()
                 if rel == "memory.md" or rel.startswith("pages/"))
    everything = set().union(*known.values())
    if item["target"] == "memory":
        return "" if prov.norm(text) in everything else text
    rel = "pages/" + page_file(item)
    there = set(teamfacts.pieces(rel, core.wiki.read(folder, page_file(item))["text"]))
    when = core.wiki.WHEN.match
    rows = [p for p in teamfacts.pieces(rel, text) if not (
        p in there if len(p) > 1 else prov.norm(p[0]) in known.get(rel, ()) and not when(p[0].strip()))]
    lines = [l for p in rows for l in p]
    new = [l for p in rows for l in p if l.strip() and not when(l.strip()) and (
        len(p) > 1 or prov.norm(l) not in everything)]
    return NL.join(lines) if new else ""


def route(identity, item, cwd):
    """Where an item of an extraction goes: (the wiki folder, the item as it goes there, why it is kept from the team).
    Every item passes here: only what comes back with the team's folder is written there. `cwd`: the folder the session
    worked in (session_folder). Folder None: nothing is written, as the team has it already (no reason), or as it would
    take out a line of the team's. The reasons: "me", "folder", a kind of share.check, or "review"."""
    target = item.get("target")
    own = undolog.wiki_folder(identity, target)
    link = core.team_link(identity) if identity and target in ("memory", "page") else None
    if not link:
        return own, item, None
    import share  # only for a linked identity
    import team
    import teamstate
    here = team.eligible(link, cwd)  # first: it drops the roots that are merged
    item, there = dict(item), core.team_wiki(identity)
    text = str(item.get("text") or "").strip()
    removing = not text and bool(item.get("remove"))
    if target == "memory":
        text = " ".join(text.split())
    elif not removing:
        item["page"] = page_file({"page": item.get("page") or slug_page(text)})
        core.wiki.check_name(item["page"])
    piece = str(item["remove"]) if removing else item["replaces"] if isinstance(item.get("replaces"), str) else ""
    mine, theirs = names_line(own, item, piece), names_line(there, item, piece)
    if mine and mine >= theirs or removing and not theirs:
        return own, item, None  # a removal that names no line fails there, as ever
    if theirs and not removing:
        text = reworded(there, item, piece, text)
    ident = core.identities()[identity]
    if item.get("scope") != "team":
        why = "me"
    elif not here:
        why = "folder"
    else:
        found = None if removing else share.check(text)
        if target == "page" and not removing and not found:
            if not there or not os.path.isfile(core.wiki.page_path(there, item["page"])):
                found = share.check_name(item["page"][:-3])  # a new page's name goes out too
            else:
                found = share.check_after(core.wiki.read_text(core.wiki.page_path(there, item["page"])), text)
        why = found[0] if found else None if link.get("auto") is True and there and teamstate.whole(ident) else "review"
    if not why:
        return there, item, None
    if removing:
        return None, item, why
    item.pop("replaces", None)  # an own note changes no line of the team's
    left = not_in_team(there, item, text) if there else text
    return (own, dict(item, text=left), why) if left or not text else (None, dict(item, text=text), None)


def offer_rule(identity, ident, item, cwd, session):
    """A rule the user spoke in a session holds for them at once, in their own rules.md; when it is the team's too and
    may be shared, it waits here for the next sync to propose it. Whether it does. `cwd`: as in route."""
    link, text = core.team_link(identity), " ".join(str(item.get("text") or "").split())
    if not link or item.get("scope") != "team" or text in core.wiki.memory_entries(core.team_wiki(identity), "rules"):
        return False
    import share  # only for a linked identity
    import team
    import teamcmd
    found = share.check(text)
    why = "folder" if not team.eligible(link, cwd) else found[0] if found else None if link.get("auto") is True else "review"
    if why:
        hold_item(ident, dict(item, text=text), why)
        return False
    return teamcmd.want(ident, "add", text, session)


def rule_change(identity, ident, item, cwd, session):
    """A spoken removal or change (`replaces`) of a rule that is the team's, not the user's own: the removal is proposed by
    the next sync, and the team's rule holds until it is merged. None when the item names no rule of the team's, or an own
    one at least as well: it goes on as ever. Else what became of it: "queued", "known" (proposed before), "review" (the
    team's link says the user decides: `rules remove --team` proposes it), or why it is left alone. `cwd`: as in route."""
    link = core.team_link(identity)
    piece = " ".join(str(item.get("replaces") if item.get("text") else item.get("remove") or "").split())
    if not link or not piece:
        return None
    w = core.wiki

    def level(rows):
        return 2 if piece in rows else int(any(piece in e for e in rows))
    theirs = [" ".join(e.split()) for e in w.memory_entries(core.team_wiki(identity), "rules")]
    hits = [e for e in theirs if e == piece] or [e for e in theirs if piece in e]
    if not hits or level([" ".join(e.split()) for e in w.memory_entries(core.identity_wiki_path(identity), "rules")]) >= level(theirs):
        return None
    import team  # only for a linked identity
    import teamcmd
    why = "me" if item.get("scope") != "team" else "folder" if not team.eligible(link, cwd) else \
        "more than one rule of the team holds it" if len(hits) > 1 else None
    if why:
        learnbase.note("left alone, a rule of the team's (%s): %s" % (why, json.dumps(item, ensure_ascii=False)[:200]))
        return why
    if link.get("auto") is not True:
        teamcmd.want(ident, "remove", hits[0], session, state="review")
        return "review"
    return "queued" if teamcmd.want(ident, "remove", hits[0], session) else "known"


def hold_item(ident, item, why):
    """Note in the team's held.json that the lines of `item` stayed on this machine. Not written, they are in the own
    notes all the same: route decides, not the list."""
    import teamstate
    text = str(item.get("text") or "")
    for l in text.splitlines() if item["target"] == "page" else [text]:
        if l.strip():
            learnbase.aside(undolog.HELD, teamstate.hold, ident, learnlog.item_rel(item), l, why)


def tracked(folder, info, fn, out=None):
    """`fn()` changes the wiki folder; the provenance records follow the lines it added and removed
    (`info` None: lines gone lose theirs, new ones get none). `out` gets `_key`: the first line added, and
    `_gone`: the keys of the lines it took out (a replaced entry's)."""
    before = prov.texts(folder)
    try:
        return fn()
    finally:
        try:  # a sidecar that cannot be updated neither replaces the markdown's own outcome nor skips the undo record
            got = prov.sync_all(folder, before, prov.texts(folder), info)
            if out is not None and got["added"]:
                out["_key"] = got["added"][0]
            if got["added"]:
                gone = learnlog.unforget(prov.key_tag(k) for k in got["added"])
                if out is not None and gone:
                    out["_unforgot"] = gone
            if out is not None and got["removed"]:
                out["_gone"] = sorted(got["removed"])
        except Exception as e:  # noqa: BLE001
            learnbase.note("provenance not updated for %s: %s" % (folder, e))


def remove_item(folder, item, out=None):
    """Take out the one memory entry, or page line, that `remove` names. Returns the text taken out; `out` gets
    `_gone`, the keys of the records it took out (see tracked)."""
    return tracked(folder, None, lambda: _remove_item(folder, item), out)


def _remove_item(folder, item):
    w = core.wiki
    target, piece = item.get("target"), " ".join(str(item.get("remove") or "").split())
    if not piece:
        raise w.WikiError("a removal with an empty `remove`")
    if target != "page":
        gone = w.entry_holding(folder, target, piece)
        w.memory_remove(folder, target, piece, "learn")
        return gone
    page = str(item.get("page") or "")
    page = page if page.endswith(".md") else page + ".md"
    cur = w.read(folder, page)
    if not cur["text"]:
        raise w.WikiError("no page %s" % page)
    lines = cur["text"].splitlines()
    marks = [(i,) + lookup.page_line_holds(l, piece) for i, l in enumerate(lines) if i > 0]
    hits, exact = [i for i, holds, _ in marks if holds], [i for i, _, whole in marks if whole]
    hits = exact if len(hits) > 1 and len(exact) == 1 else hits
    if len(hits) != 1:
        raise w.WikiError("`remove` stands on %d lines of %s: it names one line" % (len(hits), page))
    gone = lines[hits[0]].strip()
    rest = lines[:hits[0]] + lines[hits[0] + 1:]
    if not any(l.strip() for l in rest[1:]):  # only the `when:` line is left: the page goes
        w.archive(folder, page, "its last line was removed", "learn")
    else:
        w.write(folder, page, NL.join(rest).rstrip(NL) + NL, cur["base"], "learn", "removed: " + gone)
    return gone.lstrip("-* ").strip()


def swap_part(entry, part, text):
    """`text` is the new wording of `part`, a strict piece of `entry` that is much longer than `text`
    (a model sent the fragment, not the whole entry): the entry with the piece swapped, else `text`."""
    flat, want = " ".join(entry.split()), " ".join(part.split())
    if want and want != flat and want in flat and len(text) * 2 < len(flat):
        return flat.replace(want, text, 1)
    return text


def fragment_text(w, folder, target, replaces, text):
    """The entry `memory_patch` writes: `text`, unless `replaces` is a piece of one entry and `text` only its new wording."""
    try:
        entry = w.entry_holding(folder, target, replaces)
    except w.WikiError:
        return text
    return swap_part(entry, replaces, text)


ITEM_TARGETS = ("memory", "rules", "user", "page")


def apply_item(identity, item, out=None, info=None, folder=None):
    """One item into the wiki, or into the wiki `folder` (the one `route` gave). Returns the target written, or None when
    it was said already.
    `out` (a dict claudentity owns) gets `_summary` for a page: the line learned.log shows for it, `_key`
    of the line's record, and `_rules_full` when a rule went to memory.md because rules.md is full.
    `info` is what the records say (prov.record)."""
    folder = folder or undolog.wiki_folder(identity, item.get("target"))
    newer = said_later(folder, item, (info or {}).get("said"))
    if newer:
        raise core.wiki.WikiError("it was said before the line it would replace (%s, said %s): the newer line stays"
                                  % (newer[0][:80], newer[1]))
    return tracked(folder, info, lambda: _apply_item(folder, item, out), out)


def said_later(folder, item, said):
    """(line, when) when `item` replaces a line that was said after `said` (a session read late must not undo
    what a later one said), else None. A line's time is its record's `said`, else when claudentity learned it."""
    replaces = item.get("replaces") if isinstance(item.get("replaces"), str) else None
    if not said or not replaces:
        return None
    w = core.wiki
    target = item.get("target")
    try:
        if target == "page":
            page = str(item.get("page") or "")
            page = page if not page or page.endswith(".md") else page + ".md"  # the name put_page writes
            text = w.read_text(w.page_path(folder, page)) or "" if page else ""
            hits = [l for l in text.splitlines()[1:] if replaces in l]
            if len(hits) != 1:
                return None
            rel, line = "pages/" + page, hits[0]
        else:
            rel, line = target + ".md", w.entry_holding(folder, target, replaces)
    except w.WikiError:
        return None
    rec = prov.lines(folder).get(prov.key(rel, line)) or {}
    when = str(rec.get("said") or rec.get("learned") or "")
    return (line, when) if when and when > said else None


def _apply_item(folder, item, out=None):
    w = core.wiki
    target = item.get("target")
    text = str(item.get("text") or "").strip()
    if target != "page":
        text = " ".join(text.split())
    if target not in ITEM_TARGETS or not text:
        raise w.WikiError("an item with target %r and text %r" % (target, text[:40]))
    replaces = item.get("replaces") if isinstance(item.get("replaces"), str) and item.get("replaces") else None
    try:
        if target == "page":
            put_page(folder, str(item.get("page") or slug_page(text)), text, replaces, out)
            return target
        if replaces:
            try:
                r = w.memory_patch(folder, target, replaces, fragment_text(w, folder, target, replaces, text), "learn")
            except w.WikiError as e:
                if e.kind != "no_match":
                    raise
                r = w.memory_add(folder, target, text, "learn")
        else:
            r = w.memory_add(folder, target, text, "learn")
        return None if r.get("duplicate") else target
    except w.WikiError as e:
        if e.kind == "dup":
            return None
        if e.kind == "memory_cap" and target == "rules":  # rules.md is the user's to tidy: the rule is kept as a fact
            r = w.memory_add(folder, "memory", text, "learn")
            if out is not None:
                out["_rules_full"] = True
            return None if r.get("duplicate") else "memory"
        if e.kind == "memory_cap":  # user.md full: the topic gets a page instead
            put_page(folder, slug_page(text),
                     "when: notes on %s" % " ".join(text.split()[:4]) + NL + "- " + text, None, out)
            return "page"
        raise


EVIDENCE = prov.EVIDENCE[:2]  # what an item may claim: the user said it, or the session observed it


def item_info(entry, item, repo):
    """What the records of one item say: the entry's session and meta, and the item's own evidence, files and
    commands (a value of the wrong type is dropped). A user item gets no files: it is a preference."""
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    info = {"source": "extract", "session": entry.get("session"), "cwd": meta.get("cwd"), "repo": repo,
            "paths": meta.get("paths") if isinstance(meta.get("paths"), list) else [],
            "evidence": item.get("evidence") if item.get("evidence") in EVIDENCE else "unknown",
            "files": item.get("files") if isinstance(item.get("files"), list) else [],
            "commands": item.get("commands") if isinstance(item.get("commands"), list) else [],
            "anchor": item.get("target") != "user"}
    if transcripts.said_stamp(meta.get("said")):
        info["said"] = meta["said"]
    return info


def lines_now(folders):
    return dict((f, dict(prov.lines(f))) for f in folders)


def team_signer(entry):
    """The git user name that goes on the team's forgotten list with what this extraction removes there, or None when it
    removes nothing of a team's. Before the records lock: it runs git."""
    items = [i for i in entry.get("items") or [] if isinstance(i, dict) and i.get("remove") and i.get("scope") == "team"]
    name = core.identity_name(entry.get("identity")) if items else None
    if not name or not core.team_wiki(name):
        return None
    import teamgit  # only for a linked identity
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    return teamgit.user_name(session_folder(meta) or ".")


def take_away(folder, item, extra, there, ident, by, said):
    """Take the line a `remove` item names out of the wiki `folder` (`there`: the team's), its journal lines with it, and put
    it on the forgotten list. Returns (the line, forget_links' {"journal", "forgot"}); extra["_gone"] gets its keys. `said`:
    the stamp of the session's newest message; `by`: the name for the team's list."""
    if item.get("target") not in ITEM_TARGETS:
        raise core.wiki.WikiError("a removal with target %r" % item.get("target"))
    newer = said_later(folder, dict(item, replaces=item["remove"]), said)
    if newer:
        raise core.wiki.WikiError("it was said before the line it would remove (%s, said %s)" % (newer[0][:80], newer[1]))
    gone, rel = remove_item(folder, item, extra), learnlog.item_rel(item)
    if not (isinstance(gone, str) and gone.strip()):
        return gone, {"journal": [], "forgot": []}
    if folder == there:
        extra["_gone"] = extra.get("_gone") or [prov.key(rel, gone)]
        took = learnlog.forget_links(ident, learnbase.team_owner(ident), rel, gone, extra["_gone"])
        took["forgot"][0][1].update(tag=prov.key_tag(extra["_gone"][0]), by=by)
        learnlog.set_forgotten([(owner, f, True) for owner, f in took["forgot"]])
    else:
        took = learnlog.forget_links(ident, learnbase.wiki_owner(ident, folder), rel, gone, extra.get("_gone"),
                                     when=said if transcripts.said_stamp(said) else None)
    return gone, took


def learned_row(session, owner, target, item, extra, team, gone=None):
    """The learned.log row of an item that was written, or (`gone`: the line) removed. `owner`: the identity's id, as its rows
    stay its own under any name, or SHARED; `team`: whether the wiki is the team's."""
    row = {"time": core.wiki.stamp(), "identity": owner, "session": session, "target": target,
           "text": " ".join(str(item.get("text") or "").split())}
    if team:
        row["wiki"] = TEAM
    if extra.get("_summary"):  # a page: one line, not its flattened body
        row["text"] = extra["_summary"]
    if extra.get("_line"):  # what `claudentity forget` matches
        row["forget"] = extra["_line"]
    if extra.get("_key"):  # the line's record in the wiki's .meta.json (`claudentity why`)
        row["key"] = extra["_key"]
    if extra.get("_gone"):  # the lines it replaced or removed leave the learned lists
        row["replaces"] = extra["_gone"]
    if gone is not None:  # the text says it, for the learned line and the sessions that show only text
        row.update(action="remove", text="removed: " + " ".join(gone.split()))
    return row


def records_changed(lines_before):
    """{wiki folder: {"added", "removed"}} of the line records that changed since `lines_before` (lines_now), for undo."""
    out = {}
    for folder in lines_before:
        try:
            prov.prune_folder(folder)  # records of lines a person edited or removed by hand
            added, removed = prov.diff_lines(lines_before[folder], prov.lines(folder))
        except (IOError, OSError, ValueError) as e:
            learnbase.note("provenance of %s not updated: %s" % (folder, e))
            continue
        if added or removed:
            out[folder] = {"added": added, "removed": removed}
    return out


def tell_learned(session, identity, created, facts, rules_full):
    """The learned line's notice to `session`: that rules.md is full; else, once, a new identity or the session's first fact."""
    if not (session and basic.read_session(session)):
        return
    if rules_full:
        learnbase.set_notice(session, "rules.md of %s is full (%d characters): a new rule was kept in memory.md. "
                                      "Tidy the rules with /claudentity:memory rules" % (
                                          identity or "the shared wiki", core.wiki.RULES_CHARS))
    elif identity and created:
        learnbase.set_notice(session, "new identity %s: %s"
                             % (identity, core.wiki.soul_about(core.identity_wiki_path(identity)) or ""))
    elif identity and facts and not os.path.exists(learnbase.notice_path(session, "noticed")):
        learnbase.set_notice(session, facts[0])


def apply_entry(entry):
    """The curator's work on one queue file (`entry`): its items into the wikis, with their provenance, undo record,
    learned.log rows and journal lines, all under the records lock."""
    by = learnbase.aside("the name for the team's forgotten list", team_signer, entry)
    with core.locked():
        ids = core.identities(strict=True)  # two folders with one id: the queue file waits until one is fixed
        known = set(ids)
        identity = choose_identity(ids, entry)  # its name: the folder cannot move while the records lock is held
        ident = ids[identity] if identity else None
        before, facts = undolog.snapshot(identity), []
        folders = ([core.identity_wiki_path(identity)] if identity else []) + [core.shared_wiki()]
        lines_before = lines_now(folders)
        own_before = undolog.own_texts(identity)
        there = core.team_wiki(identity) if identity else None  # its change is recorded line by line, not by `folders`
        team_before = (prov.texts(there), core.wiki.load_meta(there)["lines"]) if there else None
        meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
        repo = prov.git_info(meta["cwd"]) if isinstance(meta.get("cwd"), str) and meta["cwd"] else None
        cwd = session_folder(meta) if there else None
        agent = (basic.read_session(entry.get("session")) or {}).get("agent")
        removals, rules_full = 0, False
        since, gone_labels = learnlog.forgotten_since(ident, meta), set()
        labels, links = {}, {"journal": [], "forgot": [], "unforgot": []}  # the answer's own tags; what it took
        for item in entry.get("items") or []:
            if not isinstance(item, dict):
                continue
            item.pop("_summary", None)  # the log line is claudentity's: a model's own is never used
            if item.get("remove") and item.get("text") and not item.get("replaces"):
                item["replaces"] = item["remove"]  # remove + text: the text takes the removed line's place
            removing = bool(item.get("remove")) and not item.get("text")
            if removing:
                removals += 1
                if removals > MAX_REMOVALS:
                    learnbase.note("dropped, over %d removals in one extraction: %s"
                                   % (MAX_REMOVALS, json.dumps(item, ensure_ascii=False)[:200]))
                    continue
            if item.get("target") == "rules" and item.get("evidence") != "user":
                item["target"] = "memory"  # only what the user said binds every session; the rest is a fact
            if agent and item.get("target") == "user":
                learnbase.note("dropped, a user fact from an agent's transcript: %s"
                               % json.dumps(item, ensure_ascii=False)[:200])
                continue
            who = SHARED if item.get("target") == "user" else identity  # SHARED is "shared" too
            if not identity and item.get("target") != "user":
                learnbase.note("dropped, no identity for session %s: %s" % (entry.get("session"), json.dumps(item, ensure_ascii=False)[:200]))
                continue
            if not removing:
                item, lost = learnlog.without_forgotten(item, since)
                if lost:
                    learnbase.note("dropped, forgotten after it was said: %s" % json.dumps(lost, ensure_ascii=False)[:200])
                if item:  # what it brings back by name is taught again, for the journal too
                    since["tags"] -= set(learnlog.unforget_tags(item.get("unforgets")))
                else:
                    gone_labels.update(t for t in [lost.get("tag")] if isinstance(t, str))
                    continue
            extra, why = {}, None
            if there and who != SHARED and item.get("target") == "rules" and (removing or isinstance(item.get("replaces"), str)):
                took = learnbase.aside("proposing a change of the team's rules", rule_change, identity, ident, item, cwd, entry.get("session"))
                if took == "queued":
                    _changed[identity] = cwd
                if took and removing:
                    continue
                if took:  # the new rule is the user's at once, and offered to the team as any other
                    item = dict(item)
                    item.pop("replaces")
            try:
                folder, item, why = route(identity, item, cwd)
                if folder is None:
                    if removing:
                        learnbase.note("left alone, a line of the team's (%s): %s"
                                       % (why, json.dumps(item, ensure_ascii=False)[:200]))
                    elif isinstance(item.get("tag"), str) and held_key(there, item):
                        labels[item["tag"]] = prov.key_tag(held_key(there, item))
                    continue
                if removing:
                    gone, took = take_away(folder, item, extra, there, ident, by, meta.get("said"))
                    done = item["target"]
                    links["journal"] += took["journal"]
                    links["forgot"] += took["forgot"]
                else:
                    done = apply_item(identity, item, extra, item_info(entry, item, repo), folder)
                    if done and why:
                        hold_item(ident, item, why)
                    if there and who != SHARED and item.get("target") == "rules" and not extra.get("_rules_full"):
                        if learnbase.aside("proposing a rule to the team", offer_rule, identity, ident, item, cwd, entry.get("session")):
                            _changed[identity] = cwd
            except core.wiki.WikiError as e:
                if why == "secret":  # no wiki takes it: the list says so, without the text
                    hold_item(ident, item, why)
                learnbase.note("dropped for %s: %s: %s" % (who, learnbase.first_line(e), json.dumps(item, ensure_ascii=False)[:200]))
                continue
            except core.StateError:
                raise
            except Exception as e:  # one bad item never stops the rest
                learnbase.note("failed for %s: %s: %s" % (who, e, json.dumps(item, ensure_ascii=False)[:200]))
                continue
            if extra.get("_rules_full"):
                rules_full = True
            links["unforgot"] += extra.get("_unforgot") or []  # a forgotten line written again
            if done and not removing and item.get("unforgets") and not agent:  # the user taught a forgotten fact again
                links["unforgot"] += learnlog.unforget(learnlog.unforget_tags(item["unforgets"]),
                                                       learnbase.team_owner(ident) if folder == there else None)
            if not removing and isinstance(item.get("tag"), str):
                held = extra.get("_key") if done else held_key(folder, item)  # a line the wiki held: its tag
                if held:
                    labels[item["tag"]] = prov.key_tag(held)
            if done:
                row = learned_row(entry.get("session"), SHARED if who == SHARED else ident, done, item, extra, folder == there,
                                  gone if removing else None)
                if not removing:
                    facts.append(row["text"])
                learnbase.aside(learnlog.LEARNED, learnlog.log_learned, row)
        session = entry.get("session")
        undo_meta = records_changed(lines_before)
        if there:
            import team  # only for a linked identity
            links["team"] = team.change(team_before[0], prov.texts(there), team_before[1],
                                        core.wiki.load_meta(there)["lines"], [f["tag"] for _, f in links["forgot"]])
            if links["team"]:
                _changed[identity] = cwd
        links["held"] = undolog.held_gone(identity, own_before)
        undolog.save_undo(ident or SHARED, folders[0], session, before, undolog.snapshot(identity), facts, undo_meta,
                          links)  # unbound: `undo --identity shared`
        said = learnbase.parse_stamp(meta.get("said"))
        late = said if said is not None and time.time() - said > learnbase.CATCH_UP_IDLE else None  # read late: dated when it was done
        entry["journal"] = [l for l in entry.get("journal") or [] if isinstance(l, str) and not (
            journals.line_tags(l) & (since["tags"] | gone_labels) or since["texts"].get(learnlog.whole_fact(l)) in since["tags"])]
        learnbase.aside("the journal", journals.write_journal, ident, entry, late, labels)
        undolog.drop_held(ident, links["held"])
        tell_learned(session, identity, identity not in known, facts, rules_full)
    if facts:  # after the records lock: encoding every line once embeddings are new takes long, and forget waits for it
        lookup.warm_vectors(identity)


def apply_queue():
    """Every queued extraction, oldest first, under one curator lock. A held lock leaves the files
    to the curator that holds it, which lists the queue again once it unlocks: a file written
    while it worked is not missed (bounded passes). With a mistake in config.json they wait: which wiki is the user's
    (`wiki_path`) and which folders are excluded is not known."""
    if learnbase.config_problem():
        return 0
    skipped = set()
    for _ in range(5):
        if not core.try_lock("learn-apply"):
            return 0
        try:
            apply_files(skipped)
        finally:
            core.unlock("learn-apply")
        if not queued(skipped):
            break
    return 0


def queued(skipped=()):
    try:
        return sorted(n for n in os.listdir(learnbase.queue_dir()) if n.endswith(".json") and n not in skipped)
    except OSError:
        return []


def apply_files(skipped):
    for name in queued(skipped):
        path = os.path.join(learnbase.queue_dir(), name)
        try:
            with io.open(path, encoding="utf-8") as f:
                entry = json.load(f)
            if isinstance(entry, dict):
                apply_entry(entry)
        except (IOError, OSError, ValueError) as e:
            learnbase.note("unreadable queue file %s: %s" % (name, e))
        except core.StateError as e:
            learnbase.note("kept %s: %s" % (name, e))
            skipped.add(name)
            continue
        except Exception as e:  # a file that cannot be applied is set aside: it never blocks the next runs
            learnbase.note("set aside %s in queue/bad: %s" % (name, e))
            try:
                bad = os.path.join(learnbase.queue_dir(), "bad")
                os.makedirs(bad, exist_ok=True)
                files.replace_file(path, os.path.join(bad, name))
            except OSError:
                skipped.add(name)
            continue
        try:
            os.remove(path)
        except OSError:
            skipped.add(name)


def held_key(folder, item):
    """The key of the memory, rules or user entry of the wiki `folder` equal to the item's text, or None."""
    if item.get("target") not in ("memory", "rules", "user"):
        return None
    text = " ".join(str(item.get("text") or "").split())
    for e in core.wiki.memory_entries(folder, item["target"]):
        if " ".join(e.split()) == text:
            return prov.key(learnlog.item_rel(item), e)
    return None
