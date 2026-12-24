"""`claudentity learn extract`: what a session did goes to a small model with what the wiki holds, and what the model finds
worth keeping goes to the queue, for the curator."""
import io
import os
import re
import time

import basic
import core
import curator
import learnbase
import learner
import learnlog
import lookup
import prov
import recall
import transcripts
from learnbase import NL

OPENED_CHARS = 12000  # of the pages the session opened that one extraction shows
OPENED_TOOLS = ("Read", "Bash", "PowerShell")
EXTRACT_WIKI_CHARS = 24000  # memory.md plus every page: under it the extractor sees all pages whole
NEIGHBOUR_LINES = 40  # over it: the page lines that best fit the session, at most this many ...
NEIGHBOUR_CHARS = 8000  # ... and this many characters


# ---------------------------------------------------------------- what the model is shown

TEAM_MARK = " (team)"  # after the name of a team's page, for the extractor


def wikis_marked(identity):
    """[(wiki folder, what marks its pages)]: identity `identity`'s own wiki, and its team's when it has one."""
    return list(zip(core.identity_folders(identity), ("", TEAM_MARK)))


def opened_pages(identity, text, cap=OPENED_CHARS):
    """`## Pages the session opened`: the current text of the identity's own pages (the ones the curator can
    change), and of its team's, that a Read or shell `tool:` line of `text` names, cut at
    `cap` characters. "" when there are none."""
    calls = []
    for l in text.splitlines():
        if l.startswith("tool: ") and l[6:].split(" ", 1)[0] in OPENED_TOOLS:
            calls.append(l.replace("\\", "/"))
    if not calls:
        return ""
    out, used = [], 0
    # `wiki read` of another wiki (`--wiki`) opens that one's page, not this identity's
    calls_own = [c for c in calls if all(w == identity for w in re.findall(r"--wiki[ =](\S+)", c))]
    for folder, mark, name in [(f, m, n) for f, m in wikis_marked(identity) for n in core.wiki.pages(f)]:
        marker = "/".join(folder.replace("\\", "/").split("/")[-2:]) + "/pages/"  # identities/<name>, <id>/wiki
        hit = any(marker + name in c for c in calls)
        if not hit:  # `claudentity wiki read <name>` opens the own page and the team's
            hit = any(re.search(r"wiki read\s+(?:\S*/)?%s(?:\s|$)" % re.escape(name), c) for c in calls_own)
        body = core.wiki.read_text(core.wiki.page_path(folder, name)) if hit else None
        if not body:
            continue
        room = cap - used
        if room <= 0:
            out.append("(more pages were opened; cut at %d characters)" % cap)
            return (NL + NL).join(out)
        chunk = body if len(body) <= room else body[:room] + NL + "(cut at %d characters)" % cap
        out.append("### %s%s%s%s" % (name + mark, NL, NL, chunk))
        used += len(body)
    return (NL + NL).join(out)


def session_query(text):
    """What the session was about, for ranking page lines: its `user:` and `tool:` lines (identifiers, paths, commands)."""
    return "\n".join(l for l in text.splitlines() if l.startswith(("user:", "tool:")))[-20000:]


def identity_pages(identity, text, skip=()):
    """`## The identity's pages`: every page of the identity (its team's too, marked) whole when memory.md and the
    pages fit EXTRACT_WIKI_CHARS; else the page lines that best fit the session (recall.Lexical over the session's
    user and tool lines), grouped by page. The extractor then sees the line a session contradicts even on a page it never opened. "" when there are none."""
    wikis = wikis_marked(identity)
    bodies = [(n + mark, core.wiki.read_text(core.wiki.page_path(w, n)) or "") for w, mark in wikis for n in core.wiki.pages(w)]
    bodies = [(n, b) for n, b in bodies if b.strip()]
    if not bodies:
        return ""
    if sum(min(len(core.wiki.read_text(os.path.join(w, "memory.md")) or ""), EXTRACT_MEMORY_CHARS) for w, _ in wikis) + \
            sum(len(b) for _, b in bodies) <= EXTRACT_WIKI_CHARS:
        return "## The identity's pages\n\n%s\n\n" % (NL + NL).join("### %s%s%s%s" % (n, NL, NL, b.strip()) for n, b in bodies)
    docs = []
    for n, b in bodies:
        if n in skip:
            continue
        try:
            when = core.wiki.when_of(b)
        except core.wiki.WikiError:
            when = ""
        for l in b.splitlines():
            if core.wiki._fact(l):
                docs.append(recall.Doc("%s#%d" % (n, len(docs)), n, l.strip(), "%s %s" % (n, when)))
    if not docs:
        return ""
    ranked = lookup.rank_docs(docs, session_query(text), NEIGHBOUR_LINES)
    chosen, used = [], 0
    for i, _ in ranked:
        if used + len(docs[i].text) > NEIGHBOUR_CHARS:
            break
        chosen.append(i)
        used += len(docs[i].text)
    if not chosen:
        return ""
    by = {}
    for i in sorted(chosen):
        by.setdefault(docs[i].rel, []).append(docs[i].text)
    parts = ["### %s%s%s" % (n, NL, NL.join(ls)) for n, ls in sorted(by.items())]
    return "## The identity's page lines that fit this session\n\n%s\n\n" % (NL + NL).join(parts)


EXTRACT_MEMORY_CHARS = 6000  # of memory.md the extractor sees: all of it up to this, else what fits the session


def memory_for_prompt(folder, text, cwd=None):
    """memory.md of `folder` for the extractor: whole when it is short; else the entries a session's snapshot shows
    and those that best fit the session (so it sees what the session may repeat or contradict), in file order."""
    w = core.wiki
    entries = w.memory_entries(folder, "memory")
    if not entries:
        return "(empty)"
    if sum(len(e) + 3 for e in entries) <= EXTRACT_MEMORY_CHARS:
        return NL.join(tagged("memory.md", e) for e in entries)
    keep = set(l[2:] for l in w.memory_shown(folder, cwd)[0])
    used = sum(len(e) + 3 for e in keep)
    docs = [recall.Doc(str(i), "memory.md", e, "memory") for i, e in enumerate(entries)]
    for i, _ in lookup.rank_docs(docs, session_query(text), 60):
        if entries[i] not in keep and used + len(entries[i]) + 3 <= EXTRACT_MEMORY_CHARS:
            keep.add(entries[i])
            used += len(entries[i]) + 3
    left = len(entries) - len(keep)
    return NL.join(tagged("memory.md", e) for e in entries if e in keep) + (
        "%s(%d more entries that do not seem to bear on this session are left out)" % (NL, left) if left else "")


def tagged(rel, entry):
    """An entry as the extractor sees it: with the tag its journal lines cite (fact_tag)."""
    return "- %s [f:%s]" % (entry, prov.fact_tag(rel, entry))


def wiki_for_prompt(folder, text, cwd=None):
    """The rules, memory and page list of the wiki `folder` as the extractor sees them."""
    return "rules.md:\n%s\n\nmemory.md:\n%s\n\nindex.md (the pages):\n%s" % (
        core.wiki.read_text(os.path.join(folder, "rules.md")) or "(empty)", memory_for_prompt(folder, text, cwd),
        core.wiki.read_text(os.path.join(folder, "index.md")) or "(no pages)")


TEAM_NOTE = ("Identity %s is linked to a team. This is what the team knows; the memory, rules and pages above are the "
             "user's own notes, only on this machine. Never write again what the team's wiki says already. A page whose "
             "name ends in `(team)` is the team's.")


def build_prompt(rec, text):
    ids = core.identities()
    identity = core.identity_name(rec.get("identity"), ids)
    with io.open(os.path.join(core.plugin_root(), "skills", "learn", "extract.md"), encoding="utf-8") as f:
        head = f.read()
    if identity:
        folders = core.identity_folders(identity)
        if len(folders) > 1:  # linked to a team: which items are the team's
            with io.open(os.path.join(core.plugin_root(), "skills", "learn", "team.md"), encoding="utf-8") as f:
                head += NL + f.read()
        who = "Bound to identity %s.\n\nsoul.md:\n%s\n\n%s" % (
            identity, core.wiki.read_text(os.path.join(folders[0], "soul.md")) or "(none)",
            wiki_for_prompt(folders[0], text, rec.get("cwd")))
    else:
        who = "Bound to no identity. The identities:\n%s" % (basic.roster_text(basic.roster(ids)) or "(none yet)")
    if rec.get("agent"):
        who += ("\n\nThis transcript is a subagent's that an identity's session started: its `user:` lines are its "
                "instructions, not the user's. Give no `user` items.")
    user = NL.join(tagged("user.md", e) for e in core.wiki.memory_entries(core.shared_wiki(), "user")) or "(empty)"
    gone = learnlog.forgotten_shown(ids[identity] if identity else None)
    opened = opened_pages(identity, text) if identity else ""
    if opened:
        opened = "## Pages the session opened\n\n%s\n\n" % opened
    if identity:
        near = identity_pages(identity, text, skip=re.findall(r"^### (\S+\.md(?: \(team\))?)$", opened, re.M))
        if near.startswith("## The identity's pages"):  # every page whole: the opened ones are in it
            opened = ""
        opened += near
        for team in folders[1:]:
            opened = "## Team memory\n\n%s\n\n%s\n\n%s" % (
                TEAM_NOTE % identity, wiki_for_prompt(team, text, rec.get("cwd")), opened)
    out = "%s\n\n## Session\n\n%s\n\n## The identity\n\n%s\n\n%s## user.md\n\n%s\n" % (head, text, who, opened, user)
    if gone:
        out += ("\n## Forgotten\n\nThe user asked to forget these; never write them, or the same fact in other words, to "
                "memory or the journal:\n%s\n" % NL.join("- %s [f:%s]" % (f["text"], f["tag"]) for f in gone))
        said, began = learnbase.parse_stamp(rec.get("said")), learnbase.parse_stamp(rec.get("began"))
        for whole, end in (("All", said), ("Part", began)):
            since = [f["tag"] for f in gone if end is not None and (learnbase.parse_stamp(f.get("time")) or 0) >= end
                     and (whole == "All" or said is not None and (learnbase.parse_stamp(f.get("time")) or 0) < said)]
            if since:
                out += "\n%s of this session was said before the user forgot %s: %s.\n" % (
                    whole, ", ".join("[f:%s]" % x for x in since), "it does not teach them again, whatever it says"
                    if whole == "All" else "what it says before that does not teach them again")
    return out


# ---------------------------------------------------------------- an extraction

def cmd_extract(args):
    session = args.session
    if not basic.read_session(session):
        return core.fail("no transcript known for session %s" % session)
    if not core.try_lock("learn-" + session):
        return 0  # another extraction of this session is running
    try:
        code = extract_locked(session)
    finally:
        core.unlock("learn-" + session)
    curator.sync_teams()
    return 1 if code else 0


def cmd_apply():
    code = curator.apply_queue()
    curator.sync_teams()
    return code


def identity_lock_name(ident):
    """The lock one identity's extractions take in turn, by its id (`_shared`: sessions bound to no identity)."""
    return "learn-identity-" + (ident or "_shared")


USELESS, NOT_ASKED = 2, 3  # extract_locked's exit codes for a paid call that gave nothing, and for no call at all


def extract_locked(session, identity_wait=learner.TIMEOUT + learner.CLAUDE_WAIT + 30, asking=None, claude_wait=None):
    """The extraction of `cmd_extract`, for a caller that holds the `learn-<session>` lock. `asking()`, the catch-up's, is
    called right before the model is, so not for a part that needs no call; with it a part that is too short, or met
    while learning is paused, stays unread. `claude_wait`: start_claude's `wait`.

    The extractor's prompt, its model call and the curator run under the session's identity's lock
    (identity_lock_name), waited for up to `identity_wait` seconds: an extraction starts from what the identity's last
    one wrote, so two sessions of one identity never both add the same fact in their own words (seen live:
    three sessions of one identity, done at once, each added the test command). Not taken in time (another
    extraction of the identity hangs), the part stays unread for the next try."""
    rec = basic.read_session(session)  # under the lock: the offset the last extraction left
    if not rec or not rec.get("transcript"):
        return core.fail("no transcript known for session %s" % session)
    try:
        lines, new_offset = transcripts.read_new(rec["transcript"], int(rec.get("offset") or 0))
    except (IOError, OSError) as e:
        learnbase.note("extract %s: cannot read the transcript: %s" % (session, e))
        return core.fail("cannot read the transcript: %s" % e)
    try:
        hidden = transcripts.earlier_private(rec["transcript"], int(rec.get("offset") or 0))
    except (IOError, OSError):
        hidden = set()
    text = transcripts.cap_newest("\n".join(transcripts.condense(lines, hidden)))
    meta = transcripts.transcript_meta(lines)
    if rec.get("identity") and core.team_link(core.identity_name(rec["identity"]) or ""):
        meta["cwds"] = transcripts.transcript_folders(lines)
    cfg = learnbase.settings()
    if cfg["problem"]:  # which folders are excluded is not known: the part stays unread until config.json is fixed
        learnbase.note("extract %s waits: config.json %s" % (session, cfg["problem"]))
        return 0
    off = learnbase.learning_off(meta["cwd"] or rec.get("cwd"), cfg)
    short = len(text.strip()) < int(cfg.get("min_chars") or 0)
    if asking and (cfg.get("enabled") is False or short and not off):
        return 0
    if off or short:
        if off:
            learnbase.note("extract %s skipped: %s" % (session, off))
        basic.touch_session(session, offset=new_offset, failed_at=None)  # this part is never read
        return curator.apply_queue()
    spent = learnbase.over_budget()
    if spent is not None:
        learnbase.note("extract %s skipped: today's extractions cost $%.2f, learn.daily_usd is reached" % (session, spent))
        wait_for_more(session, rec)  # a later day may read this part
        capped = os.path.join(learnbase.learn_dir(), "capped-%s" % time.strftime("%Y-%m-%d"))
        if not os.path.exists(capped):  # the learned line says it once a day
            try:
                io.open(capped, "w").close()
            except (IOError, OSError):
                pass
            learnbase.tell(session, u"learning paused for today: extractions cost $%.2f (learn.daily_usd)" % spent)
        return 0
    if text.strip() and learner.limited():
        return 0  # the offset stays: a hook or a later session's catch-up reads it after the reset
    if text.strip() and meta["cwd"]:  # where the session ran: a fact's files are relative to its repository
        text = "session folder: %s%s\n%s" % (meta["cwd"], " (git branch %s)" % meta["branch"] if meta["branch"] else "",
                                             text)
    if not text.strip():
        basic.touch_session(session, offset=new_offset, failed_at=None)
        return curator.apply_queue()
    lock = identity_lock_name(rec.get("identity"))
    if not core.wait_lock(lock, identity_wait):
        learnbase.note("extract %s waits: another extraction for %s held its lock over %d s"
                       % (session, rec.get("identity") or "the shared wiki", identity_wait))
        return core.fail("learn extract: another extraction of the same identity is running")
    try:
        if asking:
            asking()
        return extract_turn(session, dict(rec, said=meta.get("said"), began=meta.get("began")), text, meta, new_offset,
                            {} if claude_wait is None else {"wait": claude_wait})
    finally:
        core.unlock(lock)


def wait_for_more(session, rec):
    """The offset stays, and the Stop hook waits for `every_kb` more of the transcript before it tries again."""
    try:
        basic.touch_session(session, failed_at=os.path.getsize(rec["transcript"]))
    except (IOError, OSError):
        pass


def extract_turn(session, rec, text, meta, new_offset, how):
    """extract_locked's model call and curator, under the identity's lock."""
    began = time.time()
    try:
        answer = learner.run_model(build_prompt(rec, text), session, **how)
    except learner.LimitReached as e:  # no failure of learning, and Claude Code tells the user itself: the part waits
        until = learner.limit_end(str(e), time.time())
        core.write_json_atomic(learner.limit_path(), {"until": until})
        learnbase.note("extract %s waits until %s: %s" % (session, time.strftime("%Y-%m-%d %H:%M", time.localtime(until)), e))
        return NOT_ASKED
    except RuntimeError as e:
        learnbase.note("extract %s failed: %s" % (session, e))
        learnbase.set_failed(str(e), began, missing=isinstance(e, learner.NotStarted))
        if not isinstance(e, learner.NotStarted):  # a call that ran and gave nothing useful was billed
            wait_for_more(session, rec)
        core.fail("learn extract: %s" % e)  # the offset stays: the next try reads it again
        return NOT_ASKED if isinstance(e, learner.NotStarted) else 1 if isinstance(e, learner.Refused) else USELESS
    learnbase.set_failed(None)
    if answer["items"] or answer["journal"]:
        os.makedirs(learnbase.queue_dir(), exist_ok=True)
        name = "%s-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), session)
        # a bound session's: its identity's id; else the model's pick. A journal alone names no identity: it never
        # makes one (choose_identity keeps the session's own)
        pick = rec.get("identity") or (answer.get("identity") if answer["items"] else None)
        core.write_json_atomic(os.path.join(learnbase.queue_dir(), name),
                              {"session": session, "identity": pick,
                               "items": answer["items"], "journal": answer["journal"], "meta": meta})
    basic.touch_session(session, offset=new_offset, failed_at=None)
    return curator.apply_queue()
