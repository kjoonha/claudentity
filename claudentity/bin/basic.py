"""Any Claude Code session works as an identity. `claudentity be` binds a session to an identity,
`claudentity hook session-start` hands a session its identity's snapshot, or the roster to choose from."""
import io
import json
import re
import os
import subprocess
import sys
import time

import core
import files

LOCK_WAIT = 60  # seconds `claudentity be` waits for a running extraction of the session before it rebinds


def sessions_dir():
    return os.path.join(core.claudentity_home(), "sessions")


def session_path(session):
    return os.path.join(sessions_dir(), "%s.json" % session)


def read_session(session):
    rec = core.read_json(session_path(session), None)
    return rec if isinstance(rec, dict) else None


def write_session(session, rec):
    """Atomic, like the wikis' files: a hook and a command may write at the same time."""
    path = session_path(session)
    files.write_text_atomic(path, json.dumps(rec, ensure_ascii=False, indent=2) + "\n")


SESSION_WAIT = 10  # seconds a session record's writer waits for another's (each holds it for one read and write)


def touch_session(session, **fields):
    """Create the session's record or refresh the given fields; the rest is kept. Under the `sessions` lock: the
    extractor writes `offset` while a hook or `be` writes another field, and neither may lose the other's."""
    with core.locked("sessions", SESSION_WAIT):
        rec = read_session(session) or {"identity": None, "transcript": None, "offset": 0,
                                        "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
        rec.update(fields)
        write_session(session, rec)
    return rec


def bind_session(session, ident):
    """Bind `session` to the identity with id `ident`, and start what its prompts show of the identity's learning (learned.log) here:
    what it learns from now on, in other sessions, comes with the next prompt (the snapshot holds what came before)."""
    import learn  # imports this module: not at the top
    rec = touch_session(session, identity=ident)
    write_seen(session, learn.learned_size())
    drop_old_seen()
    return rec


def drop_old_seen(now=None):
    """Remove the .seen markers of sessions gone for SEEN_DAYS (one file per session ever bound otherwise stays).
    A session that comes back later starts again at the log's end."""
    end = (time.time() if now is None else now) - SEEN_DAYS * 86400
    try:
        names = [n for n in os.listdir(sessions_dir()) if n.endswith(".seen")]
    except OSError:
        return
    for n in names:
        path = os.path.join(sessions_dir(), n)
        try:
            if os.path.getmtime(path) < end:
                os.remove(path)
        except OSError:
            pass


def set_transcript(session, path):
    """Record the session's transcript; a new file (resume, clear) is read from its start."""
    if not isinstance(path, str) or not path:
        return  # a hook without a transcript path keeps the one recorded
    old = read_session(session)
    if old and old.get("transcript") == path:
        return  # unchanged: no write, so a hook on every turn does not race the extractor's offset
    if old:
        touch_session(session, transcript=path, offset=0, failed_at=None)
    else:
        touch_session(session, transcript=path)


def folder_key(path):
    """`path` as learn.exclude compares it: absolute, ~ expanded, normalized."""
    return core.normalize_path(os.path.abspath(os.path.expanduser(core.native_path(str(path).strip()))))


PEEK_INDEX_LINES = 12  # of each other identity's index.md a bound session starts with


def roster(ids):
    """[(name, soul line)] of the identities `ids` (core.identities())."""
    return [(name, core.wiki.soul_about(core.identity_wiki_path(name)) or "") for name in sorted(ids)]


def roster_text(rows):
    return "\n".join("- %s: %s" % (n, about) if about else "- %s" % n for n, about in rows)


# the id, not the name, says whose subagent it is: a rename while it runs does not lose its learning
PREAMBLE = "You work as the identity %s (id %s): its soul and memory follow. Work as yourself, with them."
PREAMBLE_RE = re.compile(r"You work as the identity [^\s:]+ \(id ([0-9a-f]{12})\): its soul and memory follow\.")


NO_WIKI_EDITS = "claudentity files what you learn into the wikis after you finish: do not edit the wiki files yourself."


def recall_note(command):
    """How a session searches what claudentity keeps beyond its snapshot."""
    return ("When the snapshot does not answer something the identities may know (a page you were not given, another identity's "
            "area, what earlier sessions did and left open), search before asking the user: `%s recall <words>` "
            "prints the matching memory entries, page lines and sessions' journal, read-only. Search with the words the "
            "wiki would use (identifiers, commands, file names, and English terms when it is written in English); "
            "`--since 7d` keeps what was learned or done in the last 7 days." % command)


def bound_note(command):
    """What a session bound to an identity is told beside its snapshot."""
    return (NO_WIKI_EDITS + " When the user names a different identity, run it as a subagent: `%s be <identity> --subagent` "
            "prints a preamble; put it, as printed, at the top of the Agent prompt. " % command) + recall_note(command)


def claudentity_command():
    # the interpreter running this: `python3` may be a stub that fails (Windows Store alias)
    return '"%s" "%s/bin/claudentity.py"' % (sys.executable.replace("\\", "/"), core.plugin_root().replace("\\", "/"))


def preamble(identity):
    return (PREAMBLE % (identity, core.identities()[identity])) + " " + NO_WIKI_EDITS + "\n\n" + core.memory_snapshot(identity, soul=True, cwd=os.getcwd())


def file_before_switch(session, rec):
    """What the session did as its old identity is extracted (as `claudentity learn extract --session`) before it
    is bound to another identity, so the old identity's wiki gets it. An extraction of the session that runs
    already is waited for (up to LOCK_WAIT seconds), then this one runs under its lock: what the old
    identity learned is never filed under the new one. A failure leaves the offset: not fatal."""
    try:
        size = os.path.getsize(rec.get("transcript") or "")
    except OSError:
        return  # no transcript (never one, or Claude Code's cleanup took it): nothing to extract
    held, learn = False, None
    try:
        if size <= int(rec.get("offset") or 0):
            return
        import learn  # imports this module: not at the top
        name = "learn-" + session
        held = core.wait_lock(name, LOCK_WAIT)
        if held:
            learn.extract_locked(session, identity_wait=LOCK_WAIT)
    except Exception as e:  # noqa: BLE001 - the rebind goes on; the failure is kept as feedback
        core.log_crash("extraction before an identity switch", e)
    finally:
        if held:
            core.unlock("learn-" + session)
    for name, cwd in learn.teams_changed() if learn else ():
        spawn_sync(name, cwd)  # the user waits for this command: not for the network


def cmd_be(args):
    if args.none:
        if args.identity or args.subagent or not args.session:
            return core.fail("usage: claudentity be --none --session <id>")
        touch_session(args.session, identity=None)
        print(json.dumps({"session": args.session, "identity": None}))
        return 0
    if not args.identity or bool(args.session) == bool(args.subagent):
        return core.fail("usage: claudentity be <identity> --session <id> | claudentity be <identity> --subagent | claudentity be --none --session <id>")
    ids = core.identities()
    if args.identity not in ids:
        return core.fail("no identity %s; the identities: %s" % (args.identity, ", ".join(sorted(ids)) or "(none)"))
    if args.subagent:
        print(json.dumps({"identity": args.identity, "preamble": preamble(args.identity)}, ensure_ascii=False))
        return 0
    rec = read_session(args.session) or {}
    if rec.get("identity") and rec["identity"] != ids[args.identity]:
        file_before_switch(args.session, rec)
    bind_session(args.session, ids[args.identity])
    print(json.dumps({"session": args.session, "identity": args.identity, "note": bound_note(claudentity_command()),
                      "snapshot": core.memory_snapshot(args.identity, soul=True, cwd=rec.get("cwd") or os.getcwd())},
                     ensure_ascii=False))
    return 0


def start_context(session, source, ids=None):
    """The text a session starts with, or None. A session bound to a removed identity starts as an unbound one. Folders
    that share an id are said in one line at the end."""
    ids = core.identities() if ids is None else ids
    problems = core.id_problems()
    text = start_text(session, source, ids)
    return text + "\n\nclaudentity: %s." % "; ".join(problems) if problems else text


def start_text(session, source, ids):
    """start_context's text, without the id problems."""
    rec = read_session(session) or {}
    bound = core.identity_name(rec.get("identity"), ids)
    rows = roster(ids)
    command = claudentity_command()
    if bound:
        others = [(n, *core.identity_folders(n)) for n, _ in rows if n != bound]
        peek = ("\n\n%s\nWhen the user's request reaches another identity's area, read the pages of its index that fit "
                "(`%s wiki read <page> --wiki <identity>`), read-only: never edit another identity's wiki. Tell the user in "
                "one line, in the user's language, which identity's page you read." % (
                    core.wiki.identity_wikis_block(others, limit=PEEK_INDEX_LINES).strip(), command)) if others else ""
        rules = core.rules_block(bound)
        return ("You are working as the identity %s (session id %s, session start: %s).\n\n%s\n\n"
                "Identities (claudentity):\n%s%s\n\n"
                "When the user names a different identity, run it as a subagent: `%s be <identity> --subagent` prints "
                "a preamble to put at the top of the Agent prompt. %s%s" % (
                    bound, session, source,
                    core.memory_snapshot(bound, soul=True, cwd=rec.get("cwd"), rules=False),
                    roster_text(rows), peek,
                    command, recall_note(command), ("\n\n" + rules) if rules else ""))
    if not rows:
        return "claudentity session id: %s" % session
    return (
        "Identities (claudentity; each has a soul and a memory that grows):\n%s\n\n"
        "This session (id %s) is not bound to an identity. Judge from the nature of the user's request, "
        "never from the folder alone, which identity fits. Prefer an existing identity; make none here. "
        "If one fits, before working run `%s be <identity> --session %s`, read the note and snapshot it prints "
        "and work with that soul and memory, and tell the user in one line, in the user's language, "
        "which identity you work as. If none fits, work as usual. "
        "If the user asks you to work as an identity, bind it with `%s be <identity> --session %s`."
        % (roster_text(rows), session, command, session, command, session))


def spawn(*words):
    """`claudentity <words>`, detached: the caller returns at once, it runs on."""
    cmd = [sys.executable, os.path.join(core.plugin_root(), "bin", "claudentity.py")] + list(words)
    # close_fds: the hook's stdout pipe must not stay open in the detached process
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def spawn_extract(session):
    """`claudentity learn extract` for `session`, detached: the model call runs on after the hook."""
    spawn("learn", "extract", "--session", session)


SYNC_EVERY = 60  # seconds after a team's sync in which no other one is started, unless the caller says `now`


def spawn_sync(name, cwd, now=False):
    """`claudentity team sync` for identity `name`, whose user works in the folder `cwd`, detached. Nothing for an identity
    without a team. Never raises: what is not sent now goes with the next sync."""
    try:
        ident = core.identities().get(name)
        if not ident or not core.team_link(name):
            return
        import learn  # imports this module: not at the top
        last = learn.parse_stamp(core.user_json(os.path.join(core.team_dir(ident), "status.json")).get("synced"))
        if now or last is None or not 0 <= time.time() - last < SYNC_EVERY:
            spawn("team", "sync", name, *(["--cwd", str(cwd)] if cwd else []))
    except (OSError, core.StateError) as e:
        core.log_crash("starting a team's sync", e)


def grown_enough(session):
    """Whether the transcript holds `learn.every_kb` KB or more past the extracted offset: a stat, no model."""
    import learn  # imports this module: not at the top
    rec = read_session(session) or {}
    try:
        size = os.path.getsize(rec.get("transcript") or "")
    except OSError:
        return False
    offset = int(rec.get("offset") or 0)
    if size < offset:  # the file was replaced: it is read from its start
        offset = 0
    cfg = learn.settings()
    # nothing read yet: the first extraction comes sooner, so a session sees what claudentity keeps while it runs
    need = float(cfg["first_kb"] if offset == 0 and cfg.get("first_kb") else cfg["every_kb"]) * 1024
    failed = int(rec.get("failed_at") or 0)  # the size a call that answered nothing useful was made at
    if 0 < failed <= size and size - failed < need:
        return False  # it would read nearly what failed before: not paid for again every turn
    return size - offset >= need


PROMPT_FACTS = 10  # the newest facts one prompt carries
SEEN_DAYS = 30  # a session's .seen marker not written for this long goes when another session binds


def seen_path(session):
    return os.path.join(sessions_dir(), "%s.seen" % session)


def read_seen(session):
    """The learned.log offset the session's prompts have shown up to, or None. A file of its own, apart from the
    record the extractor writes: binding sets it, the prompt hook moves it on every prompt."""
    try:
        with io.open(seen_path(session), encoding="utf-8") as f:
            return int(f.read().strip())
    except (IOError, OSError, ValueError):
        return None


def write_seen(session, offset):
    path = seen_path(session)
    files.write_text_atomic(path, "%d\n" % offset)


def prompt_context(session):
    """Print what the session's identity learned in other sessions since this session last looked. A session
    that has not looked yet starts at the end of the log."""
    import learn  # imports this module: not at the top
    rec = read_session(session) or {}
    ident = rec.get("identity")
    if not ident:
        return
    identity = core.identity_name(ident)  # once: a prompt hook runs before every prompt
    if not identity:
        return
    seen, size = read_seen(session), learn.learned_size()
    if seen is None or seen > size:  # not looked yet, or the log was cut: start at its end
        write_seen(session, size)
        return
    lines, end = learn.read_learned(seen)
    if end == seen:
        return
    write_seen(session, end)
    own = (session, session + "-agent-")  # this session and its own subagents
    mine = [r for r in lines
            if r.get("identity") == ident and not (r.get("session") == own[0] or str(r.get("session") or "").startswith(own[1]))]
    facts = [r["text"] for r in mine if r.get("action") != "remove"]
    gone = [r["text"][len("removed: "):] if r["text"].startswith("removed: ") else r["text"]
            for r in mine if r.get("action") == "remove"]
    if facts or gone:
        parts = []
        if facts:
            parts.append("claudentity: your identity %s learned this in another session:\n%s" % (
                identity, "\n".join("- %s" % t for t in facts[-PROMPT_FACTS:])))
        if gone:  # a removal is no rule: it says a line was dropped as untrue
            parts.append("claudentity: no longer true, removed from your identity %s's wiki in another session:\n%s" % (
                identity, "\n".join("- %s" % t for t in gone[-PROMPT_FACTS:])))
        text = "\n".join(parts)
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": text}}, ensure_ascii=False))


FIRST_CHARS = 1500  # of the wiki lines a session's first prompt brings beside it
FIRST_LINES = 8
FIRST_MIN = 0.3  # words alone: a line's confidence (recall.Lexical) below this is not brought
FIRST_MIN_FUSED = 0.5  # with embeddings: only a line both rankings found (first in one alone is 0.5)
FIRST_UNCACHED = 0.1  # with more of the lines than this not encoded yet, the first prompt uses words alone
FIRST_QUERY = 2000  # characters of the prompt searched with


def first_prompt_context(session, prompt):
    """On a bound session's first prompt, print the lines of its identity's wiki (and the shared wiki) that fit the
    prompt and that its snapshot did not show: memory.md has no cap, so the snapshot shows only part of it,
    and agents seldom search by themselves. Once per session (its record keeps `first_recall`)."""
    import learn  # imports this module: not at the top
    rec = read_session(session) or {}
    text = " ".join(str(prompt or "").split())[:FIRST_QUERY]
    if not rec.get("identity") or rec.get("first_recall") or not text:
        return
    identity = core.identity_name(rec["identity"])
    if not identity:
        return
    touch_session(session, first_recall=True)
    w = core.wiki
    shown = set()
    for lines in [m[1] for m in w.memories_shown(*core.identity_folders(identity), cwd=rec.get("cwd"))] + [
            w.memory_shown(core.shared_wiki(), rec.get("cwd"))[0]]:
        shown.update(" ".join(l[2:].split()) for l in lines)
    docs = [d for d in learn.recall_docs([identity], journal=False, standing=False) if d.text not in shown]
    import recall  # the prompt waits for this hook: encoding the wiki here would hold it for seconds
    fused = False
    try:
        import embed
        fused = embed.available() and embed.uncached([recall.passage_text(d) for d in docs]) <= FIRST_UNCACHED * len(docs)
    except Exception as e:  # noqa: BLE001 - words alone then
        core.log_crash("first prompt: embeddings", e)
    lines, used = [], 0
    for i, conf in (recall.hybrid(docs, text, FIRST_LINES, meaning=fused) if docs else []):
        if conf <= FIRST_MIN_FUSED if fused else conf < FIRST_MIN:
            continue
        line = "- %s: %s" % (docs[i].rel, docs[i].text)
        if used + len(line) > FIRST_CHARS:
            continue
        lines.append(line)
        used += len(line) + 1
    if lines:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": (
            "claudentity: lines of identity %s's wikis that may fit this request, beyond the snapshot (a page whole: "
            "`wiki read <page> --wiki <identity>`):\n%s" % (identity, "\n".join(lines)))}}, ensure_ascii=False))


def subagent_identity(path):
    """The id of the identity a subagent works as: named by the `claudentity be --subagent` preamble opening its first
    prompt."""
    try:
        with io.open(path, encoding="utf-8") as f:
            for raw in f:
                try:
                    msg = json.loads(raw).get("message") or {}
                except ValueError:
                    continue
                if msg.get("role") != "user":
                    continue
                content = msg.get("content")
                if isinstance(content, list):
                    content = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
                m = PREAMBLE_RE.search(content if isinstance(content, str) else "")
                return m.group(1) if m else None  # the first user message decides
    except (IOError, OSError):
        pass
    return None


def subagent_stop(session, data, ids=None):
    """A subagent that worked as an identity learns into that identity, under a session record of its own."""
    path, agent = data.get("agent_transcript_path"), data.get("agent_id")
    if not isinstance(path, str) or not path or not isinstance(agent, str) or not agent:
        return
    ident = subagent_identity(path)
    if not ident or ident not in (core.identities() if ids is None else ids).values():
        return
    sub = "%s-agent-%s" % (session, agent)
    touch_session(sub, identity=ident, agent=True)
    set_transcript(sub, path)
    spawn_extract(sub)


def cmd_hook(args):
    session = None
    try:
        if os.environ.get("CLAUDENTITY_LEARNER") == "1":
            return 0
        data = json.loads(core.stdin_text() or "{}")
        session = data.get("session_id")
        if not isinstance(session, str) or not session:
            return 0
        pending = core.migrate_once(0)
        if pending:  # nothing else runs on records half moved over; a session start says so in one line
            if args.event == "session-start":
                print(json.dumps({"systemMessage": "%s (%s; it is off until then)" % (" ".join(pending.split()), core.UPDATING)},
                                 ensure_ascii=False))
            return 0
        cwd = data.get("cwd") if isinstance(data.get("cwd"), str) and data.get("cwd") else None
        if args.event == "prompt":  # every prompt of every session: the cheap checks first, in there
            prompt_context(session)
            return 0
        if args.event == "first-prompt":  # the mod calls it once per bound session, with the prompt's text
            first_prompt_context(session, data.get("prompt"))
            return 0
        ids = core.identities()  # read once: nothing below changes them
        own = read_session(session) or {}
        if cwd and own.get("cwd") != cwd:
            own = touch_session(session, cwd=cwd)  # where it works: learn.exclude reads it
        if args.event == "subagent-stop":
            subagent_stop(session, data, ids)
            return 0
        if args.event != "session-start":  # pre-compact, session-end, stop
            if isinstance(data.get("transcript_path"), str):
                set_transcript(session, data["transcript_path"])
            import learn  # imports this module: not at the top
            if learn.learning_off(cwd or own.get("cwd")):
                return 0  # paused, or an excluded folder: no extractor starts at all
            if args.event != "stop" or grown_enough(session):
                spawn_extract(session)
            return 0
        set_transcript(session, data.get("transcript_path"))
        text = start_context(session, str(data.get("source") or ""), ids)
        if text:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                     "additionalContext": text}}, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 - a hook runs in every session; it must never break one
        core.log_crash("claudentity hook %s" % args.event, e)
        if args.event == "session-start" and isinstance(session, str) and session:
            # the session goes on without claudentity: the user is told why, once, at its start (the feedback
            # log alone is never seen, and cannot be written when the home is what failed)
            print(json.dumps({"systemMessage": "claudentity is off in this session: %s: %s" % (
                type(e).__name__, " ".join(str(e).split())[:300])}, ensure_ascii=False))
    return 0


def add_parser(sub):
    be = sub.add_parser("be", help="bind a session to an identity")
    be.add_argument("identity", nargs="?")
    be.add_argument("--none", action="store_true", help="unbind the session")
    be.add_argument("--session")
    be.add_argument("--subagent", action="store_true", help="print the preamble to run the identity as a subagent")
    be.set_defaults(func=lambda args: cmd_be(args))
    hook = sub.add_parser("hook", help="the plugin's hooks")
    hook.add_argument("event", choices=["session-start", "pre-compact", "session-end", "stop", "prompt", "first-prompt", "subagent-stop"])
    hook.set_defaults(func=lambda args: cmd_hook(args))
    import learn  # imports this module: not at the top
    learn.add_parser(sub)
