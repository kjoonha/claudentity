"""The undo records, one per extraction or forget, and `claudentity undo`."""
import io
import json
import os
import time

import basic
import core
import files
import journals
import learnbase
import learnlog
import prov
from learnbase import SHARED

UNDO_KEEP = 20  # undo records kept per identity
HELD = "the list of lines held back from the team"


def own_texts(identity):
    """The texts of the own notes of a linked identity, for held_gone; None for any other."""
    def read():
        if identity and identity != SHARED and core.team_link(identity):
            return prov.texts(core.identity_wiki_path(identity))
    return learnbase.aside(HELD, read)


def held_gone(identity, before):
    """The entries of the team's held.json whose lines left the own notes since `before` (own_texts): an undo record keeps
    them, and drop_held takes them off the list. Reads only."""
    after = own_texts(identity) if before is not None else None
    if after is None:
        return []
    import teamstate  # only for a linked identity
    return learnbase.aside(HELD, teamstate.held_gone, core.identities()[identity], before, after) or []


def drop_held(ident, gone, back=()):
    """Take `gone` (held_gone) off the team's held.json and put `back` what an undo record kept: the last step."""
    if gone or back:
        import teamstate  # only for a linked identity
        learnbase.aside(HELD, teamstate.change_held, ident, gone, back)


def wiki_folder(identity, target):
    """The wiki an item of `target` goes to: the shared wiki for a `user` item and for `identity` SHARED,
    else the identity's."""
    return core.shared_wiki() if target == "user" or identity == SHARED else core.identity_wiki_path(identity)


def snapshot(identity):
    """{path: text} of the identity's and the shared wiki's .md files (log.md aside)."""
    out = {}
    for folder in ([core.identity_wiki_path(identity)] if identity and identity != SHARED else []) + [core.shared_wiki()]:
        for root, _, names in os.walk(folder):
            for n in names:
                if n.endswith(".md") and n != "log.md":
                    path = os.path.join(root, n)
                    out[path] = core.wiki.read_text(path)
    return out


def undo_dir():
    return os.path.join(learnbase.learn_dir(), "undo")


def undo_rel(path, base):
    """`path` as an undo record keeps it: relative to `base`, the wiki folder of the record's identity (a shared wiki
    file is `../../shared/...`), so the record holds for that identity under any name."""
    return os.path.relpath(path, base).replace("\\", "/")


def undo_abs(rel, base):
    return os.path.normpath(os.path.join(base, rel))


def save_undo(ident, base, session, before, after, facts, meta=None, extra=None):
    """One record per extraction (or forget) that changed a wiki, by the id of its identity (`ident`; SHARED for the
    shared wiki): each file's text before and after, its path relative to that identity's wiki folder `base`
    (undo_rel), so `claudentity undo` puts it back exactly (or refuses when a file is not as the extraction left it).
    `extra`: what forget_links took ("journal", "forgot"), "forget" for a forget's record, "held": the
    entries of held.json whose lines it took out, and "team": the change of the team's wiki (team.change), which is undone
    line by line, as others change it too."""
    files = dict((undo_rel(p, base), {"before": before.get(p), "after": after.get(p)})
                 for p in set(before) | set(after) if before.get(p) != after.get(p))
    if files or (extra or {}).get("team"):
        rec = {"time": core.wiki.stamp(), "identity": ident, "session": session, "files": files, "facts": facts}
        if meta:  # the sidecar's change by key: undo does not need the sidecar to be as it was left
            rec["meta"] = dict((undo_rel(folder, base), d) for folder, d in meta.items())
        rec.update(dict((k, v) for k, v in (extra or {}).items() if v))
        write_undo(ident, rec, session)


def write_undo(ident, rec, session=None):
    """Write undo record `rec` of the identity with id `ident`, keeping its newest UNDO_KEEP."""
    os.makedirs(undo_dir(), exist_ok=True)
    stamp = int(time.time() * 1000)
    while True:  # sorted by time; two in one millisecond differ by the counter
        path = os.path.join(undo_dir(), "%013d-%s.json" % (stamp, learnbase.safe_name(session or "x")))
        if not os.path.exists(path):
            break
        stamp += 1
    core.write_json_atomic(path, rec)
    mine = [n for n in sorted(os.listdir(undo_dir())) if core.user_json(os.path.join(undo_dir(), n)).get("identity") == ident]
    for n in mine[:-UNDO_KEEP]:
        try:
            os.remove(os.path.join(undo_dir(), n))
        except OSError:
            pass


def undone_record(ident, key):
    """The provenance record of the line with `key` that the newest undo record of the identity with id `ident` kept, or None."""
    folder = undo_dir()
    for n in sorted(os.listdir(folder), reverse=True) if os.path.isdir(folder) else ():
        rec = core.user_json(os.path.join(folder, n))
        if rec.get("identity") != ident:
            continue
        rows = [d.get("removed") or {} for d in (rec.get("meta") or {}).values()]
        rows += [{key: r} for rel, line, r in (rec.get("team") or {}).get("removed") or () if prov.key(rel, line) == key]
        for r in rows:
            if isinstance(r.get(key), dict):
                return r[key]
    return None


def cmd_undo(args):
    """Put back what the identity's newest extraction wrote, when every file is still as it left it. A change of the team's
    wiki goes line by line: what others did there since stays."""
    identity = learnbase.pick_identity(args.identity)
    if not identity:
        return 1
    code, shared = undo_newest(identity)
    if shared:
        basic.spawn_sync(identity, os.getcwd(), now=True)
    return code


def undoable(identity, ident):
    """(the file name of the newest undo record of the identity with id `ident`, the record, None), or (None, None, why
    there is nothing to undo)."""
    names = sorted(n for n in os.listdir(undo_dir()) if n.endswith(".json")) if os.path.isdir(undo_dir()) else []
    for n in reversed(names):
        path = os.path.join(undo_dir(), n)
        rec = core.user_json(path)
        if not isinstance(rec.get("files"), dict):
            # whose it was cannot be told: undoing an older one in its place would keep the newest change
            return None, None, "the undo record %s is damaged: delete it (%s), then undo again" % (n, path)
        if rec.get("identity") == ident:
            if rec.get("undone"):  # undo takes back the newest learning once: going on would reach an older one
                return None, None, "the newest learning (at %s) is already undone; nothing newer to undo" % rec.get("time")
            return n, rec, None
    return None, None, "nothing to undo for identity %s" % identity


def put_files_back(changes):
    """Give each file of `changes` ({path: {"before", "after"}}) its text from before, all of them or none: raises OSError
    with nothing changed."""
    staged, done = {}, []
    try:
        for p, c in changes.items():  # every text is written aside first: a failure here changes nothing
            if c["before"] is not None:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                staged[p] = "%s.%d.undo" % (p, os.getpid())
                with io.open(staged[p], "w", encoding="utf-8", newline="\n") as f:
                    f.write(c["before"])
        for p, c in changes.items():
            if core.wiki.read_text(p) != c["after"]:  # a hand edit since the check above
                raise IOError("%s changed meanwhile" % os.path.basename(p))
            if c["before"] is None:
                os.remove(p)
            else:
                files.replace_file(staged.pop(p), p)
            done.append(p)
    except (IOError, OSError):
        for p in done:  # put back what was swapped: no half-restored wiki
            try:
                if changes[p]["after"] is None:
                    os.remove(p)
                else:
                    core.wiki._write(p, changes[p]["after"])
            except (IOError, OSError):
                pass
        for tmp in staged.values():
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def undo_newest(identity):
    """cmd_undo's work: (the exit code, whether the team's wiki changed)."""
    def refused(message):
        return core.fail(message), False
    with core.locked():
        ident, base = learnbase.record_id(identity), wiki_folder(identity, "memory")
        if ident is None:
            return refused("no identity %s" % identity)
        n, rec, problem = undoable(identity, ident)
        if problem:
            return refused(problem)
        rec["files"] = dict((undo_abs(p, base), c) for p, c in rec["files"].items())
        rec["meta"] = dict((undo_abs(f, base), d) for f, d in (rec.get("meta") or {}).items())
        there, left, ask, own_before = None, [], [], own_texts(identity)
        if rec.get("team"):
            there = core.team_wiki(identity)
            if there:
                import team  # only for a linked identity
                import teamstate
            if not there or not teamstate.whole(ident):
                return refused("cannot undo: the change at %s is to the team's facts too, and their copy is not whole "
                               "on this machine. Nothing changed" % rec.get("time"))
            now, (texts, taken, back, left) = prov.texts(there), team.undone(there, rec["team"], teamstate.both(ident))
            if not texts and not rec["files"] and not any(rec.get(k) for k in ("journal", "forgot", "unforgot")):
                return refused("cannot undo: changed since, or learned by a teammate too: %s"
                               % ("; ".join(left) or "nothing of it is left"))
            rec["files"].update((os.path.join(there, *rel.split("/")), {"before": text, "after": now.get(rel)})
                                for rel, text in texts.items())
            rec["meta"][there] = {"added": taken, "removed": back}
        moved = [p for p, c in sorted(rec["files"].items()) if core.wiki.read_text(p) != c["after"]]
        if moved:
            return refused("cannot undo: changed since: %s" % ", ".join(os.path.basename(p) for p in moved))
        try:
            put_files_back(rec["files"])
        except (IOError, OSError) as e:
            return refused("cannot undo, nothing changed: %s" % e)
        for folder, d in sorted((rec.get("meta") or {}).items()):  # by key: later changes to the sidecar stay
            try:
                prov.revert(folder, d.get("added") or [], d.get("removed") or {})
            except (IOError, OSError, ValueError, AttributeError) as e:
                learnbase.note("undo: provenance of %s not put back: %s" % (folder, e))
        if rec.get("journal"):
            journals.restore_journal_lines(rec["journal"])
        if rec.get("forgot"):
            learnlog.set_forgotten([(owner, fact, False) for owner, fact in rec["forgot"]])
        if rec.get("unforgot"):  # what it took off the forgotten list goes back, as it was
            learnlog.set_forgotten([(owner, fact, True) for owner, fact in rec["unforgot"]])
        try:  # kept (it counts toward UNDO_KEEP) so the next undo knows the newest is done
            core.write_json_atomic(os.path.join(undo_dir(), n), dict(core.user_json(os.path.join(undo_dir(), n)),
                                                                     undone=core.wiki.stamp()))
        except (IOError, OSError) as e:
            learnbase.note("undo: record %s not marked undone: %s" % (n, e))
        # the undo is done: what follows tidies and tells
        learnbase.aside("the wiki's log", core.wiki.log, base, "undo",
                        "undid what was learned at %s (%d files)" % (rec["time"], len(rec["files"])))
        learnlog.log_removed(ident, rec.get("session"),
                             "; ".join(f for f in rec.get("facts") or [] if f not in left) or "what was learned at " + rec["time"],
                             undoes=[[learnbase.wiki_owner(ident, folder), k] for folder, d in sorted(rec["meta"].items())
                                     for k in d.get("added") or []],
                             restores=[[learnbase.wiki_owner(ident, folder), k] for folder, d in sorted(rec["meta"].items())
                                       for k in sorted(set(d.get("removed") or {}) - set(d.get("added") or []))])
        drop_held(ident, held_gone(identity, own_before), rec.get("held") or [])
        if there:
            learnbase.aside("the index of the team's wiki", core.wiki.rebuild_index, there)
            if back:
                ask = learnbase.aside("asking whether the team's check lets it pass", team.unapproved, ident, set(back)) or []
    out = {"identity": identity, "undone": rec["time"], "files": len(rec["files"])}
    if there:
        out.update(team=True, left=left)
    notes = []
    if left:
        notes.append("the lines in `left` stay as they are: somebody in the team changed, removed or learned them too, or "
                     "they are in the user's own notes now")
    if ask:
        out["unapproved"] = ask
        notes.append("the lines in `unapproved` are back on this machine only: they need the user's approval to be shared "
                     "again, and the next sync moves them to the user's own notes until then")
    if notes:
        out["note"] = ". ".join(notes)
    print(json.dumps(out, ensure_ascii=False))
    return 0, bool(there)


def newest_undo(ident):
    """(path, record) of the newest undo record of the identity with id `ident`, or None."""
    names = sorted(n for n in os.listdir(undo_dir()) if n.endswith(".json")) if os.path.isdir(undo_dir()) else []
    for n in reversed(names):
        rec = core.user_json(os.path.join(undo_dir(), n))
        if rec.get("identity") == ident:
            return os.path.join(undo_dir(), n), rec
    return None
