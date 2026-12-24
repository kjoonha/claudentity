"""What every part of the learning stands on: its folder and settings, the curator log, what extractions cost, the notices a
session is shown, and the names its records go by."""
import calendar
import io
import json
import os
import re
import sys
import time

import basic
import core
import files
import prov

NL = chr(10)
BULLET = prov.BULLET
STUCK_AFTER = 300  # seconds claude must stay missing, from one extraction to a later one, before the user is told
CATCH_UP_IDLE = 1800  # seconds a transcript must be still: a session at work is read by its own hooks
# model: the extractor's; every_kb: transcript growth before the Stop hook extracts mid-session; first_kb: the
# same for a session's first extraction (so its first facts show while it runs); min_chars: a condensed session
# shorter than this asks no model (an empty or one-line session); daily_usd: no extraction once today's calls
# cost this much (0, the default: no cap); enabled: false pauses learning; exclude: folders whose sessions are never read
# journal_days: how long the journal (a few lines per extraction of what the session did) keeps a month's file (0: no journal)
LEARN_DEFAULTS = {"model": "sonnet", "every_kb": 200, "first_kb": 50, "min_chars": 150, "daily_usd": 0,
                  "enabled": True, "exclude": [], "journal_days": 90}


def learn_dir():
    return os.path.join(core.claudentity_home(), "learn")


def queue_dir():
    return os.path.join(learn_dir(), "queue")


def exclude_list(value):
    """`learn.exclude` as a list: a hand-written single path ("exclude": "/path") is a list of one."""
    return [value] if isinstance(value, str) else value if isinstance(value, list) else []


def is_number(value, kind=float):
    """Whether `value`, which the learning reads with `kind`, is 0 or more ("2" is, as it is read so; true is not)."""
    try:
        return not isinstance(value, bool) and 0 <= kind(value) < float("inf")
    except (TypeError, ValueError, OverflowError):
        return False


def is_none(value):
    """Whether `value` is one of the ways to write "none" for a number that is 0 then: null, false, "" and -1."""
    return value is None or value is False or isinstance(value, (str, int, float)) and str(value).strip() in ("", "-1", "-1.0")


# the numbers whose 0 means "none" (no cap, no size of its own for the first part, no least length, no journal), so that is_none's
# are 0 too. Not every_kb: its 0 reads a session after every turn
NONE_IS_0 = ("daily_usd", "first_kb", "min_chars", "journal_days")


def value_problem(user):
    """What is wrong with the values of config.json (`user`) that the learning goes by, or None: one it cannot read would
    drop what the user set, a folder never to be read or the daily cap. What can only mean "none" is no mistake (is_none; an
    empty entry of `exclude` is skipped), what may have been meant to stop something is one."""
    if not core.wiki_path_ok(user):
        return "has a mistake: wiki_path has to be a folder's path"
    learn = user.get("learn")
    if learn is None:
        return None
    if not isinstance(learn, dict):
        return 'has a mistake: learn has to be an object, as {"exclude": [], "daily_usd": 0}'
    exclude = learn.get("exclude")
    if not (exclude is None or isinstance(exclude, str)
            or isinstance(exclude, list) and all(top is None or isinstance(top, str) for top in exclude)):
        return "has a mistake: learn.exclude has to be a list of folders' paths"
    if not (learn.get("enabled") is None or isinstance(learn["enabled"], bool)):
        return "has a mistake: learn.enabled has to be true or false"
    for name, kind in (("daily_usd", float), ("every_kb", float), ("first_kb", float), ("min_chars", int), ("journal_days", int)):
        value = learn.get(name, 0)
        if not (is_number(value, kind) or name in NONE_IS_0 and is_none(value)):
            return "has a mistake: learn.%s has to be a number, 0 or more" % name
    model = learn.get("model", LEARN_DEFAULTS["model"])
    if not (isinstance(model, str) and model.strip()):
        return "has a mistake: learn.model has to be a model's name"
    return None


def config_problem():
    """What is wrong with config.json, after the file's name ("is not valid JSON (...)"), or None. While something is,
    nothing is learned (settings): which folders the user excluded, and the daily cap, may be in what cannot be read."""
    user, problem = core.read_config()
    return problem or value_problem(user)


def config_message(problem):
    """The whole of what the user is told of config_problem's `problem`."""
    return ("claudentity: %s %s. claudentity learns nothing until you fix it, as it cannot tell which folders you excluded or "
            "your daily limit; what sessions say until then waits, for 7 days at most." % (core.config_path().replace("\\", "/"), problem))


def mark_config():
    """config_problem, and learn/config-problem there while there is one: the mod looks for that file, so that a session
    without an identity starts no Python when all is well. None too for a file that is being saved: nothing is said of it,
    and what the last look left stays."""
    problem, path = config_problem(), os.path.join(learn_dir(), "config-problem")
    if problem == core.BLANK:
        return None
    try:
        if problem and not os.path.exists(path):
            os.makedirs(learn_dir(), exist_ok=True)
            io.open(path, "w").close()
        elif not problem and os.path.exists(path):
            os.remove(path)
    except (IOError, OSError):
        pass
    return problem


def settings():
    """LEARN_DEFAULTS with config.json's `learn` laid over them, its `exclude` a list. `problem`: config_problem's; learning
    is off then."""
    user, problem = core.read_config()
    problem = problem or value_problem(user)
    own = user.get("learn")
    out = dict(LEARN_DEFAULTS, **(own if isinstance(own, dict) else {}))
    out.update(exclude=exclude_list(out.get("exclude")), problem=problem)
    out.update((name, 0) for name in NONE_IS_0 if is_none(out[name]))
    if problem:
        out["enabled"] = False
    return out


def excluded(cwd, cfg=None):
    """The `learn.exclude` entry the folder `cwd` is in (or under), or None."""
    if not isinstance(cwd, str) or not cwd.strip():
        return None
    folder_key = basic.folder_key
    here = folder_key(cwd)
    for top in exclude_list((cfg or settings()).get("exclude")):
        if isinstance(top, str) and top.strip() and core.under(here, folder_key(top)):
            return top
    return None


def learning_off(cwd, cfg=None):
    """Why a session in folder `cwd` learns nothing, or None: config.json has a mistake, learning is paused, or the folder
    is excluded. `cfg`: settings', when read already. What a mistake keeps from being read waits (settings' `problem`); the
    other two are for good."""
    cfg = cfg or settings()
    if cfg.get("problem"):
        return "config.json %s" % cfg["problem"]
    if cfg.get("enabled") is False:
        return "learning is paused (learn.enabled is false)"
    top = excluded(cwd, cfg)
    return "the folder is excluded (learn.exclude: %s)" % top if top else None


def over_budget():
    """Today's extraction cost when it reached `learn.daily_usd`, else None."""
    try:
        cap = float(settings().get("daily_usd") or 0)
    except (TypeError, ValueError):
        cap = 0
    spent = cost_today()
    return spent if cap > 0 and spent >= cap else None


def note(text):
    """A line in learn/curator.log: what the curator dropped or could not do. One that cannot be written stops nothing."""
    try:
        os.makedirs(learn_dir(), exist_ok=True)
        with io.open(os.path.join(learn_dir(), "curator.log"), "a", encoding="utf-8", newline="\n") as f:
            f.write(u"%s %s\n" % (core.wiki.stamp(), " ".join(str(text).split())))
    except (OSError, ValueError):  # ValueError: half of a surrogate pair, which no file takes
        pass


def aside(what, fn, *args):
    """`fn(*args)`, a step that only tidies a list or words a note: its failure is logged and gives None, so that what
    has to follow a change of a wiki (its undo record, the forgotten list, the journal) always does."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - whatever it is, the change is made
        note("%s failed: %s: %s" % (what, type(e).__name__, e))
        return None


def first_line(text, limit=200):
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()[:limit]
    return ""


def short(text, limit=100):
    text = " ".join(BULLET.sub("", text).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def use_lock():
    """Let the sidecar's writers take the records lock unless this process holds it. Once per process: core.main."""
    def lock():
        return None if core.holds("records") else core.locked()
    core.wiki.LOCK = lock
    core.wiki.PROBLEM = lambda text: note(text)


SHARED = "shared"  # the shared wiki, for every identity (`--identity shared`; no identity is named so)


def parse_stamp(text):
    """Seconds since the epoch of a wiki.stamp() text, or None."""
    try:
        return calendar.timegm(time.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(text))[:64]


def notice_path(session, kind="notice"):
    return os.path.join(learn_dir(), "%s-%s" % (kind, safe_name(session)))


def set_notice(session, text):
    """The learned line's one-time text for a session: a file of its own, so it never races the session record's offset."""
    os.makedirs(learn_dir(), exist_ok=True)
    for kind, body in (("notice", text), ("noticed", "")):
        with io.open(notice_path(session, kind), "w", encoding="utf-8", newline="\n") as f:
            f.write(body)


def tell(session, text):
    """The learned line's one-time text for a session, which (unlike set_notice) leaves its first fact's notice to come."""
    try:
        os.makedirs(learn_dir(), exist_ok=True)
        with io.open(notice_path(session), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except (IOError, OSError):
        pass


def failed_path():
    return os.path.join(learn_dir(), "failed.json")


EXPIRED = re.compile(r"\b(login|session|token)\b[^.\n]{0,20}\bexpired\b", re.I)


def set_failed(error, began=None, missing=False):
    """The newest extraction's failure (None: it answered), for `learn status` and the learned line of later sessions:
    a learner that fails every time (a model claude does not know, a lost login) must not stay silent. `began`: when the
    failed one began: not kept when another has worked since. `missing`: claude was not there; `since` is when that began,
    with no extraction that worked, or failed in another way, in between."""
    now = time.time()
    try:
        with core.locked("failed", 10):
            if error is None:
                core.write_json_atomic(failed_path(), {"worked": now})
                return
            old = core.user_json(failed_path())
            if began is not None and began <= float(old.get("worked") or 0) <= now:
                return
            rec = {"at": core.wiki.stamp(), "error": first_line(error)}
            if EXPIRED.search(error):
                rec["untold"] = True  # Claude Code asks for the login itself
            if missing:
                rec.update(since=old.get("since") or now, last=now)
            core.write_json_atomic(failed_path(), rec)
    except (IOError, OSError, TypeError, ValueError, core.StateError):
        pass


def last_failure():
    rec = core.user_json(failed_path())
    return rec if rec.get("error") else None


def failure_text(rec):
    """"learning failed: ..." for the failure `rec` (last_failure's), else "". A claude that was not there is most
    likely one that updates itself, and there is nothing to do for the user: told once it is so for STUCK_AFTER."""
    if not rec or rec.get("untold") or rec.get("since") and rec.get("last", 0) - rec["since"] < STUCK_AFTER:
        return ""
    return u"learning failed: %s (claudentity learn status)" % first_line(rec["error"], 80)  # one row above the prompt


def failure_notice(session):
    """failure_text of the newest failure, once per session, else ""."""
    rec = last_failure()
    text = failure_text(rec)
    if not text:
        return ""
    marker = notice_path(session, "failnoticed")
    if core.wiki.read_text(marker) == rec.get("at"):
        return ""
    try:
        with io.open(marker, "w", encoding="utf-8", newline="\n") as f:
            f.write(str(rec.get("at")))
    except (IOError, OSError):
        return ""
    return text


FAILURE_DAYS = 7  # a failure is told in a session without an identity for so long: nobody learned again since (the mod has it too)


def sync_problem(identity, ident):
    """(what the line says while the last sync of the team of `identity` (id `ident`) is a failed one, the whole text)."""
    error = core.user_json(os.path.join(core.team_dir(ident), "status.json")).get("error") if core.team_link(identity) else None
    if not isinstance(error, str) or not error.strip():
        return "", ""
    import teamgit  # only for a team
    return "team sync failing: %s" % teamgit.reason(error), (
        "team %s: its last sync failed: %s. Work goes on; what was learned here goes with the next sync that works. "
        "/claudentity:team status shows it, /claudentity:team sync tries again" % (identity, " ".join(error.split()).rstrip(".")))


def lasting_problem(cwd, identity=None, ident=None):
    """(What the line above the prompt of a session in folder `cwd` says for as long as it is so, the whole text or ""), or
    ("", ""). config.json has a mistake. With an identity: the sync of its team fails. Without one: learning failed, in the last
    FAILURE_DAYS, and while it does no identity is ever made that could say it; nothing where nothing is learned."""
    mistake = mark_config()
    if mistake:
        return "config.json %s; nothing is learned until it is fixed" % mistake, config_message(mistake)
    if identity:
        return sync_problem(identity, ident)
    rec = last_failure()
    text, at = failure_text(rec), parse_stamp((rec or {}).get("at"))
    if not text or at is not None and time.time() - at > FAILURE_DAYS * 86400 or learning_off(cwd):
        return "", ""
    day = " on " + time.strftime("%Y-%m-%d", time.localtime(at)) if at is not None else ""
    return text.replace("learning failed", "learning failed" + day, 1), ""


def take_notice(session):
    path = notice_path(session)
    try:
        with io.open(path, encoding="utf-8") as f:
            text = f.read().strip()
        os.remove(path)
        return text
    except (IOError, OSError):
        return ""


COST_LOG_MAX = 256 * 1024  # bytes of cost.log kept (some two thousand extractions); its older half goes


def cost_path():
    return os.path.join(learn_dir(), "cost.log")


def add_cost(session, cost):
    """One line in learn/cost.log: what an extraction's model call cost. Over COST_LOG_MAX, only its newer half stays."""
    if not cost:
        return
    os.makedirs(learn_dir(), exist_ok=True)
    with core.locked("cost", 10):  # an append of another extractor must not fall between the trim's read and write
        with io.open(cost_path(), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"time": core.wiki.stamp(), "session": session, "cost": cost}) + u"\n")
        if os.path.getsize(cost_path()) > COST_LOG_MAX:
            with io.open(cost_path(), "rb") as f:
                f.seek(-(COST_LOG_MAX // 2), os.SEEK_END)
                tail = f.read()
            files.write_text_atomic(cost_path(), tail[tail.find(b"\n") + 1:])


def cost_sum(counts):
    """What the extractions whose cost.log row `counts` says yes to cost: the log's end only (it is bounded anyway)."""
    total = 0.0
    try:
        with io.open(cost_path(), "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - COST_LOG_MAX))
            data = f.read()
    except (IOError, OSError):
        return 0.0
    for l in data.split(b"\n"):
        try:
            r = json.loads(l.decode("utf-8"))
            if counts(r):
                total += float(r.get("cost") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
    return round(total, 4)


def cost_today():
    """What today's extractions cost, every session's together."""
    today = time.strftime("%Y-%m-%d")
    return cost_sum(lambda r: same_local_day(r.get("time"), today))


def cost_of_session(session):
    """What one session's extractions cost, on whatever day they ran."""
    return cost_sum(lambda r: r.get("session") == session)


def same_local_day(stamp, day):
    """Whether a UTC log stamp falls on local date `day` (a time.strftime("%Y-%m-%d") string)."""
    t = parse_stamp(stamp)
    return t is not None and time.strftime("%Y-%m-%d", time.localtime(t)) == day


def warn_shared_ids():
    """One line on stderr when identity folders share an id: they are left out, so what is shown lacks them."""
    problems = core.id_problems()
    if problems:
        sys.stderr.write("claudentity: %s; until then they are left out of this\n" % "; ".join(problems))


def pick_identity(name):
    """The identity `--identity` names, else the only identity there is; None (after the message) when it is neither."""
    identities = sorted(core.identities())
    if name == SHARED:
        return SHARED  # the shared wiki
    if name in identities or (not name and len(identities) == 1):
        return name or identities[0]
    core.fail("no identity %s" % name if name else "give --identity: the identities are %s" % (", ".join(identities) or "(none yet)"))
    return None


TEAM = "team"  # what a learned.log row names the wiki of its identity's team by


def team_owner(ident):
    """The owner (see forgotten) that stands for the team's wiki of the identity with id `ident`."""
    return "%s:%s" % (TEAM, ident)


def wiki_owner(ident, folder):
    """Whose the wiki `folder` is in the records of the identity with id `ident`: SHARED, its team's (team_owner), else
    `ident`."""
    def same(path):
        return os.path.normcase(os.path.normpath(path))
    if core.wiki.is_team(folder):
        return team_owner(ident)
    return SHARED if same(folder) == same(core.shared_wiki()) else ident


def record_id(identity):
    """What the records name identity `identity` (a name, or SHARED) by: its id, or SHARED; None when there is no such
    identity any more. A command names it before it takes the records lock: it looks again under the lock, which a
    rename and a remove take too."""
    return SHARED if identity == SHARED else core.identities().get(identity)
