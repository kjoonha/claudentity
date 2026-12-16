"""The move of a home from before identity ids to ids: state.json named the identities, and the journal folders,
session records, learned.log rows and undo records named them too. Once, on the first command after the update
(core.main runs it while state.json is there), under the records lock. Each step checks whether it is done, so a
run cut short is finished by the next command. A record naming an identity that has no folder (renamed or removed
before ids) keeps the name: it is a record of a removed identity."""
import io
import json
import os

import basic
import core
import files
import learn


def run():
    with core.locked():
        if not os.path.exists(core.state_path()):
            return  # another process moved it over meanwhile
        ids = core.identities()  # 1. every identity folder gets its .id
        for name, ident in sorted(ids.items()):  # 2. journal/<name>/ becomes journal/<id>/
            old, new = learn.journal_dir(name), learn.journal_dir(ident)
            if os.path.isdir(old) and not os.path.exists(new):
                os.rename(old, new)
        rewrite_records(ids)  # 3. the records name the id
        os.remove(core.state_path())  # 4. it held nothing but the identities' names


def rewrite_records(ids):
    """Session records, learned.log rows and undo records name the id where they named an identity of `ids`
    ({name: id}); undo records' file paths become relative to the wiki folder they are in."""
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
        name = rec.get("identity")
        if not n.endswith(".json") or not (name in ids or name == learn.SHARED):
            continue
        base = core.shared_wiki() if name == learn.SHARED else core.identity_wiki_path(name)
        new = dict(rec, identity=to_id(name))
        for k in ("files", "meta"):
            if isinstance(rec.get(k), dict):
                new[k] = dict((learn.undo_rel(p, base) if os.path.isabs(p) else p, v) for p, v in rec[k].items())
        if new != rec:
            core.write_json_atomic(path, new)
