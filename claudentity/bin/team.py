"""Team identities: an identity several people share through a git repository. The team's facts live on the branch
`claudentity`, which has no history in common with the code; its soul, rules and the pointer file
`.claudentity/team.json` live on the default branch. This module reaches them with git alone, in a bare repository of
claudentity's own: the user's checkout, index, branches and hooks are never touched. `sync` merges the two copies of the
facts, the branch's and the one here (core.team_dir). Only code that works for a linked identity imports it."""
import hashlib
import json
import os
import traceback
from collections import Counter
from difflib import SequenceMatcher

import core
import prov
import share
import teamfacts
import teamgate
import teamgit
import teamstate
import wiki


def eligible(link, cwd):
    """Whether what a session in the folder `cwd` learned may go to the team of `link` (core.team_link): the pointer of
    its checkout names that team, or it is one of link["roots"], the checkouts where the team was made and whose pointer
    is not merged yet. A root whose checkout shows the pointer is dropped, from `link` and its .team: an old branch there
    then counts as any other folder. For a caller that holds the records lock."""
    def shows(folder):
        return teamgit.names_team(teamgit.pointer(folder), link)
    roots = link["roots"] if isinstance(link.get("roots"), list) else []
    left = [r for r in roots if not (isinstance(r, str) and os.path.isdir(r) and shows(r))]
    if left != roots:
        import learnbase
        for name in core.identities():
            if core.team_link(name) == link:
                learnbase.aside("dropping a merged checkout of %s" % name, core.write_json_atomic,
                                os.path.join(core.identity_wiki_path(name), core.TEAM_FILE), dict(link, roots=left))
        link["roots"] = left
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        return False
    here = prov.git_info(cwd)
    return bool(here) and (shows(cwd) or core.real_dir(here["root"]) in [core.real_dir(r) for r in left if isinstance(r, str)])


# ---------------------------------------------------------------- syncing

def changes_between(before, after):
    """([key of a line only `after` has], [one only `before` has that none of those replaced], {new key: the keys it
    replaced}) of two facts."""
    old, now = teamfacts.keys_of(before), teamfacts.keys_of(after)
    new, gone, replaced = [k for k in now if k not in old], dict.fromkeys(k for k in old if k not in now), {}
    for k in new:
        was = (after["lines"].get(k) or {}).get("was")
        if was in gone:
            del gone[was]
            replaced[k] = [was]
    return new, list(gone), replaced


def _log_received(ident, mine, merged, changes, since):
    """Lines others learned or removed, into learned.log: what sessions are shown as learned elsewhere. A page's are one
    row. `since`: the log's size at the last finished sync; a row written after it is an interrupted one's, and what it
    says came may be gone again without having been here."""
    import learnbase
    import learnlog
    new, gone, replaced = changes
    now = teamfacts.keys_of(merged)
    lines = dict(teamfacts.keys_of(mine), **now)
    forgot = dict((e["tag"], e["by"]) for e in merged["forgotten"])
    groups = {}  # (file, or the key of a memory line; added?): keys
    for keys, added in ((new, True), (gone, False)):
        for k in keys:
            groups.setdefault((k if teamfacts.rel_of(k) == "memory.md" else teamfacts.rel_of(k), added), []).append(k)
    rows = []
    for (what, added), keys in groups.items():
        if not added and (what, True) in groups:
            continue  # a page's row of new lines tells what they replaced
        rel, text = teamfacts.rel_of(what), prov.norm(lines[keys[0]])
        row = {"time": wiki.stamp(), "identity": ident, "wiki": learnbase.TEAM, "session": None,
               "target": "memory" if rel == "memory.md" else "page"}
        if row["target"] == "page":
            text = "page %s: %s (%s%d lines)" % (rel[6:], learnbase.short(text), "+" if added else "-", len(keys))
        if added:
            row.update(key=keys[0], by=(merged["lines"].get(keys[0]) or {}).get("by"), text=text)
            took = [x for k in keys for x in replaced.get(k, [])] + groups.get((what, False), [])
        else:
            row.update(action="remove", by=forgot.get(prov.key_tag(keys[0])), text="removed: " + text)
            took = keys
        rows.append(dict(row, replaces=took) if took else row)

    def same(r):
        return r.get("action"), r.get("key"), tuple(r.get("replaces") or ())
    if since > learnlog.learned_size():
        since = 0
    before = [r for r in learnlog.read_learned(since)[0] if r.get("identity") == ident and learnlog.received(r)]
    done = set(same(r) for r in before)
    rows = [r for r in rows if same(r) not in done]
    took = set(k for r in before + rows for k in r.get("replaces") or ())
    rows += [{"time": wiki.stamp(), "identity": ident, "wiki": learnbase.TEAM, "session": None, "target": r.get("target"),
              "action": "remove", "by": None, "text": "removed: %s" % r.get("text"), "replaces": [r["key"]]}
             for r in before if r.get("key") and r["key"] not in now and r["key"] not in took]
    if rows:
        os.makedirs(learnbase.learn_dir(), exist_ok=True)
        with open(learnlog.learned_path(), "a", encoding="utf-8", newline="\n") as f:
            f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _apply_default(name, own, folder, default):
    """The approved soul and rules: the soul into the identity's own folder, the rules into the team's wiki."""
    if default.get("soul") and default["soul"] != wiki.soul_about(own):
        try:
            wiki.write_soul(own, name, default["soul"])
        except wiki.WikiError:
            core.log_feedback("team", "the soul.md of the team of %s is not used: refused by the check, or over %d "
                              "characters" % (name, wiki.SOUL_CHARS))
    if "rules" in default:
        text = "".join(teamfacts.bullet(e) + "\n" for e in default["rules"])
        if (wiki.read_text(os.path.join(folder, "rules.md")) or "") != text:
            wiki._write(os.path.join(folder, "rules.md"), text)
    if "rules" in default or "soul" in default:
        import teamcmd
        teamcmd.rules_came(name, default)


def _receive(name, ident, link, base, unsure, author, roots, came, default, done):
    """The part of a sync under the records lock: merge what came into the team's wiki, and move what may not leave this
    machine to the own notes (`unsure`: see settled). Returns (what the facts branch should show, the _print of what is
    here, None when some of it is not sent). In an order in which a stop anywhere loses nothing and takes nothing for this
    machine's that is not: what is taken out of the team's wiki is first written where it goes, base.json says what comes
    before the first of it is written, and that the wiki is level with it after the last."""
    import learnbase
    import learnlog
    now = core.team_link(name) or {}
    if core.identities().get(name) != ident or (now.get("team"), now.get("url")) != (link["team"], link["url"]):
        raise teamgit.TeamError("identity %s was renamed, removed or unlinked during the sync" % name)
    own, folder = core.identity_wiki_path(name), teamstate.state_path(ident, "wiki")
    commit, theirs, shown, unread = came
    facts = base["facts"]
    raw = teamfacts.load(folder, facts) if os.path.isdir(folder) else facts
    mine = teamstate.outgoing(raw, facts, author, roots)
    merged, lost = teamfacts.merge(facts, mine, shown)
    now, overlap = teamfacts.keys_of(merged), []
    forgot = set(e["tag"] for e in merged["forgotten"])

    def keep(rel, rows, default):
        why = dict((i, "secret" if wiki.secret_problem(l) else None) for i, l in enumerate(rows))
        if rel != "memory.md":  # together: a key block's inner lines have no form of their own
            why = teamgate.screen_page(rows, sorted(why), why)
        why = teamgate.with_whole_blocks(rel, rows, dict((i, why[i] or default) for i in why))
        overlap.extend((rel, l, why[i]) for i, l in enumerate(rows))
    for page, rows in lost:
        keep("pages/" + page, rows, "conflict")
    for rel, rows in teamfacts.rows_of(mine).items() if unsure else ():
        left_out = set(teamfacts.pieces_of(rel, [l for r, l, _ in overlap if r == rel]))
        open_lines = []
        for piece in dict.fromkeys(teamfacts.pieces_of(rel, rows)):
            keys = [prov.key(rel, l) for l in piece if prov.eligible(rel, l)]
            some = tuple(l for l in piece if l.strip())
            if some not in left_out and any(k in unsure and k not in now and (len(piece) > 1 or prov.key_tag(k) not in
                                                                              forgot) for k in keys):
                open_lines += some
        keep(rel, open_lines, "review")

    gone_home = set(prov.key(rel, l) for rel, l, _ in overlap)
    new, gone, replaced = changes_between(mine, merged)
    gone = [k for k in gone if k not in gone_home]
    done["pulled"] += len(new) + len(gone)
    _log_received(ident, mine, merged, (new, gone, replaced), base.get("log") or 0)
    known = set(e["tag"] for e in mine["forgotten"])
    tags = [e["tag"] for e in merged["forgotten"] if e["tag"] not in known]
    if tags:
        learnlog.forget_links(ident, learnbase.team_owner(ident), None, None, tags=tags)

    kept, held, names = teamgate.screen(merged, theirs, shown, teamstate.approved_tags(ident), share.machine())
    # before base.json says that it came; not written, the sync stops here and the next one looks again: without the note
    # an undo would take the teammate's fact out for everybody
    teamstate.note_both(ident, facts, mine, shown, kept)
    held = overlap + held
    done["held"] += len(held) + len(names)
    for rel in sorted(set(rel for rel, _, why in held if why != "secret")):
        text = mine["pages"].get(rel[6:], "")
        page = text.split("\n")[0]
        rows = [l for r, l, why in held if r == rel and why != "secret"]
        teamstate.to_own(own, rel, rows if rel == "memory.md" else teamstate.with_blanks(rows, text),
                          page if wiki.WHEN.match(page) and len(page) <= wiki.WHEN_CHARS and teamgate.readable(page) else None,
                           raw["lines"])
    for rel, l, why in held + [(rel, rel[6:], why) for rel, why in names]:
        teamstate.hold(ident, rel, l, why)
    path = os.path.join(folder, prov.ROOTS_FILE)
    roots = dict((s, root) for s, root in roots.items() if teamgate.slug_passes(s))  # no record names another one
    if roots and dict(core.user_json(path), **roots) != core.user_json(path):  # before the records that said so go
        os.makedirs(folder, exist_ok=True)
        core.write_json_atomic(path, dict(core.user_json(path), **roots))
    if shown != facts or base.get("incoming") or base.get("pending"):
        teamstate.write_base(ident, base.get("commit"), facts, log=base.get("log") or 0,
                              incoming={"commit": commit, "facts": shown})
    teamstate.write_wiki(folder, kept)
    teamstate.write_base(ident, commit, shown)
    _apply_default(name, own, folder, default)
    here = None if any(kept["pages"].get(n) != shown["pages"].get(n) for n in unread) else _print(own, folder)
    for n in unread:  # what is there of it is not known here: it stays as it is
        kept["pages"].pop(n, None)
        if n in shown["pages"]:
            kept["pages"][n] = shown["pages"][n]
    kept["lines"] = dict((k, kept["lines"].get(k) or shown["lines"][k]) for k in teamfacts.keys_of(kept)
                         if k in kept["lines"] or k in shown["lines"])
    return kept, here


def _print(own, folder):
    """A hash of what a sync writes here, or sends: the team's wiki `folder` and the soul among the `own` notes. Not of
    what a wiki notes of itself (the usage of its pages)."""
    h = hashlib.sha256(json.dumps(wiki.load_meta(folder)["lines"], sort_keys=True).encode("utf-8"))
    there = os.path.join(folder, "pages")
    paths = [os.path.join(folder, n) for n in ("memory.md", "rules.md", "forgotten.json")] + [os.path.join(own, "soul.md")]
    for path in paths + [os.path.join(there, n) for n in (sorted(os.listdir(there)) if os.path.isdir(there) else ())]:
        data = None
        if os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
        h.update(("%s %s\0" % (os.path.basename(path), None if data is None else len(data))).encode("utf-8"))
        h.update(data or b"")
    return h.hexdigest()


def _where_from(cwd, link):
    """`cwd` when it is in a checkout whose pointer names the team (checkout_of has something to find), else None."""
    there = teamgit.pointer(cwd) if cwd else None
    return prov.fwd(str(cwd)) if teamgit.names_team(there, link) else None


def _write_level(ident, link, remote, facts_commit, here, cwd):
    """level.json, what _idle compares: the remote's two commits and the hash of what is here after a sync that left
    nothing open."""
    old = core.user_json(teamstate.state_path(ident, "level.json")).get("seen")
    seen = [c for c in old if c != cwd] if isinstance(old, list) else []
    core.write_json_atomic(teamstate.state_path(ident, "level.json"), {
        "version": teamfacts.VERSION, "team": link["team"], "url": link["url"], "facts": facts_commit,
        "default": remote.default_commit(), "here": here, "seen": (seen + [cwd] if cwd else seen)[-50:]})


def _idle(name, ident, link, cwd, remote):
    """Whether there is nothing to do: the last sync ended well and left nothing open, and neither what is here nor the
    remote has changed since. Asks the remote only when the rest says so."""
    level, base, status = (core.user_json(teamstate.state_path(ident, n + ".json")) for n in ("level", "base", "status"))
    if not status.get("synced") or status.get("error") or base.get("pending") or base.get("incoming"):
        return False
    now = [teamfacts.VERSION, link["team"], link["url"], base.get("commit")]
    if [level.get(k) for k in ("version", "team", "url", "facts")] != now:
        return False
    if cwd and cwd not in (level.get("seen") or []):
        return False
    if level.get("here") != _print(core.identity_wiki_path(name), teamstate.state_path(ident, "wiki")):
        return False
    return remote.heads() == (level["facts"], level.get("default"))


def _sync(name, ident, link, cwd, done):
    """sync's work, under the team's lock; `done` gets the counts."""
    remote, checkout = teamgit.Remote(teamstate.state_path(ident, "repo"), link["url"], None), _where_from(cwd, link)
    if _idle(name, ident, link, checkout, remote):
        return
    remote.author = teamgit.user_name(cwd or core.claudentity_home())
    for _ in range(teamstate.TRIES):
        remote.fetch()
        base, commit = teamstate.read_base(ident), remote.facts_commit()
        last = base and (base.get("commit") or (base.get("incoming") or {}).get("commit"))
        if last and not commit:
            raise teamgit.TeamError("the branch %s, which held the team's facts, is gone from the repository. Nothing was sent, and "
                                    "the facts stay here. To bring it back: git --git-dir \"%s\" push %s %s:refs/heads/%s . If the "
                                    "team has ended: claudentity team leave %s"
                                    % (teamgit.BRANCH, prov.fwd(remote.path), remote.url, last, teamgit.BRANCH, name))
        if not os.path.isdir(teamstate.state_path(ident, "wiki")):  # the copy here is gone, not the team's facts: it is made anew
            base = None
        base, unsure = teamstate.settled(ident, remote, base) if base else ({"facts": teamfacts.empty()}, set())
        default = teamgate.fetch_default(remote, link, teamstate.state_path(ident, "default.json"))
        if default.get("public") is True and link.get("auto") is True:
            _went_public(name, ident, link)
        theirs, unread = teamgate.fetch_facts(remote, base["facts"])
        shown, hidden = teamgate.visible(theirs)
        roots = teamstate.checkout_of(cwd, link)
        with core.locked(timeout=teamstate.RECORDS_WAIT):
            kept, here = _receive(name, ident, link, base, unsure, remote.author, roots, (commit, theirs, shown, unread),
                                  default, done)
        before, after = teamgate.blobs(theirs), teamgate.blobs(teamgate.with_hidden(kept, theirs, hidden))
        change = dict((p, after.get(p)) for p in set(before) | set(after) if before.get(p) != after.get(p) or not commit)
        if commit and not change:
            _write_level(ident, link, remote, commit, here, checkout)
            return
        for p, b in change.items():
            if b is not None and len(b) > teamfacts.MAX_FILE:
                raise teamgit.TeamError("%s would be over %d bytes for the team: nothing was sent" % (p, teamfacts.MAX_FILE))
        sent = remote.commit(change, commit, commit is not None, teamstate.MESSAGE)
        teamstate.write_base(ident, commit, shown, pending={"commit": sent, "facts": kept})
        try:
            remote.push(sent, teamgit.BRANCH)
        except teamgit.TeamError as e:
            if e.unsent:  # an answer: nothing is left open
                teamstate.write_base(ident, commit, shown)
            if isinstance(e, teamgit.Rejected):
                continue
            raise
        teamstate.write_base(ident, sent, kept)
        _write_level(ident, link, remote, sent, here, checkout)
        new, gone, _ = changes_between(shown, kept)
        done["pushed"] += len(new) + len(gone)
        return
    raise teamgit.TeamError("others pushed at the same time, %d times in a row: what was learned here goes with the next sync"
                            % teamstate.TRIES)


def _went_public(name, ident, link):
    """The default branch's team.json says the repository is public: facts are shared by themselves no more (the link's
    `auto` goes off, never on by itself), and status.json keeps it for the user, told once (basic.tell_sync_error)."""
    with core.locked(timeout=teamstate.RECORDS_WAIT):
        now = core.team_link(name)
        if not now or (now.get("team"), now.get("url")) != (link["team"], link["url"]) or now.get("auto") is not True:
            return
        core.write_json_atomic(os.path.join(core.identity_wiki_path(name), core.TEAM_FILE), dict(now, auto=False))
        path = teamstate.state_path(ident, "status.json")
        core.write_json_atomic(path, dict(core.user_json(path), public=wiki.stamp(), public_told=False))
    link["auto"] = False


def _write_status(ident, error):
    """status.json: {"synced": when the last sync without an error was, "tried": when the last one ended, "error": the last
    one's, "told": whether the user was told of that error, "public": when a sync found the repository public and stopped
    sharing by itself, "public_told": whether the user was told of that}."""
    path = teamstate.state_path(ident, "status.json")
    old = core.user_json(path)
    core.write_json_atomic(path, dict(
        dict((k, old[k]) for k in ("public", "public_told") if k in old),
        synced=old.get("synced") if error else wiki.stamp(), tried=wiki.stamp(), error=error,
        told=bool(error and error == old.get("error") and old.get("told"))))


def sync(name, cwd=None):
    """Bring what the team of identity `name` learned here, and what was learned here to the team. {"pulled", "pushed",
    "held": lines received, sent, kept on this machine, "error": None or why it stopped; what was not sent goes with the
    next sync}. `cwd`: where the user works (their git name; the checkout, when it is one of the team's). Does nothing for an
    identity without a team. Never raises. Not for a caller that holds the records lock."""
    done = {"pulled": 0, "pushed": 0, "held": 0, "error": None}
    ident = None
    try:
        link = core.team_link(name)
        ident = core.identities().get(name) if link else None
        if not ident:
            return done
        with core.locked("team-" + ident, teamstate.LOCK_WAIT):
            try:
                _sync(name, ident, link, cwd, done)
                import teamcmd
                teamcmd.send_waiting(name, ident, link, cwd)
            except (teamgit.TeamError, core.StateError) as e:
                done["error"] = str(e)
            except OSError as e:
                done["error"] = "cannot read or write the team's files here: %s" % e
            except Exception as e:  # noqa: BLE001 - its text may hold a fact: only its kind is told
                done["error"] = "the sync failed: %s" % type(e).__name__
                core.log_feedback("team", "sync of %s: %s in %s" % (name, type(e).__name__, crash_site(e)))
            _write_status(ident, done["error"])
    except (core.StateError, OSError) as e:
        done["error"] = str(e)
    return done


def crash_site(e):
    """The function and line an exception came from."""
    last = traceback.extract_tb(e.__traceback__)[-1]
    return "%s:%d" % (last.name, last.lineno)


def beyond(some, others):
    """The pieces of `some` that `others` has not, or has fewer of; blank lines aside."""
    left, out = Counter(others), []
    for p in some:
        if left[p]:
            left[p] -= 1
        elif any(l.strip() for l in p):
            out.append(p)
    return out


def change(before, after, old, new, forgot=()):
    """What an undo record keeps of a change of the team's wiki, or None: {"added": [[file, line]], "removed": [[file,
    line, record]], "was": {key of a new line: the keys of those it replaced}, "before": {file: its text}}. A code block
    is one `line`, its record {key: record}. `before`, `after`: prov.texts; `old`, `new`: the records as .meta.json has
    them; `forgot`: the tags of the lines that were taken out with nothing in their place."""
    out = {"added": [], "removed": [], "was": {}, "before": {}}
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) == after.get(rel) or not (rel == "memory.md" or rel.startswith("pages/")):
            continue
        was, now = teamfacts.pieces(rel, before.get(rel)), teamfacts.pieces(rel, after.get(rel))
        out["before"][rel] = before.get(rel)
        for p in beyond(now, was):
            out["added"].append([rel, "\n".join(p)])
            for k in teamfacts.key_set(rel, p):
                was_key = new[k].get("supersedes") if isinstance(new.get(k), dict) else None
                if was_key:
                    out["was"][k] = [was_key]
        for p in beyond(was, now):
            records = dict((k, old[k]) for k in teamfacts.key_set(rel, p) if k in old)
            out["removed"].append([rel, "\n".join(p), records if len(p) > 1 else next(iter(records.values()), None)])
        # what no record names (one line replaced by two, or twice in one go): by where they stood
        told = set(k for keys in out["was"].values() for k in keys)
        for what, i, j, x, y in SequenceMatcher(None, was, now, False).get_opcodes():
            if what != "replace":
                continue
            gone = set(k for p in was[i:j] for k in teamfacts.key_set(rel, p)) - told
            gone = sorted(k for k in gone if prov.key_tag(k) not in forgot)
            for k in set(k for p in now[x:y] for k in teamfacts.key_set(rel, p)) if gone else ():
                out["was"][k] = out["was"].get(k, []) + gone
    return out if out["added"] or out["removed"] else None


def undone(folder, done, also):
    """How the team's wiki `folder` is without the change `done` (see change), line by line: what others did since stays.
    ({file: its text then, None: no such file}, [keys of the lines taken out], {key: record of the lines put back},
    [lines left as they are]). Those are the lines it added that are not there any more (somebody changed or removed
    them, or a sync moved them to the own notes) or that a teammate learned `also` (see both), and the lines it took out
    that somebody has replaced: what they replaced, or were, does not come back. Writes nothing."""
    texts, records, out = prov.texts(folder), wiki.load_meta(folder)["lines"], {}
    taken, back, left = set(), {}, []
    for rel in sorted(done["before"]):
        now, was = teamfacts.pieces(rel, texts.get(rel)), teamfacts.pieces(rel, done["before"][rel])
        came = [tuple(x[1].split("\n")) for x in done["added"] if x[0] == rel]
        gone = [(tuple(x[1].split("\n")), x[2]) for x in done["removed"] if x[0] == rel]
        news = set().union(*[teamfacts.key_set(rel, p) for p in came])
        followed = set()  # the lines that somebody's line here has replaced
        for p in now:
            for k in teamfacts.key_set(rel, p) - news:
                rec = records.get(k) if isinstance(records.get(k), dict) else {}
                followed.update(x for x in (rec.get("was"), rec.get("supersedes")) if isinstance(x, str))
        rows, stay, others = list(now), [], []
        heads = [p for p in came if wiki.WHEN.match(p[0].strip())]
        for p in reversed(came):
            keys = teamfacts.key_set(rel, p)
            if p in heads and not any(wiki.WHEN.match(q[0].strip()) for q, _ in gone):
                continue  # a page's first line: it goes with the page
            if p in rows and not keys & also:
                del rows[len(rows) - 1 - rows[::-1].index(p)]
                taken |= keys
            else:
                stay.append(p)
        replaced = set(x for p in stay for k in teamfacts.key_set(rel, p) for x in done["was"].get(k, []))
        places = {}
        for i, p in enumerate(was):
            places.setdefault(p, []).append(i)
        numbers = set()
        for p, rec in gone:
            keys = teamfacts.key_set(rel, p)
            if keys & replaced or p in stay or p in rows or not places.get(p):
                continue
            if keys & followed:
                others.append(p)
                continue
            if len(p) > 1 and any(len(q) > 1 and set(teamfacts.content(p)) & set(teamfacts.content(q)) for q in stay):
                continue
            if wiki.WHEN.match(p[0].strip()) and rows and wiki.WHEN.match(rows[0][0].strip()):
                continue  # somebody gave the page another one
            numbers.add(places[p].pop())
            rec = rec if isinstance(rec, dict) else {}
            back.update((k, rec.get(k) if len(p) > 1 else rec or None) for k in keys)
        if not rows:  # the file as it was, its blank lines too
            numbers |= set(i for i, p in enumerate(was) if not any(l.strip() for l in p))
        lines = teamfacts.lines_of(teamfacts.put_back(rows, was, numbers))
        taken -= set(prov.key(rel, l) for l in lines)
        left += ["\n".join(p) if len(p) > 1 else prov.norm(p[0]) for p in stay[::-1] + others]
        if rel == "memory.md":
            text = "".join(l + "\n" for l in lines)
        else:
            text = "\n".join(lines) + "\n" if any(l.strip() and not wiki.WHEN.match(l.strip()) for l in lines) else None
        if text != texts.get(rel):
            out[rel] = text
    return out, sorted(taken), back, left


def unapproved(ident, keys):
    """The lines with `keys` of the team's wiki here that the next sync will hold back: the team did not have them at the
    last one, and the user of this machine has not approved what the check says of them."""
    base, facts = (teamstate.read_base(ident) or {}).get("facts") or teamfacts.empty(), teamfacts.load(teamstate.state_path(ident, "wiki"))
    _, held, _ = teamgate.screen(dict(facts, lines={}), base, base, teamstate.approved_tags(ident), share.machine())
    return [prov.norm(l) for rel, l, _ in held if prov.key(rel, l) in keys]
