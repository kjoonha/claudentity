"""The two lists of facts beside the wiki: learned.log, what was learned and taken back, with `claudentity learned`; and
forgotten.json, what was forgotten and is not to be learned again."""
import io
import json
import os
import re
import time

import basic
import core
import journals
import learnbase
import prov
from learnbase import BULLET, NL, SHARED, TEAM


def unforget_tags(value):
    """The tags of an item's `unforgets` (`1a2b3c4d` or `[f:1a2b3c4d]`); anything else is dropped."""
    out = []
    for x in value if isinstance(value, list) else []:
        x = re.sub(r"^\[?f:|\]$", "", x.strip()) if isinstance(x, str) else ""
        if journals.FACT_TAG.match(x) and x not in out:
            out.append(x)
    return out


def learned_path():
    return os.path.join(learnbase.learn_dir(), "learned.log")


def learned_size():
    try:
        return os.path.getsize(learned_path())
    except OSError:
        return 0


def read_learned(start=0):
    """(the complete learned.log lines after byte `start` as dicts, the offset after them)."""
    try:
        with io.open(learned_path(), "rb") as f:
            f.seek(start)
            data = f.read()
    except (IOError, OSError):
        return [], start
    end = data.rfind(b"\n") + 1  # a line still being written is left for the next read
    out = []
    for raw in data[:end].splitlines():
        try:
            rec = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("text"):
            out.append(rec)
    return out, start + end


def live_learned(lines):
    """learned.log lines without those a later line took back: one fact the wiki changed shows once, as it is now,
    and a forgotten or undone one not at all. A later line's `replaces` (a fact it replaced, or a forget's: the keys
    in the wiki `wiki` names, else in its identity's) hides the lines of those keys; an undo's `undoes` ([wiki, key]
    pairs) hides the lines it took back, and what those had replaced shows again (the undo put it back); its
    `restores` (the pairs of the lines it put back) cancels the older `replaces` that had taken them out (an undone
    removal: the removal row has no key of its own to undo). A line of the identity's team has `wiki` "team"."""
    replaced, undone, restored, out = set(), set(), set(), []

    def where(r):
        return learnbase.team_owner(r.get("identity")) if r.get("wiki") == TEAM else r.get("wiki") or r.get("identity")
    for r in reversed(lines):
        mine = (where(r), r.get("key"))
        if r.get("key") and mine in undone:  # its own `replaces` is what the undo restored: used up here
            restored.difference_update((where(r), k) for k in r.get("replaces") or [])
            continue
        if not (r.get("key") and mine in replaced):
            out.append(r)
        for k in r.get("replaces") or []:
            pair = (where(r), k)
            if pair in restored:
                restored.discard(pair)  # this removal was undone
            else:
                replaced.add(pair)
        undone.update(tuple(p) for p in (r.get("undoes") or []) if isinstance(p, list) and len(p) == 2)
        restored.update(tuple(p) for p in (r.get("restores") or []) if isinstance(p, list) and len(p) == 2)
    return out[::-1]


def received(row):
    """Whether learned.log row `row` is a team fact somebody else learned, which a sync brought here."""
    return row.get("wiki") == TEAM and not row.get("session")


def shared_count(rows):
    """How many of `rows` (learned.log's) are facts of this machine's sessions that their team's repository holds: what
    the last sync left there (base.json)."""
    there = {}
    for ident in set(r.get("identity") for r in rows if r.get("wiki") == TEAM):
        facts = core.user_json(os.path.join(core.team_dir(str(ident)), "base.json")).get("facts") or {}
        files_there = [("memory.md", NL.join("- " + e for e in facts.get("memory") or []))]
        files_there += [("pages/" + n, text) for n, text in (facts.get("pages") or {}).items()]
        there[ident] = set(k for rel, text in files_there for k in prov.lines_of(rel, text))
    return len([r for r in rows if r.get("wiki") == TEAM and not received(r) and r.get("key") in there[r.get("identity")]])


def newest_learned(count):
    """{identity id: its newest `count` learned texts, newest last}."""
    out = {}
    for rec in live_learned(read_learned()[0]):
        if rec.get("action") == "remove":
            continue
        out.setdefault(rec.get("identity"), []).append(str(rec["text"]))
    return dict((identity, texts[-count:]) for identity, texts in out.items())


def memory_use(identity):
    """identity `identity`'s rules.md, the one file of its own a session is shown whole: its characters and its cap (the status
    line shows how full it is; memory.md has no cap)."""
    text = core.wiki.read_text(core.wiki.memory_path(core.identity_wiki_path(identity), "rules")) or ""
    return {"chars": len(text), "cap": core.wiki.RULES_CHARS}


def cmd_learned(args):
    """What was learned, newest last; the rows name the identity's id, what is shown names the identity (a removed
    one: "(removed)"). A session bound to a removed identity is an unbound one."""
    learnbase.warn_shared_ids()
    ids = core.identities()
    identity = args.identity
    rec = (basic.read_session(args.session) or {}) if args.session else {}
    if args.session:
        identity = core.identity_name(rec.get("identity"), ids)
    elif identity and identity != SHARED and identity not in ids:
        return core.fail("no identity %s" % identity)
    lines = [] if args.session and not identity else live_learned(read_learned()[0])
    if identity:
        want = SHARED if identity == SHARED else ids.get(identity, False)
        lines = [r for r in lines if r.get("identity") == want]
    today = time.strftime("%Y-%m-%d")
    mine = [r for r in lines if r.get("action") != "remove" and not received(r) and learnbase.same_local_day(r.get("time"), today)]
    if args.since:  # UTC, like the log's times
        lines = [r for r in lines if str(r.get("time") or "") >= args.since]
    if args.limit:
        lines = lines[-args.limit:]
    if args.json:
        config = core.load_config()
        out = {"identity": identity or None, "today": len(mine), "cost": learnbase.cost_today(), "lines": lines,
               "memory": memory_use(identity) if identity else None,
               "statusline": config.get("statusline") is not False,
               "icons": config.get("icons") if config.get("icons") in core.ICON_SETS else "emoji"}
        if any(core.team_link(n) for n in ([identity] if identity in ids else [] if identity else ids)):
            out["shared"] = shared_count(mine)  # only with a team: without one the output is as it was
        if args.session:
            out["session_cost"] = learnbase.cost_of_session(args.session)
        problem, detail = learnbase.lasting_problem(rec.get("cwd"), identity, ids.get(identity)) if args.session else ("", "")
        if problem:  # shown as long as it is there
            out["problem"] = problem
        if detail:
            out["problem_detail"] = detail
        notice = (learnbase.take_notice(args.session) or learnbase.failure_notice(args.session)) if args.session and identity else ""
        if notice:  # shown once: the next call finds it gone
            out["notice"] = notice
        print(json.dumps(out, ensure_ascii=False))
    else:
        names = dict((i, n) for n, i in ids.items())
        names[SHARED] = SHARED
        for r in lines:
            print(u"%s %s: %s" % (r.get("time"), names.get(r.get("identity"), "(removed)"), r.get("text")))
    return 0


LEARNED = "a row of learned.log"


def log_learned(row):
    os.makedirs(learnbase.learn_dir(), exist_ok=True)
    with io.open(learned_path(), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + u"\n")


def log_removed(ident, session, text, **taken):
    """A learned.log row for what a forget or an undo took out of the identity with id `ident` (or SHARED); `taken` is
    what it took back (see live_learned)."""
    row = {"time": core.wiki.stamp(), "identity": ident, "session": session, "target": "memory",
           "action": "remove", "text": "removed: " + " ".join(text.split())}
    row.update((k, v) for k, v in taken.items() if v)
    learnbase.aside(LEARNED, log_learned, row)


def forgotten_path():
    return os.path.join(learnbase.learn_dir(), "forgotten.json")


def team_forgotten_path(owner):
    """The file of the facts forgotten from a team's wiki, which its members share; None when `owner` is no team_owner."""
    kind, _, ident = str(owner).partition(":")
    return os.path.join(core.team_dir(ident), "wiki", "forgotten.json") if kind == TEAM and ident else None


def forgotten(owner):
    """[{"text", "tag", "rel", "time"}] of what was forgotten from the wiki of `owner` (an identity's id, SHARED, or a
    team_owner: those have `by` too, and no text when it may hold a secret)."""
    path = team_forgotten_path(owner)
    got = core.read_json(path, None) if path else core.user_json(forgotten_path()).get(owner)
    return got if isinstance(got, list) else []


def forgotten_shown(ident):
    """The forgotten facts the extractor is shown: the identity's (id `ident`; its team's too) and the shared wiki's,
    newest first, at most FORGOTTEN_SHOWN, the identity's own newest FORGOTTEN_OWN always among them."""
    def newest(rows):
        return sorted((f for f in rows if isinstance(f, dict) and f.get("text")), key=lambda f: str(f.get("time")), reverse=True)
    own = newest(forgotten(ident) + forgotten(learnbase.team_owner(ident))) if ident else []
    shared = newest(forgotten(SHARED))
    keep = own[:FORGOTTEN_OWN]
    keep += newest([f for f in own[FORGOTTEN_OWN:] + shared])[:FORGOTTEN_SHOWN - len(keep)]
    return newest(keep)


def forgotten_tags(ident=None):
    """The tags of what was forgotten here, from any wiki; with `ident`, of what that identity's team forgot: others wrote
    those, so they count for that identity's journal only."""
    lists = [forgotten(learnbase.team_owner(ident))] if ident else core.user_json(forgotten_path()).values()
    return set(f["tag"] for v in lists if isinstance(v, list) for f in v if isinstance(f, dict) and isinstance(f.get("tag"), str))


def whole_fact(line):
    """A line as it is compared with a forgotten fact: its bullet and tags aside, spaces collapsed, case and a closing full
    stop ignored."""
    return " ".join(journals.untagged(BULLET.sub("", line.strip())).split()).rstrip(".").lower()


def forgotten_since(ident, meta):
    """What the user forgot after the oldest message (`meta`: transcript_meta's) an extraction read: what was said before a
    forget teaches nothing again, however late it is read. {"tags"; "texts": {whole_fact: tag}; "all": the tags of those
    forgotten after the newest message too, which nothing in it can have taught again}."""
    said = learnbase.parse_stamp(meta.get("said"))
    began, out = learnbase.parse_stamp(meta.get("began")), {"tags": set(), "texts": {}, "all": set()}
    for f in [f for owner in ([ident, learnbase.team_owner(ident)] if ident else []) + [SHARED] for f in forgotten(owner)]:
        if said is None or not isinstance(f, dict) or not isinstance(f.get("tag"), str):
            continue
        when = learnbase.parse_stamp(f.get("time")) or 0
        if when >= (said if began is None else began):
            out["tags"].add(f["tag"])
            if isinstance(f.get("text"), str) and f["text"].strip():
                out["texts"][whole_fact(f["text"])] = f["tag"]
        if when >= said:
            out["all"].add(f["tag"])
    return out


def without_forgotten(item, since):
    """(item, what was taken out of it) of an item that writes: without the lines that forgotten_since names, but for those
    its `unforgets` brings back; item None when nothing is left, or when it brings back one it cannot have been taught."""
    text, back = str(item.get("text") or ""), set(unforget_tags(item.get("unforgets")))

    def hit(line):
        line = line.encode("utf-8", "replace").decode("utf-8")  # half of a surrogate pair has no tag
        return bool({since["texts"].get(whole_fact(line)), prov.fact_tag(item_rel(item), line)} & (since["tags"] - back))
    if back & since["all"]:
        return None, item
    if item.get("target") != "page":
        return (None, item) if hit(" ".join(text.split())) else (item, None)
    lines = text.splitlines()
    keep = [l for l in lines if not l.strip() or not hit(l)]
    if len(keep) == len(lines):
        return item, None
    if not any(l.strip() and not l.startswith("when:") for l in keep):
        return None, item
    return dict(item, text=NL.join(keep)), dict(item, text=NL.join(l for l in lines if l not in keep))


def unforget(tags, team=None):
    """Lines written to a wiki again (the user taught them again) leave the forgotten list (a team's: teamfacts.merge takes
    them off it; with `team`, a team_owner, they go at once: other words that bring a fact back have another tag).
    Returns [[owner, entry]] of the entries taken off, whole, for an undo record to put back."""
    tags, data = set(tags), core.user_json(forgotten_path())
    if team:
        data[team] = forgotten(team)
    gone = [[owner, f] for owner, v in data.items() if isinstance(v, list)
            for f in v if isinstance(f, dict) and f.get("tag") in tags]
    if gone:
        set_forgotten([(owner, f, False) for owner, f in gone])
    return gone


def set_forgotten(changes):
    """Add or take off forgotten facts: `changes` [(owner, {"text", "tag", "rel", "by"}, True to add, False to take
    off)]; `rel`, the file the line was in, and `by`, who forgot a team's, when they are known."""
    data, own = core.user_json(forgotten_path()), False
    for owner, fact, add in changes:
        path = team_forgotten_path(owner)
        mine = forgotten(owner) if path else data.get(owner) or []
        mine = [f for f in mine if isinstance(f, dict) and f.get("tag") != fact["tag"]]
        if add:
            entry = {"text": fact["text"], "tag": fact["tag"], "time": fact.get("time") or core.wiki.stamp()}
            mine.append(dict(entry, **dict((k, fact[k]) for k in ("rel", "by") if fact.get(k))))
        mine = mine[-FORGOTTEN_KEEP:]
        if path:
            core.write_json_atomic(path, mine)
        else:
            data[owner], own = mine, True
    if own:
        os.makedirs(learnbase.learn_dir(), exist_ok=True)
        core.write_json_atomic(forgotten_path(), dict((k, v) for k, v in data.items() if v))


FORGOTTEN_KEEP = 200  # forgotten facts kept per wiki
FORGOTTEN_SHOWN = 50  # the newest of them the extractor is shown
FORGOTTEN_OWN = 25  # of which the identity's own, when it has them


def forget_links(ident, owner, rel, gone, keys=(), tags=None, when=None):
    """After the line `gone` of file `rel` left the wiki of `owner`: the journal lines tagged with it go, and it goes
    on the forgotten list. {"journal": [the journal lines taken], "forgot": [[owner, {"text", "tag", "rel"}]]}, what an
    undo record keeps to put them back. `when`: the stamp it is forgotten as of (now, when None). With
    `tags`, those of facts a teammate forgot, only the lines of the identity's own journal that carry one go: what others write names no text to look for, and the team's list has the facts."""
    if tags is not None:
        mine, tags = os.path.normcase(journals.journal_dir(ident)), set(tags)
        return {"journal": journals.drop_journal_lines(ident, lambda path, entry, l: bool(journals.line_tags(l) & tags) and
                                                       os.path.normcase(os.path.dirname(path)) == mine), "forgot": []}
    tags = set(prov.key_tag(k) for k in older_keys(set([prov.key(rel, gone)]) | set(keys or ())))
    same = journals.journal_fact(gone)
    taken = journals.drop_journal_lines(ident, lambda path, entry, l: bool(journals.line_tags(l) & tags) if journals.line_tags(l)
                                        else journals.journal_fact(l) == same, everyone=owner == SHARED)
    fact = {"text": " ".join(gone.split()), "tag": prov.fact_tag(rel, gone), "rel": rel}
    if when:
        fact["time"] = when
    if not team_forgotten_path(owner):  # forget_team_line has listed it already
        set_forgotten([(owner, fact, True)])
    return {"journal": taken, "forgot": [[owner, fact]]}


def older_keys(keys):
    """`keys` and the keys of the lines they replaced, as far back as learned.log's `replaces` goes."""
    replaced = {}
    for r in read_learned()[0]:
        if r.get("key") and isinstance(r.get("replaces"), list):
            replaced.setdefault(r["key"], set()).update(k for k in r["replaces"] if isinstance(k, str))
    out, todo = set(), list(keys)
    while todo:
        k = todo.pop()
        if k not in out:
            out.add(k)
            todo += list(replaced.get(k, ()))
    return out


def item_rel(item):
    """The wiki file an item's line is in: `memory.md`, `rules.md`, `user.md` or `pages/<page>`."""
    if item.get("target") == "page":
        page = str(item.get("page") or "")
        return "pages/" + (page if page.endswith(".md") else page + ".md")
    return "%s.md" % item.get("target")
