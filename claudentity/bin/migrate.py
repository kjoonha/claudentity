"""The move of a home from before identity ids to ids: the journal folders, session records, learned.log rows and undo
records named the identities, which state.json listed. Run while state.json is there (core.migrate_once), under the
records lock, until it is done; then state.json becomes state.json.pre-ids.

- It needs the identity folders: with no `<wiki_path>/identities/` (not mounted, or not cloned yet) nothing changes.
- Every identity folder gets the id its name gives (core.name_id, which folder_id uses while state.json is there), so
  machines that share the wiki through git agree. Ids made after the move are random.
- A record naming a name with no folder (an identity removed or renamed before ids) stays as it is. An undo record of
  no identity is the shared wiki's.
- Each step checks what is already done. One that fails (Windows holding a journal folder open) is said and left for
  a later command; a failed run is not tried again within RETRY_EVERY seconds."""
import io
import json
import os
import time

import basic
import core
import files
import identity
import learn

PRE_IDS = "state.json.pre-ids"
TRIED = "migrate.tried"  # in the home: its time is the last run that was left undone
RETRY_EVERY = 60


def run(wait):
    """Move the home over; None when it is done (or not tried now), else what is left, to say. `wait`: seconds a
    journal move waits for Windows to let go of a folder (0 in hooks and the background work they start)."""
    tried = os.path.join(core.claudentity_home(), TRIED)
    if os.path.exists(tried) and time.time() - os.path.getmtime(tried) < RETRY_EVERY:
        return None
    with core.locked():
        path = core.state_path()
        if not os.path.exists(path):
            return None  # another process moved it over meanwhile
        left = steps(wait)
        if left:
            core.write_json_atomic(tried, {"time": core.wiki.stamp(time.time())})
            return ("moving this home over to identity ids is not finished (claudentity tries again on a later command): "
                    "%s" % left)
        os.replace(path, os.path.join(core.claudentity_home(), PRE_IDS))  # done: kept, but never read again
        if os.path.exists(tried):
            os.remove(tried)
        return None


def steps(wait):
    """The steps of run; what is left undone, or None."""
    root = core.identities_root()
    if not os.path.isdir(root):
        return ("there is no identity folder %s (is config.json's wiki_path there, or not cloned yet?). To leave the "
                "records of the identities as they are, rename %s to %s" % (root, core.state_path(), PRE_IDS))
    ids = core.identities()  # 1. every identity folder gets its id
    problems = []
    for name, ident in sorted(ids.items()):  # 2. journal/<name>/ becomes journal/<id>/
        old, new = learn.journal_dir(name), learn.journal_dir(ident)
        if os.path.isdir(old) and not os.path.exists(new):
            try:
                identity.rename_when_free(old, new, wait)
            except OSError as e:
                problems.append("journal of %s not moved: %s" % (name, e))
    try:  # 3. the records name the id
        rewrite_records(ids)
    except Exception as e:  # noqa: BLE001 - said; a later command tries again
        problems.append("records not rewritten: %s: %s" % (type(e).__name__, e))
    return "; ".join(problems) or None


def rewrite_records(ids):
    """Session records, learned.log rows and undo records name the id where they named an identity of `ids`
    ({name: id}); an undo record of no identity names the shared wiki. Undo records' file paths become relative to
    the wiki folder they are in."""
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
        name = rec.get("identity") or learn.SHARED  # an unbound session's, from before it said so
        if not n.endswith(".json") or not (name in ids or name == learn.SHARED):
            continue
        base = core.shared_wiki() if name == learn.SHARED else core.identity_wiki_path(name)
        new = dict(rec, identity=to_id(name))
        for k in ("files", "meta"):
            if isinstance(rec.get(k), dict):
                new[k] = dict((learn.undo_rel(p, base) if os.path.isabs(p) else p, v) for p, v in rec[k].items())
        if new != rec:
            core.write_json_atomic(path, new)
