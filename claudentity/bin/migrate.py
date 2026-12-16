"""The move of a home from before identity ids to ids: state.json named the identities, and the journal folders,
session records, learned.log rows and undo records named them too. Run on each command while state.json is there
(core.migrate_once), under the records lock, until it is done; then state.json becomes state.json.pre-ids.

- It goes by state.json's names. One of them without a folder (wiki_path not mounted, or not cloned yet): nothing
  changes, it is reported, and the next command tries again.
- Each step checks whether it is done, and a step that fails (a folder Windows holds open) is reported and left for
  the next command, which does not fail for it.
- An identity folder gets the id its name gives (name_id): every machine that shares the wiki through git gets the
  same ids. Ids made later by `identity add` are random.
- A record naming an identity that has no folder keeps the name: a record of an identity removed before ids. The
  journal and undo records of an identity renamed before ids (sessions followed the rename, they did not) go to the
  identity their sessions are bound to now, when that is one identity; else they keep the name. An undo record of
  no identity is the shared wiki's."""
import hashlib
import io
import json
import os
import re

import basic
import core
import files
import identity
import learn

MOVE_WAIT = 5  # seconds a step waits for Windows to let go of a folder: past it, the step is left for the next run
PRE_IDS = "state.json.pre-ids"


def name_id(name):
    """The id the migration gives the folder of identity `name`."""
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


def run():
    """Move the home over; None when it is done (or was already), else what is left, to report."""
    with core.locked():
        path = core.state_path()
        if not os.path.exists(path):
            return None  # another process moved it over meanwhile
        state = core.read_json(path, None)
        names = state.get("identities") if isinstance(state, dict) else None
        if not isinstance(names, dict):
            return ("%s is not the JSON claudentity wrote, so which identities to move over to ids is unknown: fix it, "
                    "or rename it to %s when every identity's folder is in %s" % (path, PRE_IDS, core.identities_root()))
        missing = sorted(n for n in names if not os.path.isdir(core.identity_wiki_path(n)))
        if missing:
            return ("identities %s named in state.json have no folder in %s (is wiki_path there, or not cloned yet?): "
                    "nothing was moved over to identity ids; claudentity tries again on the next command"
                    % (", ".join(missing), core.identities_root()))
        root, problems = core.identities_root(), []
        for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:  # 1. every identity folder gets its id
            if not core.identity_name_problem(name) and os.path.isdir(os.path.join(root, name)):
                core.folder_id(os.path.join(root, name), name_id(name))
        ids = core.identities()
        renamed = renamed_under_main(ids)
        moves = sorted(ids.items()) + sorted((old, ids[new]) for old, new in renamed.items())
        for name, ident in moves:  # 2. journal/<name>/ becomes journal/<id>/
            try:
                merge_journal(learn.journal_dir(name), learn.journal_dir(ident))
            except OSError as e:
                problems.append("journal of %s not moved: %s" % (name, e))
        try:  # 3. the records name the id
            rewrite_records(ids, renamed)
        except Exception as e:  # noqa: BLE001 - reported; the next command tries again
            problems.append("records not rewritten: %s: %s" % (type(e).__name__, e))
        if problems:
            return ("moving this home over to identity ids is not finished (claudentity tries again on the next "
                    "command): %s" % "; ".join(problems))
        os.replace(path, os.path.join(core.claudentity_home(), PRE_IDS))  # 4. done: kept, but never read again
        return None


def merge_journal(old, new):
    """Journal folder `old` into `new`: moved whole when `new` is not there, else month by month (a month in both is
    appended to `new`'s). OSError when a file cannot be moved."""
    if not os.path.isdir(old):
        return
    if not os.path.exists(new):
        return identity.rename_when_free(old, new, MOVE_WAIT)
    for n in sorted(os.listdir(old)):
        src, dst = os.path.join(old, n), os.path.join(new, n)
        if not os.path.exists(dst):
            identity.rename_when_free(src, dst, MOVE_WAIT)
            continue
        with io.open(dst, "a", encoding="utf-8", newline="\n") as f:
            f.write(core.read_text(src))
        os.remove(src)
    os.rmdir(old)


def current_names(ids):
    """{session: the name of the identity it is bound to now} (a session record names it, or its id once rewritten)."""
    out, names = {}, dict((i, n) for n, i in ids.items())
    folder = basic.sessions_dir()
    for f in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        rec = basic.read_session(f[:-5]) if f.endswith(".json") else None
        value = rec.get("identity") if rec else None
        out[f[:-5]] = value if value in ids else names.get(value)
    return out


def renamed_under_main(ids):
    """{old name: name now} for the names of journal folders and undo records that no identity has, when every session
    their entries came from is bound now to one and the same identity (a rename under main moved the sessions along);
    a name whose sessions disagree, or that names a session no record is left of, is left out."""
    sessions = current_names(ids)
    seen = {}  # old name -> the names its sessions are bound to now (None: a session not known)

    def unknown(name):
        return isinstance(name, str) and name not in ids and name not in ids.values() \
            and name not in (learn.JOURNAL_NONE, learn.SHARED)
    journal = os.path.dirname(learn.journal_dir())
    for name in sorted(os.listdir(journal)) if os.path.isdir(journal) else []:
        if unknown(name):
            for prefix in journal_sessions(os.path.join(journal, name)):
                now = set(v for s, v in sessions.items() if s.startswith(prefix))
                seen.setdefault(name, set()).update(now or [None])
    undo = learn.undo_dir()
    for n in sorted(os.listdir(undo)) if os.path.isdir(undo) else []:
        rec = core.user_json(os.path.join(undo, n)) if n.endswith(".json") else {}
        if unknown(rec.get("identity")):
            seen.setdefault(rec["identity"], set()).add(sessions.get(rec.get("session")))
    return dict((old, now.pop()) for old, now in seen.items() if len(now) == 1 and None not in now)


def journal_sessions(folder):
    """The session id prefixes the entry headings of a journal folder name (`· session <first 8 characters>`)."""
    out = set()
    for n in sorted(os.listdir(folder)):
        out.update(re.findall(r"· session (\S+)", core.read_text(os.path.join(folder, n))))
    return out


def rewrite_records(ids, renamed):
    """Session records, learned.log rows and undo records name the id where they named an identity of `ids`
    ({name: id}); undo records also where they named an old name of `renamed`, and the shared wiki where they named
    none. Undo records' file paths become relative to the wiki folder they are in."""
    def to_id(value):
        return ids.get(value, value) if isinstance(value, str) else value
    sessions = basic.sessions_dir()
    for n in sorted(os.listdir(sessions)) if os.path.isdir(sessions) else []:
        rec = basic.read_session(n[:-5]) if n.endswith(".json") else None
        if rec and rec.get("identity") in ids:
            basic.touch_session(n[:-5], identity=ids[rec["identity"]])
    if os.path.exists(learn.learned_path()):
        with io.open(learn.learned_path(), "rb") as f:
            raw = f.read()
        out = []
        for chunk in raw.split(b"\n"):
            try:
                row = json.loads(chunk.decode("utf-8"))
            except ValueError:
                row = None
            if isinstance(row, dict):
                new = dict(row, identity=to_id(row.get("identity")))
                if "wiki" in row:
                    new["wiki"] = to_id(row["wiki"])
                for field in ("undoes", "restores"):
                    if isinstance(row.get(field), list):
                        new[field] = [[to_id(p[0])] + p[1:] if isinstance(p, list) and p else p for p in row[field]]
                if new != row:
                    chunk = json.dumps(new, ensure_ascii=False).encode("utf-8")
            out.append(chunk)
        if out != raw.split(b"\n"):
            files.write_text_atomic(learn.learned_path(), b"\n".join(out))
    undo = learn.undo_dir()
    for n in sorted(os.listdir(undo)) if os.path.isdir(undo) else []:
        path = os.path.join(undo, n)
        rec = core.user_json(path)
        name = rec.get("identity", learn.SHARED) or learn.SHARED  # an unbound session's, from before it said so
        if not n.endswith(".json") or not (name in ids or name in renamed or name == learn.SHARED):
            continue
        base = core.shared_wiki() if name == learn.SHARED else core.identity_wiki_path(name)  # where it was then
        new = dict(rec, identity=learn.SHARED if name == learn.SHARED else ids[renamed.get(name, name)])
        for k in ("files", "meta"):
            if isinstance(rec.get(k), dict):
                new[k] = dict((learn.undo_rel(p, base) if os.path.isabs(p) else p, v) for p, v in rec[k].items())
        if new != rec:
            core.write_json_atomic(path, new)
