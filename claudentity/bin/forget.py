"""`claudentity forget`: the one line a text names goes, with its journal lines, and is not learned again."""
import json
import os

import basic
import core
import curator
import journals
import learnbase
import learnlog
import lookup
import prov
import recall
import undolog
from learnbase import BULLET, SHARED, TEAM


def journal_candidates(ident, text, everyone=False, limit=5):
    """[{"ref", "where", "text"}] of the journal lines recall finds for `text`: what forget cannot tell by tags."""
    lines = []
    for path in journals.journal_files(ident, everyone):
        blocks = journals.journal_blocks(core.wiki.read_text(path) or "")
        for b, entry in zip(blocks, journals.entry_ids(blocks)):
            lines += [(path, entry, l) for l in b if journals.body_line(l)]
    docs = [recall.Doc(str(i), "journal", journals.untagged(BULLET.sub("", l.strip())), "") for i, (_, _, l) in enumerate(lines)]
    out = []
    for i, _ in lookup.rank_docs(docs, text, limit):
        path, at, l = lines[i]
        out.append({"ref": journals.journal_ref(path, at, l), "where": os.path.basename(os.path.dirname(path)), "text": docs[i].text})
    return out


def cmd_forget(args):
    """Take out the one memory entry or page line that holds the text, the journal lines tagged with it, and put it on
    the forgotten list; print the journal lines recall finds for it that no tag ties to it (candidates). `--journal
    <ref>...` takes out those journal lines. `claudentity undo` puts all of it back."""
    identity = learnbase.pick_identity(args.identity)
    if not identity:
        return 1
    if args.journal:
        return forget_journal_refs(identity, args.journal)
    piece = " ".join((args.text or "").split())
    if not piece:
        return core.fail("forget what?")
    by = None
    if identity != SHARED and core.team_wiki(identity):
        import teamgit  # only for a linked identity
        by = teamgit.user_name(".")  # before the lock: it runs git
    code, shared = forget_line(identity, piece, by)
    if shared:
        basic.spawn_sync(identity, os.getcwd(), now=True)
    return code


def forget_line(identity, piece, by):
    """cmd_forget's work on the line `piece` names: (the exit code, whether it was the team's and is gone)."""
    w = core.wiki
    with core.locked():
        ident = learnbase.record_id(identity)
        if ident is None:
            return core.fail("no identity %s" % identity), False
        hit, problem = lookup.locate(identity, piece)
        if problem:
            return core.fail(problem), False
        item, folder = hit
        if w.is_team(folder):
            code = forget_team_line(identity, ident, item, folder, piece, by)
            return code, not code
        item, taken = dict(item, remove=piece), {}
        before, lines_before, own_before = undolog.snapshot(identity), prov.lines(folder), undolog.own_texts(identity)
        try:
            gone = curator.remove_item(folder, item, taken)
        except w.WikiError as e:
            return core.fail(learnbase.first_line(e)), False
        owner = learnbase.wiki_owner(ident, folder)
        links = learnlog.forget_links(ident, owner, learnlog.item_rel(item), gone, taken.get("_gone"))
        links["held"] = undolog.held_gone(identity, own_before)
        added, removed = prov.diff_lines(lines_before, prov.lines(folder))
        undolog.save_undo(ident, undolog.wiki_folder(identity, "memory"), None, before, undolog.snapshot(identity), [],
                          {folder: {"added": added, "removed": removed}} if added or removed else None, dict(links, forget=True))
        learnlog.log_removed(ident, None, gone, replaces=taken.get("_gone"), wiki=owner if owner != ident else None)
        undolog.drop_held(ident, links["held"])
        candidates = journal_candidates(ident, gone, everyone=owner == SHARED)
    print(json.dumps({"identity": identity, "removed": gone, "journal_removed": len(links["journal"]),
                      "candidates": candidates}, ensure_ascii=False))
    return 0, False


FORGET_NOTE = ("the fact is gone from the team's knowledge, not from its history: the text stays in the git history and in the "
               "team's list of forgotten facts, where teammates can read it")


def forget_team_line(identity, ident, item, folder, piece, by):
    """cmd_forget's work on a line of the team's wiki `folder`, under the records lock. The next sync shares it. The
    entry on the team's forgotten list comes first: stopped after it, teamfacts.merge takes the line out at the next sync."""
    if item["target"] == "rules":
        return core.fail("that is a rule of the team: it changes through a pull request to its repository. Nothing changed")
    got, problem = lookup.why_line(identity, piece)
    if problem:
        return core.fail(problem)
    owner, rel, gone = learnbase.team_owner(ident), got["where"], got["text"]
    fact = {"text": gone, "tag": prov.key_tag(got["key"]), "rel": rel, "by": by}
    old = [f for f in learnlog.forgotten(owner) if isinstance(f, dict) and f.get("tag") == fact["tag"]]
    before = prov.texts(folder), core.wiki.load_meta(folder)["lines"]
    learnlog.set_forgotten([(owner, fact, True)])
    try:
        curator.remove_item(folder, dict(item, remove=piece))
    except (core.wiki.WikiError, OSError) as e:
        learnlog.set_forgotten([(owner, fact, False)] + [(owner, f, True) for f in old])
        return core.fail(learnbase.first_line(e))
    links = learnlog.forget_links(ident, owner, rel, gone, [got["key"]])
    import team  # only for a linked identity
    undolog.write_undo(ident, dict(links, time=core.wiki.stamp(), identity=ident, session=None, files={}, facts=[], forget=True,
                                   forgot=[[owner, fact]], team=team.change(before[0], prov.texts(folder), before[1],
                                                                            core.wiki.load_meta(folder)["lines"])))
    learnlog.log_removed(ident, None, gone, replaces=[got["key"]], wiki=TEAM)
    print(json.dumps({"identity": identity, "team": True, "removed": gone, "journal_removed": len(links["journal"]),
                      "candidates": journal_candidates(ident, gone), "note": FORGET_NOTE}, ensure_ascii=False))
    return 0


def forget_journal_refs(identity, refs):
    """`forget --journal <ref>...`: take out those journal lines (refs from forget's candidates). They join the
    identity's newest undo record when that is a forget's, so one undo puts back the forget and them."""
    with core.locked():
        ident = learnbase.record_id(identity)
        if ident is None:
            return core.fail("no identity %s" % identity)
        want = set(refs)
        taken = journals.drop_journal_lines(ident, lambda path, entry, l: journals.journal_ref(path, entry, l) in want, everyone=True)
        if not taken:
            return core.fail("no journal line of identity %s has the ref %s" % (identity, ", ".join(sorted(want))))
        newest = undolog.newest_undo(ident)
        if newest and newest[1].get("forget") and not newest[1].get("undone"):
            core.write_json_atomic(newest[0], dict(newest[1], journal=(newest[1].get("journal") or []) + taken))
        else:
            undolog.write_undo(ident, {"time": core.wiki.stamp(), "identity": ident, "session": None, "files": {}, "facts": [],
                                       "journal": taken, "forget": True})
    print(json.dumps({"identity": identity, "journal_removed": len(taken)}, ensure_ascii=False))
    return 0
