"""claudentity's core: paths and config, the identities (their folders and ids), the locks, the wikis' folders and
snapshot, the feedback log and timed commands, and the command line."""
import errno
import io
import json
import os
import re
import signal
import subprocess
import tempfile
import sys
import time

import wiki
import files
from files import write_text_atomic


CURRENT_COMMAND = []  # the running command's first words, for the feedback log (set by main)


def fail(message):
    sys.stderr.write(message + "\n")
    if CURRENT_COMMAND:
        log_feedback("cli", "%s: %s" % (CURRENT_COMMAND[0], message))
    return 1


def native_path(path, windows=None):
    """Turn a Git Bash style /c/x path into c:/x so Windows APIs accept it."""
    if windows is None:
        windows = os.name == "nt"
    if windows:
        m = re.match(r"^/([a-zA-Z])(/.*)?$", path)
        if m:
            return m.group(1) + ":" + (m.group(2) or "/")
    return path


def normalize_path(path, windows=None):
    if windows is None:
        windows = os.name == "nt"
    p = native_path(path.replace("\\", "/"), windows)
    if windows:
        p = p.lower()
    p = p.rstrip("/") or "/"
    if windows and re.match(r"^[a-z]:$", p):
        p += "/"  # "c:" alone is the current folder on drive c, not its root
    return p


def claudentity_home():
    home = os.environ.get("CLAUDENTITY_HOME") or os.path.join(os.path.expanduser("~"), ".claudentity")
    home = os.path.abspath(native_path(home))
    if not os.path.isdir(home):
        os.makedirs(home, 0o700)  # the learner's settings copy holds the user's env tokens
    return home


def config_path():
    return os.path.join(claudentity_home(), "config.json")


SAVING = 0.05  # seconds after which a config.json that is blank or no JSON is looked at once more: it may be half saved
_looked_twice = set()  # the config.json paths this process waited for: one that stays so is not waited for at every read


def read_config():
    """(config.json's values, None), or ({}, what is wrong with it): "is not valid JSON (...: line 4 column 5)", which
    follows the file's name and never quotes the file. A file that is not there is no mistake, nor one blank for BLANK_FOR
    seconds; one blank since a moment is being saved, and what it will say is not known: BLANK."""
    path = config_path()
    user, problem = _read_config(path)
    if (problem or user is None) and path not in _looked_twice:
        _looked_twice.add(path)
        time.sleep(SAVING)
        user, problem = _read_config(path)
    if user is None:
        try:
            age = time.time() - os.stat(path).st_mtime
        except OSError:  # taken away this moment
            age = 0
        # a file's time may be ahead of this clock (a home on another machine); one days ahead says nothing
        return {}, BLANK if -86400 < age < BLANK_FOR else None
    return user, problem


BLANK = "is blank, as while it is being saved"  # the problem of read_config that is told to nobody: the next look settles it
BLANK_FOR = 60  # seconds without a change after which a blank config.json is meant so


def _read_config(path):
    """read_config, once; (None, None) for a blank file."""
    try:
        text = files.read_text(path)
        if not text.strip():
            return None, None
        user = json.loads(text)
    except UnicodeDecodeError:  # a ValueError: before it
        return {}, "is not UTF-8 text (save it as UTF-8)"
    except ValueError as e:
        where = "%s: line %d column %d" % (e.msg, e.lineno, e.colno) if isinstance(e, json.JSONDecodeError) else e
        return {}, "is not valid JSON (%s)" % where
    except RecursionError:
        return {}, "is not valid JSON (nested too deep)"
    except (IOError, OSError) as e:
        if isinstance(e, FileNotFoundError) and not os.path.lexists(path):  # there: a link to nowhere
            return {}, None
        return {}, "cannot be read (%s)" % (e.strerror or type(e).__name__)
    return (user, None) if isinstance(user, dict) else ({}, "is not a JSON object")


def load_config():
    home = claudentity_home()
    config = {
        "wiki_path": os.path.join(home, "wiki"),
        "statusline": True,  # claudentity's row on the status line, under the user's own statusLine command
        "icons": "emoji",  # its icons: emoji, nerd (a Nerd Font's Font Awesome glyphs), plain (characters any font has)
        # `learn`, the learning: learnbase.LEARN_DEFAULTS, which learnbase.settings lays it over
    }
    user = read_config()[0]  # what is wrong with it is learnbase.config_problem's to say
    if not wiki_path_ok(user):
        user.pop("wiki_path")
    config.update(user)
    config["wiki_path"] = os.path.abspath(native_path(os.path.expanduser(config["wiki_path"])))
    return config


def wiki_path_ok(user):
    value = user.get("wiki_path", "~")
    return isinstance(value, str) and bool(value.strip())


def write_json_atomic(path, obj):
    # fsync: a crash must not leave a record empty
    write_text_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + u"\n", fsync=True)


def read_text(path, default=""):
    """A text file's text (a BOM from a Windows editor dropped), or `default` when it cannot be read."""
    try:
        return files.read_text(path)
    except (IOError, OSError, ValueError):  # ValueError: UnicodeDecodeError
        return default


def read_json(path, default):
    """A JSON file's value (a BOM is fine), or `default` when it is missing or not JSON."""
    text = read_text(path, None)
    if text is None:
        return default
    try:
        return json.loads(text)
    except (ValueError, RecursionError):  # RecursionError: nested too deep
        return default


class StateError(Exception):
    pass


def lock_path(name):
    return os.path.join(claudentity_home(), "locks", name)


_lock_fds = {}  # path -> fd of each lock this process holds


def try_lock(name):
    """An OS lock on $CLAUDENTITY_HOME/locks/<name>: the OS frees it when the holder dies,
    however long it held it. False when held, by another process or by this one."""
    path = lock_path(name)
    if path in _lock_fds:
        return False  # no nesting
    if not os.path.isdir(os.path.dirname(path)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # byte 0 (fd is at offset 0); past EOF is allowed
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (IOError, OSError) as e:
        os.close(fd)
        if e.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK, errno.EDEADLK):
            return False  # held by another process (msvcrt says EACCES or EDEADLK)
        raise StateError("cannot lock %s (%s): CLAUDENTITY_HOME needs a file system with locks "
                         "(an NFS home without lockd fails here)" % (path, e))
    _lock_fds[path] = fd
    return True


def holds(name):
    """True when this process holds lock `name`."""
    return lock_path(name) in _lock_fds


def wait_lock(name, timeout):
    """try_lock `name` until it is taken or `timeout` seconds passed: True when taken."""
    deadline = time.time() + timeout
    while not try_lock(name):
        if time.time() > deadline:
            return False
        time.sleep(0.05)
    return True


def unlock(name):
    """Only our own lock; the file stays."""
    fd = _lock_fds.pop(lock_path(name), None)
    if fd is not None:
        if os.name == "nt":
            import msvcrt
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # closing frees it too, but not at a set time
            except OSError:
                pass
        os.close(fd)


class locked(object):
    """Hold a lock around a read-modify-write of the identities' folders or a wiki's .meta.json."""

    def __init__(self, name="records", timeout=30):
        self.name, self.timeout = name, timeout

    def __enter__(self):
        if not wait_lock(self.name, self.timeout):
            raise StateError("lock %s is held by another claudentity process" % self.name)

    def __exit__(self, *exc):
        unlock(self.name)


def slug(text, limit=24):
    s = re.sub(r"[^a-z0-9-]", "-", text.lower())
    s = re.sub(r"-+", "-", s).strip("-")
    if not s or not s[0].isalpha():
        s = "x" + s
    return s[:limit].rstrip("-")


def plugin_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def claude_config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def user_json(path):
    data = read_json(path, {})
    return data if isinstance(data, dict) else {}


def user_list(path, kind=object):
    """The entries of type `kind` of the JSON list in the file at `path`; [] when it holds no list."""
    data = read_json(path, [])
    return [x for x in data if isinstance(x, kind)] if isinstance(data, list) else []


ICON_SETS = ("emoji", "nerd", "plain")


# bytes of feedback.jsonl the repeat check reads, not the whole log: 50 entries of the longest text (500
# characters, at most 4 bytes each in UTF-8) with their other fields fit
FEEDBACK_TAIL = 128 * 1024
FEEDBACK_REPEAT = 600  # seconds: the same line of the same kind within this is counted once


def log_crash(where, e):
    """A failure claudentity goes on without (a hook, an optional part of a screen), kept in its feedback log so
    it is seen and fixed, never silent. Never raises."""
    return log_feedback("cli", "%s failed: %s: %s" % (where, type(e).__name__, e))


def feedback_path():
    return os.path.join(claudentity_home(), "feedback.jsonl")


def read_feedback(tail=None):
    """The entries of feedback.jsonl, oldest first (a torn or hand-edited line is skipped). `tail`: read
    only the file's last `tail` bytes, for a caller that wants the newest entries of a log that only grows."""
    entries = []
    try:
        with io.open(feedback_path(), "rb") as f:
            if tail is not None:
                f.seek(0, os.SEEK_END)
                start = max(0, f.tell() - tail)
                f.seek(start)
                if start:
                    f.readline()  # most likely the end of a line cut in two: not an entry
            for line in f:
                try:
                    e = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(e, dict):
                    entries.append(e)
    except (IOError, OSError):
        pass
    return entries


def log_feedback(kind, text):
    """One line (a problem with claudentity itself) into feedback.jsonl in claudentity's home, local only.
    The same kind and text within FEEDBACK_REPEAT is skipped. Never raises: a log must not stop the work."""
    text = " ".join(str(text or "").split())[:500]
    if not text:
        return False
    try:
        path = feedback_path()
        now = time.time()
        for old in read_feedback(FEEDBACK_TAIL)[-50:]:
            if old.get("kind") == kind and old.get("text") == text \
                    and isinstance(old.get("ts"), (int, float)) and now - old["ts"] < FEEDBACK_REPEAT:
                return False
        entry = {"ts": round(now), "at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now)),
                 "kind": kind, "text": text}
        with io.open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except Exception:  # noqa: BLE001 - a torn or hand-edited log line must never stop a command
        return False


def identities_root():
    return os.path.join(load_config()["wiki_path"], "identities")


def identity_wiki_path(name):
    """Where identity `name`'s wiki lives: `<wiki_path>/identities/<name>`."""
    return os.path.join(identities_root(), name)


TEAM_FILE = ".team"  # in an identity's folder: the team it is linked to. Without it nothing of the identity is shared


def _link_in(folder):
    link = read_json(os.path.join(folder, TEAM_FILE), None)
    ok = isinstance(link, dict) and all(isinstance(link.get(k), str) for k in ("team", "url")) and ID.match(link["team"])
    return link if ok else None


def team_link(name):
    """What identity `name`'s .team says ({"team", "url", "name", "auto", "roots"}), or None: not linked to a team (no
    .team, or one that is not well formed)."""
    return _link_in(identity_wiki_path(name))


def team_dir(ident):
    """Where claudentity keeps its copy of the team's knowledge for the identity with id `ident`."""
    return os.path.join(claudentity_home(), "team", ident)


def identity_folders(name):
    """The wikis identity `name` reads: [its own folder], and the team's wiki after it when it is linked to a team and
    that wiki is here. The own folder of a linked identity holds the user's notes, only on this machine."""
    own = identity_wiki_path(name)
    if not _link_in(own):
        return [own]
    team = os.path.join(team_dir(folder_id(own)), "wiki")
    return [own, team] if os.path.isdir(team) else [own]


def team_wiki(name):
    """The team's wiki of identity `name` (see identity_folders), or None."""
    return (identity_folders(name) + [None])[1]


ID_FILE = ".id"  # in an identity's wiki folder: its id, written once when it is made
ID = re.compile(r"^[0-9a-f]{12}$")


def new_identity(name):
    """Make identity `name`'s wiki folder with a new id in it; returns the id."""
    folder = identity_wiki_path(name)
    os.makedirs(folder)
    return folder_id(folder)


ID_WAIT = 1.0  # seconds a reader waits for an .id that is there but empty (a writer without links is filling it)


def folder_id(folder, new=None):
    """The id in `folder`'s .id. When there is none, `new` (or a random id) is written first: whole into a file of its
    own, then linked into place, which never replaces an .id another process put there first, so every reader agrees."""
    path = os.path.join(folder, ID_FILE)
    if not os.path.exists(path):
        fd, tmp = tempfile.mkstemp(prefix=ID_FILE + ".", dir=folder)
        try:
            with os.fdopen(fd, "w") as f:
                f.write((new or os.urandom(6).hex()) + "\n")
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass  # another process was first: its id holds
            except OSError:  # a file system without links: made empty, then written
                try:
                    with io.open(path, "x") as f:
                        f.write(read_text(tmp, ""))
                except FileExistsError:
                    pass
        finally:
            os.remove(tmp)
    end = time.time() + ID_WAIT
    text = read_text(path, "").strip()
    while not text and time.time() < end:
        time.sleep(0.05)
        text = read_text(path, "").strip()
    if not ID.match(text):
        raise StateError("%s does not hold an identity id (12 hex characters). If it was edited, put the id back; or "
                         "delete it, and the identity gets a new id (its journal, learned lines and undo stay with the "
                         "old one)" % path.replace("\\", "/"))
    return text


def identities(strict=False):
    """{name: id} of the identities: the folders under `<wiki_path>/identities/` named by the name rule (a removed
    one, `<name>.removed-<time>`, is not). A folder without an id gets one. Two folders with one id (one was copied):
    which one is the identity is not guessed. `strict` (the `identity` commands and the curator) raises a StateError
    naming both; otherwise both are left out and the feedback log says so, and the other identities keep working."""
    out, problems = scan_identities()
    if problems and strict:
        raise StateError(problems[0])
    for problem in problems:
        log_feedback("cli", problem + "; until then they are left out")
    return out


def id_problems():
    """What is wrong with the identities' ids (folders that share one), for a session to say."""
    return scan_identities()[1]


def scan_identities():
    """({name: id} of the identities, [the folders that share an id, said]): see identities."""
    root = identities_root()
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return {}, []
    by_id = {}
    for name in names:
        folder = os.path.join(root, name)
        if not identity_name_problem(name) and os.path.isdir(folder):
            by_id.setdefault(folder_id(folder), []).append(name)
    out, problems = {}, []
    for ident, found in sorted(by_id.items()):
        if len(found) == 1:
            out[found[0]] = ident
        else:
            problems.append("identity folders %s hold the same id (in %s; one was copied): delete the copy's %s and "
                            "it gets an id of its own" % (" and ".join(found), ID_FILE, ID_FILE))
    return out, problems


def identity_name(ident, ids=None):
    """The name of the identity with id `ident` (`ids`: identities(), when the caller has it), or None: removed."""
    return next((n for n, i in (identities() if ids is None else ids).items() if i == ident), None)


def shared_wiki():
    """The shared wiki: what applies to every identity (the user's preferences, rules for all)."""
    path = os.path.join(load_config()["wiki_path"], "shared")
    if not os.path.isdir(path):
        os.makedirs(path)
    return path


IDENTITY_NAME = re.compile(r"^[a-z][a-z0-9-]{0,23}$")


def about_problem(about):
    """Why `about` cannot be an identity's soul.md (the user's description of it), or None."""
    text = " ".join((about or "").split())
    if not text:
        return "say what this identity is for: --about \"<the user's words, at most %d characters>\"" % wiki.SOUL_CHARS
    if len(text) > wiki.SOUL_CHARS:
        return ("--about is %d characters; an identity's description is at most %d: shorten it with the user"
                % (len(text), wiki.SOUL_CHARS))
    return None


def identity_name_problem(name):
    """Why `name` cannot name an identity, or None."""
    if not IDENTITY_NAME.match(name or ""):
        return "bad identity name %r: lowercase letters, digits and -, at most 24, starting with a letter" % name
    if name == "shared":
        return "identity name %r is taken by claudentity (the shared wiki)" % name
    return None


def under(path, folder):
    path, folder = path.rstrip("/"), folder.rstrip("/")  # a drive root c:/ compares as c:
    return path == folder or path.startswith(folder + "/")


def real_dir(path):
    """`path` normalized with its links resolved, as git resolves a checkout's top (on Windows, realpath
    also makes 8.3 short names such as KNOWLE~1 long)."""
    return normalize_path(os.path.realpath(os.path.abspath(native_path(path))))


def memory_snapshot(identity, soul=False, cwd=None, rules=True, shown=()):
    """The wikis' snapshot a session of identity `identity` gets (with `soul`: its soul.md too); `identity`
    None: the shared wiki only. `cwd`: where the session works (memory.md's facts learned in that repository
    come first). `shown`: the keys of the habits the session has already (wiki.snapshot)."""
    own, team = (identity_folders(identity) + [None])[:2] if identity else (None, None)
    return wiki.snapshot(shared_wiki(), own, identity, soul, cwd=cwd, rules=rules, team=team, shown=shown)


def rules_block(identity):
    """Identity `identity`'s, its team's and the shared wiki's rules, as a session's start text ends with them."""
    return wiki.rules_block(shared_wiki(), *(identity_folders(identity) if identity else ()))


def stdin_text():
    """What a caller piped in (`-`), read as UTF-8 whatever the console's code page is."""
    data = getattr(sys.stdin, "buffer", sys.stdin).read()
    return data.decode("utf-8-sig", "replace") if isinstance(data, bytes) else data


GIT_TIMEOUT = 300  # seconds for one git command claudentity runs itself


TIMED_OUT = 124  # the exit code claudentity gives a command it stopped at its time limit


EXE = (".exe",)  # for find_program: what Windows itself starts by a bare name, no .cmd, whose arguments cmd.exe reads again


def find_program(name, endings=None):
    """The full path of the program `name`, or None: the first there is in the full folders of PATH, on Windows with `endings`
    (PATHEXT's). Never one of the current folder, which is the project's (so not shutil.which), nor through an entry of
    PATH that is empty or relative. A `name` with a folder has to be a full path."""
    windows, found = os.name == "nt", os.environ.get("PATH", os.defpath).split(os.pathsep)
    if os.path.dirname(name) or os.path.splitdrive(name)[0]:
        folders, tries = [""], [name]
        if not _full(name):
            return None
    else:
        folders, tries = [f for f in (f.strip('"') if windows else f for f in found) if _full(f)], [] if windows else [name]
    if windows:
        if endings is None:
            endings = [e for e in (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e]
        if not tries and name.lower().endswith(tuple(e.lower() for e in endings)):
            tries = [name]
        else:
            tries += [name + e for e in endings]
    for folder in folders:
        for t in tries:
            path = os.path.join(folder, t)
            if os.path.isfile(path) and (windows or os.access(path, os.X_OK)):
                return path
    return None


def _full(path):
    """Whether `path` says where it is whatever the current folder and drive are."""
    if os.name != "nt":
        return path.startswith("/")
    drive, rest = os.path.splitdrive(path)
    return drive[:2] in ("\\\\", "//") or bool(drive) and rest[:1] in ("\\", "/")


def program(name, endings=None):
    """find_program's path, to start; FileNotFoundError when there is none."""
    found = find_program(name, endings)
    if not found:
        raise FileNotFoundError(errno.ENOENT, "no such program" if os.path.dirname(name) else "not in a folder of PATH", name)
    return found


def find_claude(name="claude"):
    """The full path of the program to start for `name`; FileNotFoundError when there is none. An npm
    install on Windows is only claude.cmd, which Popen finds by full path only and runs
    through cmd.exe (which re-parses & % ^ | in arguments and survives a kill): start the
    claude.exe the shim names instead."""
    found = program(name)
    exe = shim_exe(found)
    return exe if exe and os.path.isfile(exe) else found


def shim_exe(program):
    """The claude.exe that npm's `program` (claude.cmd) names, there or not; None for any other program."""
    if not program or not program.lower().endswith(".cmd"):
        return None
    try:
        with io.open(program, encoding="utf-8", errors="replace") as f:
            m = re.search(r'"%dp0%\\([^"]*claude\.exe)"', f.read(), re.I)
    except (IOError, OSError):
        return None
    # the shim writes Windows separators: split on them, so the path holds on any system
    return os.path.join(os.path.dirname(program), *m.group(1).split("\\")) if m else None


def claude_argv():
    """The claude to start: CLAUDENTITY_CLAUDE (a JSON list, or one program; tests point it at a fake), else
    `claude`, found by find_claude."""
    value = os.environ.get("CLAUDENTITY_CLAUDE") or "claude"
    if value.lstrip().startswith("["):
        first, *rest = [str(x) for x in json.loads(value)]
        return [program(first)] + rest
    return [find_claude(value)]


def child_env():
    """The caller's environment without the variables that make claude think it runs
    nested inside the caller's session (or inside the caller's host)."""
    # the user's own settings (provider, login, shell) stay; the rest of the prefix goes
    keep = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH",
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS")
    keep_prefix = ("CLAUDE_CODE_USE_", "CLAUDE_CODE_SKIP_", "CLAUDE_CODE_DISABLE_")
    return dict((k, v) for k, v in os.environ.items()
                if k in keep or k.startswith(keep_prefix)
                or not k.startswith(("CLAUDECODE", "CLAUDE_CODE_", "AI_AGENT")))


# a command that a detached parent (a hook, the learner) starts opens no console window on Windows
NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def run_timed(argv, timeout=GIT_TIMEOUT, input=None, **kw):
    """subprocess.run with a time limit: a command still running then is killed with everything it
    started and gets exit TIMED_OUT and `timed_out` True (a command's own exit 124 is no timeout), with what it
    printed so far, left as the command printed it for callers that parse it. Output goes through temporary
    files, not pipes: a process the command left running that holds them cannot stall claudentity."""
    files = {}
    for name in ("stdout", "stderr"):
        if kw.get(name) == subprocess.PIPE:
            files[name] = kw[name] = tempfile.TemporaryFile()
    if input is not None:
        files["stdin"] = kw["stdin"] = tempfile.TemporaryFile()
        kw["stdin"].write(input)
        kw["stdin"].seek(0)
    kw = dict(NO_WINDOW, **kw)
    if os.name != "nt":
        kw.setdefault("start_new_session", True)  # its own process group: kill_tree stops it, not claudentity
    try:
        p = subprocess.Popen(argv, **kw)
        stopped = False
        try:
            code = p.wait(timeout)
        except subprocess.TimeoutExpired:
            kill_tree(p)
            code, stopped = TIMED_OUT, True
        out = {}
        for name in ("stdout", "stderr"):
            if name in files:
                files[name].seek(0)
                out[name] = files[name].read()
        done = subprocess.CompletedProcess(argv, code, out.get("stdout"), out.get("stderr"))
        done.timed_out = stopped
        return done
    finally:
        for f in files.values():
            f.close()


def timed_out(p):
    """Was the command of run_timed's result `p` stopped at its time limit?"""
    return bool(getattr(p, "timed_out", False))


def call_timed(argv, timeout=GIT_TIMEOUT, **kw):
    """subprocess.call with a time limit: TIMED_OUT when it ran over (it is killed)."""
    try:
        return subprocess.call(argv, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return TIMED_OUT


def kill_tree(p):
    """Stop a process and everything it started."""
    try:
        if os.name == "nt":
            taskkill = os.path.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32", "taskkill.exe")
            call_timed([program(taskkill), "/F", "/T", "/PID", str(p.pid)], 60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, **NO_WINDOW)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    try:
        p.kill()
    except OSError:
        pass
    try:
        p.wait(60)
    except subprocess.TimeoutExpired:
        pass


# ---------------------------------------------------------------- the command line

def build_parser():
    import argparse
    import basic
    import identity
    import teamcmd
    parser = argparse.ArgumentParser(prog="claudentity")
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    basic.add_parser(sub)
    identity.add_parser(sub)
    teamcmd.add_parser(sub)
    return parser


def main(argv):
    """`claudentity <command> ...` (claudentity.py sends every command but `setup embeddings` here)."""
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    # the command and its subcommand only: later words may be the user's text
    cmd = " ".join(["claudentity"] + [a for a in argv if not a.startswith("-")][:2])
    CURRENT_COMMAND[:] = [cmd]
    import learnbase  # loaded by build_parser: it imports this module
    learnbase.use_lock()  # for whatever the command does: nothing below installs it again
    try:
        return args.func(args)
    except StateError as e:
        return fail(str(e))
    except Exception as e:  # noqa: BLE001 - logged in the feedback log, then raised as before
        log_feedback("cli", "%s crashed: %s: %s" % (cmd, type(e).__name__, e))
        raise
