"""The catch-up: a session start learns what earlier sessions left unread (a closed terminal, a SessionEnd cut off)."""
import os
import time

import basic
import core
import curator
import extractor
import files
import learnbase
import learner
import transcripts

CATCH_UP_DAYS = 7  # what was said longer ago than this is left alone
CATCH_UP_CALLS = 3  # model calls the catch-ups may make ...
CATCH_UP_EVERY = 3600  # ... in this many seconds: many sessions left, or many starts, are no burst of calls
CATCH_UP_TRIES = 3  # calls paid for one part that gives no useful answer


def mark_read(session):
    """What `session`'s transcript holds by now counts as read: said while learning was paused or in an excluded folder,
    it is not learned later either."""
    if not core.try_lock("learn-" + session):
        return  # an extraction runs: it moves the offset itself
    try:
        rec = basic.read_session(session) or {}
        size = os.path.getsize(rec.get("transcript") or "")
        if size > int(rec.get("offset") or 0):
            basic.touch_session(session, offset=size, failed_at=None)
    except (OSError, TypeError, ValueError):
        pass  # no transcript: nothing to read later
    finally:
        core.unlock("learn-" + session)


def known_sessions():
    try:
        return sorted(n[:-5] for n in os.listdir(basic.sessions_dir()) if n.endswith(".json"))
    except OSError:
        return []


def paused_path():
    return os.path.join(learnbase.learn_dir(), "paused")


def mark_unlearned(folder=None):
    """Before learning is on again, for the sessions in `folder` or (None) after a pause: they count as read (mark_read).
    After a pause only those written to since it began: what an earlier one left is still to be learned."""
    since = None if folder else learnbase.parse_stamp(core.wiki.read_text(paused_path()))
    for session in known_sessions():
        rec = basic.read_session(session) or {}
        # a subagent's record names no folder: it worked where its session did
        cwd = rec.get("cwd") or (basic.read_session(session.split("-agent-")[0]) or {}).get("cwd")
        try:
            if (not folder or learnbase.excluded(cwd, {"exclude": [folder]})) \
                    and (since is None or os.path.getmtime(rec.get("transcript") or "") >= since):
                mark_read(session)
        except (OSError, TypeError):
            continue


def left_unread(current, now):
    """[session] whose transcript holds a part no extraction read, the one written to longest ago first (so that what was
    said later is learned later), but after those that failed at no cost less often: one that always does holds up no
    other. No transcript is opened: one last written before catch_up_since, or as worth_a_call saw it when it was not worth
    one, is left out by its size and time. Not `current`, the session that starts (its own hooks read it, also when it was
    resumed), nor its subagents; not one at work, not one from long ago, not one bound to an identity that is gone."""
    ids, since, found = set(core.identities().values()), catch_up_since(), []
    for session in known_sessions():
        if session == current or session.startswith(current + "-agent-"):
            continue
        rec = basic.read_session(session) or {}
        try:
            st = os.stat(rec.get("transcript") or "")
            offset = int(rec.get("offset") or 0)
        except (OSError, TypeError, ValueError):
            continue  # no transcript, or Claude Code's cleanup took it
        tried = rec.get("catch_up") if isinstance(rec.get("catch_up"), dict) else {}
        tried = tried if tried.get("offset") == offset else {}
        if st.st_size == offset or st.st_mtime < since or rec.get("not_worth") == [st.st_size, st.st_mtime] \
                or not learnbase.CATCH_UP_IDLE <= now - st.st_mtime <= CATCH_UP_DAYS * 86400 \
                or rec.get("identity") and rec["identity"] not in ids \
                or tried.get("tries", 0) >= CATCH_UP_TRIES:
            continue
        found.append((tried.get("refused", 0), st.st_mtime, session))
    return [session for _, _, session in sorted(found)]


def catch_up_since_path():
    return os.path.join(learnbase.learn_dir(), "catch-up-since")


def catch_up_since():
    """When this home first caught up, in seconds: written down at its first session start, and nothing said before it is
    ever caught up on. An earlier claudentity left unread, with no mark, also what was said while learning was paused or in
    an excluded folder: that looks like a lost end. A time that cannot be read is written new; one in the future stays, and nothing is
    caught up on until then (every transcript was last written before it): a clock that is behind for one start would
    else open up what was said before the update (`learn status` says it: catch_up_stopped)."""
    path = catch_up_since_path()
    since = learnbase.parse_stamp(core.read_text(path).strip())
    if since is None:
        files.write_text_atomic(path, core.wiki.stamp())
        since = int(time.time())
    return since


def catch_up_stopped():
    """What `learn status` says when catch-up-since is in the future, else None."""
    text = core.read_text(catch_up_since_path()).strip()
    if (learnbase.parse_stamp(text) or 0) <= time.time():
        return None
    return ("the ends of cut-off sessions are not caught up on until %s: %s is in the future. Set the PC's clock right; if it "
            "is right, delete that file" % (text, catch_up_since_path().replace("\\", "/")))


def worth_a_call(session, now):
    """Whether the unread part of `session` is one to ask the model about: long enough (a shorter one waits for what follows),
    all of it said since catch_up_since, and the newest of it in the last CATCH_UP_DAYS, by the messages' own times (a
    copied or restored transcript looks new). One that is not is noted in the session's record (`not_worth`), for
    left_unread."""
    rec = basic.read_session(session) or {}
    try:
        st = os.stat(rec["transcript"])
        lines, _ = transcripts.read_new(rec["transcript"], int(rec.get("offset") or 0))
    except (KeyError, OSError):
        return False  # gone meanwhile
    meta = transcripts.transcript_meta(lines)
    began, said = learnbase.parse_stamp(meta.get("began")), learnbase.parse_stamp(meta.get("said"))
    if began is not None and began >= catch_up_since() and now - said <= CATCH_UP_DAYS * 86400:
        text = "\n".join(transcripts.condense(lines)).strip()  # after the times: a megabyte of text takes a second
        if text and len(text) >= int(learnbase.settings().get("min_chars") or 0):
            return True
    basic.touch_session(session, not_worth=[st.st_size, st.st_mtime])
    return False


def catch_up_path():
    return os.path.join(learnbase.learn_dir(), "catch-up.json")


def catch_up_calls(now):
    """When the catch-ups of the last CATCH_UP_EVERY seconds asked the model. A time in the future counts (the clock was put
    back), but not one a day off: it would hold them up for as long."""
    calls = core.user_json(catch_up_path()).get("calls")
    return [t for t in (calls if isinstance(calls, list) else []) if isinstance(t, (int, float)) and -86400 < now - t < CATCH_UP_EVERY]


def cmd_catch_up(args):
    """`claudentity learn catch-up`, which a session start (`--session`) starts in the background: the end of a session is
    lost when its SessionEnd hook did not run or was cut off (a closed terminal, a busy PC), so what earlier sessions left
    unread is extracted now, one at a time."""
    if learnbase.settings().get("enabled") is False or not core.try_lock("learn-catch-up"):
        return 0  # paused; or another start's catch-up is at it
    try:
        for session in left_unread(args.session, time.time()):
            now = time.time()
            if learnbase.settings().get("enabled") is False or len(catch_up_calls(now)) >= CATCH_UP_CALLS \
                    or learnbase.over_budget() is not None or learner.limited():
                break  # the rest waits for a later start
            if worth_a_call(session, now) and not catch_up_one(session):
                break  # what failed for one most likely fails for the next; the next run begins with another
    finally:
        core.unlock("learn-catch-up")
    curator.sync_teams()
    return 0


def catch_up_one(session):
    """Extract what `session` left unread. False when the extraction failed."""
    name = "learn-" + session
    if not core.try_lock(name):
        return True  # its own extraction runs

    def asking():  # before the call: one that is cut off counts too
        now = time.time()
        core.write_json_atomic(catch_up_path(), {"calls": catch_up_calls(now) + [now]})
    try:
        before = catch_up_calls(time.time())
        code = extractor.extract_locked(session, asking=asking)
        if code == extractor.NOT_ASKED:
            core.write_json_atomic(catch_up_path(), {"calls": before})
        elif code:
            rec = basic.read_session(session) or {}
            old = rec.get("catch_up") if isinstance(rec.get("catch_up"), dict) else {}
            old = old if old.get("offset") == rec.get("offset") else {"offset": rec.get("offset")}
            kind = "tries" if code == extractor.USELESS else "refused"
            basic.touch_session(session, catch_up=dict(old, **{kind: old.get(kind, 0) + 1}))
        return not code
    finally:
        core.unlock(name)
