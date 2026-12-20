"""Team identities: an identity several people share through a git repository. The team's facts live on the branch
`claudentity`, which has no history in common with the code; its soul, rules and the pointer file
`.claudentity/team.json` live on the default branch. This module reaches them with git alone, in a bare repository of
claudentity's own: the user's checkout, index, branches and hooks are never touched. `sync` merges the two copies of the
facts, the branch's and the one here (core.team_dir). Only code that works for a linked identity imports it."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import traceback

import core
import files
import prov
import share
import wiki


class TeamError(Exception):
    """Something about the team's repository did not work. Its text never holds a credential."""


class Rejected(TeamError):
    """Somebody else pushed first: fetch, merge, try again."""


class AuthError(TeamError):
    """The repository refuses this user, or there is none: it stays so until the user does something."""


# ---------------------------------------------------------------- the repository's URL

_HOST = r"(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*|\[[0-9A-Fa-f:.]+\])"
_USER = r"(?P<user>[A-Za-z0-9_][A-Za-z0-9._%+~-]*)"
_REST = r"(?P<port>:\d+)?/(?P<path>[^\s@?#\\]+)"  # no `@`: it would be the rest of a password with a `/` in it
HTTPS = re.compile(r"https://(?:[^/]*@)?" + _HOST + _REST)
SSH = re.compile(r"ssh://(?:" + _USER + r"(?::[^/]*)?@)?" + _HOST + _REST)
SCP = re.compile(_USER + "@" + _HOST + r":(?P<path>[^\s@:\\-][^\s@\\]*)")
FILE = re.compile(r"file://(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*)?/(?P<path>[^\\]+)")


def _parse(url):
    """(`url` without credentials, host or None, path). Raises TeamError, which does not repeat the URL."""
    url = url.strip() if isinstance(url, str) else ""
    url = re.sub(r"^[A-Za-z]+://", lambda m: m.group(0).lower(), url)
    if not re.search(r"[\x00-\x1f\x7f]", url):
        for form in (HTTPS, SSH, SCP, FILE):
            m = form.fullmatch(url)
            if m and m.group("path").strip("/"):
                if form is HTTPS:
                    url = "https://%s%s/%s" % (m.group("host"), m.group("port") or "", m.group("path"))
                elif form is SSH:
                    user = m.group("user") + "@" if m.group("user") else ""
                    url = "ssh://%s%s%s/%s" % (user, m.group("host"), m.group("port") or "", m.group("path"))
                return url, m.group("host"), m.group("path")
        path = core.native_path(url)
        if re.match(r"[A-Za-z]:[\\/]|[\\/]{2}" if os.name == "nt" else "/", path):
            path = prov.fwd(path) if os.name == "nt" else path
            return path, None, path
    raise TeamError("not a repository URL claudentity uses: give https://, ssh://, git@host:path, file:// or an "
                    "absolute path")


def clean_url(url):
    """`url` without the credentials in it; TeamError when it is no https, ssh, `git@host:path` or file URL and no
    absolute path."""
    return _parse(url)[0]


def slug(url):
    """`host/owner/repo`: the same for every URL of one repository. A repository on this machine is `localhost/<its
    folder's name>`: teammates see slugs, and its path is not theirs to see."""
    _, host, path = _parse(url)
    path = re.sub(r"\.git$", "", path.strip("/"))
    return "%s/%s" % (host.lower(), path) if host else "localhost/" + path.rsplit("/", 1)[-1]


# ---------------------------------------------------------------- the pointer file

POINTER = ".claudentity/team.json"
FORMAT = "claudentity-team"
MAX_POINTER = 64 * 1024  # bytes


def pointer(cwd):
    """The team.json of the checkout holding `cwd` ({"format", "version", "id", "name", "url", "public"}, the URL
    without credentials), or None: no checkout, no pointer, or one that is not well formed. Its version may be newer
    than this claudentity. Starts no process."""
    info = prov.git_info(cwd)
    if not info:
        return None
    path = os.path.join(info["root"], *POINTER.split("/"))
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_POINTER:
            return None
    except OSError:
        return None
    data = core.read_json(path, None)
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        return None
    version, ident, name = data.get("version"), data.get("id"), data.get("name")
    if type(version) is not int or version < 1 or not isinstance(ident, str) or not core.ID.fullmatch(ident):
        return None
    if not isinstance(name, str) or not core.IDENTITY_NAME.fullmatch(name) or core.identity_name_problem(name):
        return None
    try:
        return dict(data, url=clean_url(data.get("url")))
    except TeamError:
        return None


# ---------------------------------------------------------------- running git

LIMIT = 60  # seconds one git command may take
# The GIT_* variables a git of ours keeps: how to reach a server, and which configuration to read. All others go:
# inside a git hook they name the user's repository, index and objects, and some redirect or trace what git prints.
KEEP = re.compile(r"GIT_(?:SSH|SSH_COMMAND|SSH_VARIANT|SSL_\w+|HTTP_\w+|PROXY_\w+|EXEC_PATH"
                  r"|CONFIG_(?:GLOBAL|SYSTEM|NOSYSTEM|COUNT|KEY_\d+|VALUE_\d+))")


def _env():
    """The environment of a git of ours: it never asks, opens no window and speaks English."""
    env = dict((k, v) for k, v in os.environ.items() if not k.startswith("GIT_") or KEEP.fullmatch(k))
    for k in ("SSH_ASKPASS", "LANGUAGE"):
        env.pop(k, None)
    # an empty GIT_ASKPASS: core.askPass and SSH_ASKPASS are not asked either
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS_REQUIRE="never",
               GIT_ALLOW_PROTOCOL="https:ssh:file", LC_ALL="C")
    return env


def _run(args, env, cwd=None, input=None):
    """`git <args>`'s result; TeamError when git cannot run or takes longer than LIMIT."""
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    if input is None:
        kw["stdin"] = subprocess.DEVNULL
    try:
        p = core.run_timed(["git"] + args, LIMIT, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           cwd=cwd, env=env, **kw)
    except OSError as e:
        raise TeamError("cannot run git: %s" % e)
    if core.timed_out(p):
        raise TeamError("git took longer than %d s" % LIMIT)
    return p


AUTH = re.compile(
    r"authentication failed|could not read (?:username|password)|permission denied \(|permission to \S+ denied"
    r"|access denied|host key verification failed|returned error: 40[13]\b|repository not found|repository '.*' not found"
    r"|\bunauthorized\b|not allowed to (?:push|pull|upload|download)"
    r"|(?:could not be found|does not exist),? or you (?:don't|do not) have permission"
    r"|does not appear to be a git repository", re.I)
MAX_SAID = 1000  # characters of git's and the remote's words an error holds


def _clean(line):
    """A line git or the remote printed, without control characters and the credentials of a URL."""
    line = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", line).strip()
    return re.sub(r"([A-Za-z][A-Za-z0-9+.-]*://)[^\s/]*@", r"\1", line)


def _remote_said(text):
    """The lines of git's output that the remote printed."""
    lines = [_clean(l[len("remote:"):]) for l in text.splitlines() if l.startswith("remote:")]
    return [l for l in lines if l]


def _failed(args, text):
    """The error of a git command that failed printing `text`."""
    lines = [_clean(re.sub(r"^remote:", "", l)) for l in text.splitlines()]
    noise = ("hint:", "Please make sure you have", "and the repository exists")
    lines = [l for l in lines if l and not l.startswith(noise)]
    said = " | ".join(lines)[:MAX_SAID] or "it did not say why"
    return (AuthError if AUTH.search(text) else TeamError)("git %s failed: %s" % (args[0], said))


UNKNOWN = "unknown"


def _author(name):
    """`name` as git takes it for a commit, "unknown" when nothing is left of it."""
    name = (name or "").encode("utf-8", "ignore").decode("utf-8")
    name = " ".join(re.sub(r"[\x00-\x1f\x7f<>]", " ", name).split())
    return name if name.strip(" .,:;\"'\\") else UNKNOWN


def user_name(cwd):
    """git's user.name in the checkout at `cwd`: the name the team sees on what the user shares, or "unknown"."""
    try:
        p = _run(["-C", str(cwd), "config", "user.name"], _env())
    except TeamError:
        return UNKNOWN
    return _author(p.stdout.decode("utf-8", "replace")) if p.returncode == 0 else UNKNOWN


# ---------------------------------------------------------------- the team's repository

BRANCH = "claudentity"  # the branch of the team's facts
EMAIL = "noreply@claudentity.invalid"  # of every commit: the user's own address is not shared
# The remote's name. git adds the URLs of a remote of the same name in the user's configuration to ours, and would push
# the facts there too: a name nobody gives a remote
NAME = "claudentity-team-store"
WHOLE = "claudentity.whole"  # set in the bare repository: its server gives no single object (_git_or_whole)
FACTS, DEFAULT = "refs/claudentity/facts", "refs/claudentity/default"  # what the last fetch found
SHA = re.compile(r"[0-9a-f]{40}")
CONFIG = ("commit.gpgSign=false", "push.gpgSign=false", "push.pushOption=", "gc.auto=0", "maintenance.auto=false",
          "color.ui=false", "color.remote=false", "i18n.commitEncoding=UTF-8",
          "core.protectNTFS=false")  # nothing is checked out: names Windows cannot have (aux.c) are no problem
NO_OBJECT = re.compile(r"unadvertised object|not our ref")
REFUSED = re.compile(r"^!\t[^\t]*\t\[([^\]]*)\](?: \((.*)\))?", re.M)  # of push --porcelain
LOST_LOCK = re.compile(r"cannot lock ref|failed to update ref|failed to lock|incorrect old value|reference already exists")
NOT_LOST = re.compile(r"; cannot create '|Permission denied|No space left")  # the ref cannot be written at all


def _check_rel(rel):
    """TeamError unless `rel` is a plain path inside a repository."""
    parts = rel.split("/") if isinstance(rel, str) else [""]
    if (any(p in ("", ".", "..") or p.lower().rstrip(" .") in (".git", "git~1") for p in parts)
            or re.search(r"[:\\\x00-\x1f\x7f\ud800-\udfff]", rel)):
        raise TeamError("not a path inside the team's repository")


class Remote(object):
    """The team's repository at `url`, reached through a bare repository of claudentity's own at `path` (made on first
    use). `author` is the name on the commits. Every method raises TeamError when git fails."""

    def __init__(self, path, url, author):
        self.path = os.path.abspath(path)
        self.url = clean_url(url)
        self.author = _author(author)
        self._options = None  # git's options and environment, once the repository is there (_prepare)
        self._environ = None
        self._whole = False  # whether the default branch comes with its files' content

    # ---- git

    def _git(self, args, input=None, env=None, cwd=None, codes=(0,)):
        """`git <args>` in the bare repository; TeamError when its exit code is not one of `codes` (None: any)."""
        self._prepare()
        p = _run(self._options + args, dict(self._environ, **(env or {})), cwd or self.path, input)
        if codes is not None and p.returncode not in codes:
            raise _failed(args, p.stderr.decode("utf-8", "replace"))
        return p

    def _out(self, args, **kw):
        return self._git(args, **kw).stdout.decode("ascii", "replace").strip()

    def _prepare(self):
        if self._options is not None:
            return
        empty = os.path.join(self.path, "no-hooks")
        try:
            os.makedirs(empty, exist_ok=True)
        except OSError as e:
            raise TeamError("cannot make the team's folder: %s" % e)
        self._drop_old_locks()
        options = ["--git-dir", self.path, "--literal-pathspecs"]
        for value in CONFIG + ("core.hooksPath=" + empty,):
            options += ["-c", value]
        # sha1: what nearly every server uses, whatever this git makes by default
        env = dict(_env(), GIT_DEFAULT_HASH="sha1")
        key = "remote.%s.url" % NAME
        config = self._config(options, env)  # before there is a repository it is the user's alone
        # hooks a configuration names (git 2.54 and later) run whatever core.hooksPath says
        for name in sorted(set(k[len("hook."):].rsplit(".", 1)[0] for k in config if k.startswith("hook."))):
            options += ["-c", "hook.%s.enabled=false" % name]
        self._whole = config.get(WHOLE) == "true"
        if config.get(key) != self.url:
            steps = [["init", "-q", "--bare", "--template="], ["config", "--replace-all", key, self.url]]
            if key in config:  # what was fetched is another repository's
                steps[1:1] = [["update-ref", "-d", FACTS], ["update-ref", "-d", DEFAULT],
                              ["config", "--replace-all", WHOLE, "false"]]
                self._whole = False
            for args in steps:
                p = _run(options + args, env, self.path)
                if p.returncode:
                    raise _failed(args, p.stderr.decode("utf-8", "replace"))
        # ssh may not ask either. A command or program (GIT_SSH) of the user's own runs as it is, without BatchMode: not
        # every one knows the option, and GIT_SSH_COMMAND would replace it
        if "core.sshcommand" not in config and not env.get("GIT_SSH_COMMAND") and not env.get("GIT_SSH"):
            env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
        self._options, self._environ = options, env

    def _config(self, options, env):
        """{key: value} of the settings that matter here, the user's own included."""
        args = ["config", "-z", "--get-regexp",
                r"^(remote\.%s\.url|claudentity\.whole|core\.sshcommand|hook\..*\.(command|event))$" % NAME]
        p = _run(options + args, env, self.path)
        if p.returncode not in (0, 1):  # 1: none is set
            raise _failed(args, p.stderr.decode("utf-8", "replace"))
        return dict((e.split("\n", 1) + [""])[:2] for e in p.stdout.decode("utf-8", "replace").split("\0") if e)

    def _drop_old_locks(self):
        """A git stopped at its time limit leaves its lock files, and every later one would fail on them. None of ours
        runs longer than LIMIT: a lock twice as old is nobody's."""
        for folder, folders, names in os.walk(self.path):
            if folder == self.path and "objects" in folders:
                folders.remove("objects")
            for n in names:
                path = os.path.join(folder, n)
                try:
                    if n.endswith(".lock") and time.time() - os.path.getmtime(path) > 2 * LIMIT:
                        os.remove(path)
                except OSError:
                    pass

    # ---- reading

    def fetch(self):
        """Bring the facts branch, and the default branch's newest commit without its files' content (`read` gets
        what it needs), to what the remote has now: rewritten or deleted there is so here too."""
        head = target = facts = None
        for line in self._out(["ls-remote", "--symref", NAME, "HEAD", "refs/heads/" + BRANCH]).splitlines():
            value, _, ref = line.partition("\t")
            if ref == "HEAD" and value.startswith("ref: "):
                target = value[len("ref: "):]
            elif ref == "HEAD":
                head = value
            elif ref == "refs/heads/" + BRANCH:
                facts = value
        if target == "refs/heads/" + BRANCH:  # the first branch of a new repository: no rules come from there
            head = None
        for ref, source, want, how in ((FACTS, "refs/heads/" + BRANCH, facts, ["--no-filter"]),
                                       (DEFAULT, "HEAD", head, ["--depth", "1", "--no-filter" if self._whole
                                                                else "--filter=blob:none"])):
            have = self._commit_at(ref)
            if want and want != have:
                self._fetch_ref(source, ref, how)
            elif have and not want:
                self._git(["update-ref", "-d", ref])

    def _fetch_ref(self, source, ref, how):
        self._git(["fetch", "-q", "--no-tags", "--no-recurse-submodules"] + how + [NAME, "+%s:%s" % (source, ref)])

    def _git_or_whole(self, args):
        """The result of `git <args>`, which may ask the remote for a file's content. Some servers filter but then give
        no single object: from such a one the default branch is fetched again with its files, now and from now on."""
        p = self._git(args, codes=None)
        if p.returncode == 0 or self._whole or not NO_OBJECT.search(p.stderr.decode("utf-8", "replace")):
            return p
        have = self._commit_at(DEFAULT)
        if have:
            # without the ref git does not tell the server that it has the commit, so all of it comes
            # (--refetch does this too, from git 2.36)
            self._git(["update-ref", "-d", DEFAULT])
            try:
                self._fetch_ref("HEAD", DEFAULT, ["--depth", "1", "--no-filter"])
            except TeamError:
                self._git(["update-ref", DEFAULT, have])
                raise
            self._git(["config", "--replace-all", WHOLE, "true"])
            self._whole = True
        return self._git(args, codes=None)

    def _commit_at(self, ref):
        return self._out(["rev-parse", "-q", "--verify", ref], codes=(0, 1)) or None

    def facts_commit(self):
        """The commit of the facts branch at the last fetch, None when the remote had no such branch."""
        return self._commit_at(FACTS)

    def default_commit(self):
        """The commit of the default branch at the last fetch, None when the remote had none (an empty repository, or
        one whose default branch is the facts branch)."""
        return self._commit_at(DEFAULT)

    def holds(self, commit):
        """Whether the facts branch held `commit` (a commit made here) at the last fetch."""
        self._check_commit(commit)
        return self.facts_commit() is not None and \
            self._git(["merge-base", "--is-ancestor", commit, FACTS], codes=None).returncode == 0

    def listing(self, commit):
        """{path: (blob, bytes)} of all regular files of a commit whose files are here (the facts branch's)."""
        return dict((rel, (what[2], int(what[3]))) for rel, what in self._rows(["-r", "-l", commit]).items())

    def contents(self, blobs):
        """The contents of `blobs`, read by one git."""
        out, at = [], 0
        data = self._git(["cat-file", "--batch"], "".join(b + "\n" for b in blobs).encode("ascii")).stdout
        for _ in blobs:  # "<id> blob <size>\n<content>\n" each
            end = data.index(b"\n", at)
            size = int(data[at:end].split()[2])
            out.append(data[end + 1:end + 1 + size])
            at = end + size + 2
        return out

    def _files(self, commit, path):
        """{path: blob} of the regular files `git ls-tree` shows for `path`."""
        return dict((rel, what[2]) for rel, what in self._rows([commit] + ([path] if path else [])).items())

    def _rows(self, args):
        """{path: [mode, type, blob, with -l its size]} of the regular files `git ls-tree <args>` shows."""
        out = {}
        for row in self._git(["ls-tree", "-z"] + args).stdout.split(b"\0"):
            what, _, name = row.partition(b"\t")
            if what.startswith(b"100"):  # not a symbolic link (120000), a submodule (160000) or a folder (040000)
                try:
                    rel = name.decode("utf-8")
                    _check_rel(rel)
                except (UnicodeDecodeError, TeamError):
                    continue  # no file of claudentity's, and maybe one that leads out of a folder it is joined to
                out[rel] = what.decode("ascii").split()
        return out

    def read(self, commit, rel):
        """The content of the regular file `rel`, or None. May ask the remote for it (the default branch's files)."""
        _check_rel(rel)
        blob = self._files(commit, rel).get(rel)
        if not blob:
            return None
        args = ["cat-file", "blob", blob]
        p = self._git_or_whole(args)
        if p.returncode:
            raise _failed(args, p.stderr.decode("utf-8", "replace"))
        return p.stdout

    def names(self, commit, folder):
        """The names of the regular files directly in `folder` ("" is the top), sorted."""
        if folder:
            _check_rel(folder)
        prefix = folder + "/" if folder else ""
        return sorted(p[len(prefix):] for p in self._files(commit, prefix) if p.startswith(prefix))

    # ---- writing

    def commit(self, files, parent, keep_tree, message):
        """Make a commit of `files` ({path: content, or None to delete it}) on `parent` (None: a first commit) and
        return its id. `keep_tree`: the parent's other files stay; else `files` is all there is. Nothing is pushed."""
        for rel in files:
            _check_rel(rel)
        if parent is not None:
            self._check_commit(parent)
        written = sorted(rel for rel in files if files[rel] is not None)
        tmp = tempfile.mkdtemp(prefix="claudentity-team-")
        try:
            for i, rel in enumerate(written):
                with open(os.path.join(tmp, str(i)), "wb") as f:
                    f.write(files[rel])
            blobs = self._out(["hash-object", "-w", "--no-filters", "--stdin-paths"], cwd=tmp,
                              input="".join("%d\n" % i for i in range(len(written))).encode("ascii")).split()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        tree = self._tree(parent if keep_tree else None, dict(dict.fromkeys(files), **dict(zip(written, blobs))), True)
        who = {"GIT_AUTHOR_NAME": self.author, "GIT_COMMITTER_NAME": self.author,
               "GIT_AUTHOR_EMAIL": EMAIL, "GIT_COMMITTER_EMAIL": EMAIL}
        return self._out(["commit-tree", tree] + (["-p", parent] if parent else []), env=who,
                         input=(message.rstrip("\n") + "\n").encode("utf-8"))

    def _tree(self, old, blobs, top=False):
        """Write the tree `old` (None: an empty one) changed by `blobs` ({path: blob, None to delete it}); its id, or None
        when it is empty (and not `top`). Folder by folder, not through an index: on Windows git refuses to put a name
        with a backslash in one, and a single such name in somebody's push would stop all of ours."""
        rows, inside = {}, {}
        for row in self._git(["ls-tree", "-z", old]).stdout.split(b"\0") if old else ():
            if row:
                what, _, name = row.partition(b"\t")
                rows[name] = what
        for rel, blob in blobs.items():
            name, _, rest = rel.partition("/")
            name = name.encode("utf-8")
            if rest:
                inside.setdefault(name, {})[rest] = blob
            elif blob:
                rows[name] = b"100644 blob " + blob.encode("ascii")
            else:
                rows.pop(name, None)
        for name, changed in inside.items():
            what = rows.pop(name, b"").split()
            tree = self._tree(what[2].decode("ascii") if what and what[1] == b"tree" else None, changed)
            if tree:
                rows[name] = b"040000 tree " + tree.encode("ascii")
        if rows or top:  # --missing: the code's content was never fetched
            return self._out(["mktree", "-z", "--missing"], input=b"".join(w + b"\t" + n + b"\0" for n, w in rows.items()))

    def _check_commit(self, commit):
        # in a push's refspec an empty one would delete the branch, and one with a + overwrite it
        if not isinstance(commit, str) or not SHA.fullmatch(commit):
            raise TeamError("not a commit id")

    def push(self, commit, branch):
        """Make `commit` the remote's `branch` and return what the remote printed (its lines). Rejected when the
        branch has moved on; never forced."""
        self._check_commit(commit)
        args = ["push", "--porcelain", "--no-verify", "--no-follow-tags", "--recurse-submodules=no", NAME,
                "%s:refs/heads/%s" % (commit, branch)]
        p = self._git_or_whole(args)
        text = p.stderr.decode("utf-8", "replace")
        if p.returncode == 0:
            return "\n".join(_remote_said(text))
        refused = REFUSED.search(p.stdout.decode("utf-8", "replace"))
        if not refused or NO_OBJECT.search(text):  # git here could not make what it sends: no refusal
            raise _failed(args, text)
        kind, why = refused.group(1), refused.group(2) or ""
        if kind == "rejected" and why in ("fetch first", "non-fast-forward"):
            raise Rejected("somebody else pushed first (%s)" % why)
        if kind == "remote rejected" and LOST_LOCK.search(why) and not NOT_LOST.search(why + text):
            raise Rejected("somebody else pushes at this moment")
        said = " | ".join(_remote_said(text))[:MAX_SAID]
        raise TeamError("the remote refused the push (%s)%s" % (_clean(why or kind), ": " + said if said else ""))


# ---------------------------------------------------------------- a team's facts

# facts = {"memory": [entry], "pages": {name: text}, "lines": {line key: record}, "forgotten": [{"tag", "text", "rel",
# "time", "by"}]}: what the facts branch holds, and what is here of it
VERSION = 1  # of the team's format (team.json's `version`) this claudentity reads and writes
MAX_FILE = 1024 * 1024  # bytes of one file of the team that are read
MAX_PAGES = 200
DEVICE = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)\.md")  # Windows opens a device for these names, in any folder
LINE_KEY = re.compile(r"(?:memory\.md|pages/[a-z0-9-]+\.md)#[0-9a-f]{12}")


def _empty():
    return {"memory": [], "pages": {}, "lines": {}, "forgotten": []}


def _page_name(name):
    return bool(wiki.PAGE.fullmatch(name)) and name not in wiki.TOP and not DEVICE.fullmatch(name)


def _bullet(entry):
    return "- " + entry


def _rows(facts):
    """{file: its lines} of facts."""
    out = {"memory.md": [_bullet(e) for e in facts["memory"]]}
    out.update(("pages/" + n, facts["pages"][n].rstrip("\n").split("\n")) for n in sorted(facts["pages"]))
    return out


def _keys(facts):
    """{key: line} of the lines of facts that get a record."""
    return dict((prov.key(rel, l), l) for rel, rows in _rows(facts).items() for l in rows if prov.eligible(rel, l))


def _rel(key):
    return key.split("#", 1)[0]


def _json(text):
    try:
        return json.loads(text or "")
    except (ValueError, RecursionError):
        return None


def _entries(text):
    return list(dict.fromkeys(" ".join(e.split()) for e in wiki.entries_of(text)))


def _forgotten(data):
    """The well-formed entries of a forgotten.json's value, one for each tag; None when it is no list."""
    if not isinstance(data, list):
        return None
    out = {}
    for e in data:
        try:
            got = prov._plain_fields(e, {"tag": 8, "text": 2000, "rel": 60, "time": 20, "by": 80})
        except (AttributeError, TypeError):
            continue
        rel = got.get("rel") or ""
        if re.fullmatch(r"[0-9a-f]{8}", got.get("tag") or ""):
            out[got["tag"]] = {"tag": got["tag"], "text": got.get("text") or None,
                               "rel": rel if rel == "memory.md" or rel.startswith("pages/") and _page_name(rel[6:]) else None,
                               "time": got.get("time") or "", "by": got.get("by") or None}
    return list(out.values())


def _facts_in(read, names):
    """The facts in the files `read(rel)` gives (a text, None: no such file), with the pages `names`. `lines` holds the
    records as they stand there; `forgotten` is None when its file is missing or broken."""
    pages = dict((n, (read("pages/" + n) or "").strip("\n")) for n in names)
    facts = {"memory": _entries(read("memory.md")), "pages": dict((n, t + "\n") for n, t in pages.items() if t.strip()),
             "forgotten": _forgotten(_json(read("forgotten.json")))}
    meta = _json(read(".meta.json"))
    records = meta.get("lines") if isinstance(meta, dict) else None
    records = records if isinstance(records, dict) else {}
    facts["lines"] = dict((k, records[k]) for k in _keys(facts) if isinstance(records.get(k), dict))
    return facts


def load(folder, base=None):
    """The facts in the team's wiki `folder`. A file that is missing was not emptied by anybody (every sync writes them
    all): what it held is taken from `base`. One that cannot be read raises OSError, so it never counts as empty."""
    def read(rel):
        path = os.path.join(folder, *rel.split("/"))
        return wiki.CONTROL.sub("", files.read_text(path, errors="replace")) if os.path.exists(path) else None
    there = os.path.join(folder, "pages")
    facts = _facts_in(read, [n for n in sorted(os.listdir(there)) if _page_name(n)] if os.path.isdir(there) else [])
    base = base or _empty()
    if read("memory.md") is None:
        facts["memory"] = list(base["memory"])
    if not os.path.isdir(there):
        facts["pages"] = dict(base["pages"])
    if facts["forgotten"] is None:
        facts["forgotten"] = list(base["forgotten"])
    for k in _keys(facts):
        if k not in facts["lines"] and k in base["lines"]:
            facts["lines"][k] = base["lines"][k]
    return facts


# ---------------------------------------------------------------- merging

def _said(record):
    return str((record or {}).get("said") or (record or {}).get("learned") or "")


def _three(base, mine, theirs):
    """What is left of one value two sides may have changed, mine when both did; None is a value that is not there."""
    return theirs if mine == base else mine


def _merge_list(base, mine, theirs):
    was, have, there = set(base), set(mine), set(theirs)
    return [x for x in theirs if x in have or x not in was] + [x for x in mine if x not in was and x not in there]


def _merge_file(base, mine, theirs):
    """`git merge-file` of three texts; None when the changes overlap."""
    tmp = tempfile.mkdtemp(prefix="claudentity-team-")
    try:
        for name, text in (("mine", mine), ("base", base), ("theirs", theirs)):
            with open(os.path.join(tmp, name), "wb") as f:
                f.write(text.encode("utf-8"))
        p = _run(["merge-file", "-p", "-q", "mine", "base", "theirs"], _env(), tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return p.stdout.decode("utf-8") if p.returncode == 0 else None


def _merge_page(base, mine, theirs):
    """(the page's text or None, the lines of mine it leaves out)."""
    if mine == theirs or mine == base:
        return theirs, []
    if theirs == base:
        return mine, []
    text = _merge_file(base or "", mine, theirs) if mine and theirs else None
    if text is not None:
        return text, []
    known = set(prov.norm(l) for t in (base, theirs) for l in (t or "").split("\n"))
    return theirs, [l for i, l in enumerate((mine or "").split("\n"))
                    if l.strip() and prov.norm(l) not in known and not (i == 0 and wiki.WHEN.match(l.strip()))]


def _without(facts, rel, drop):
    """Take the lines of file `rel` whose key is in `drop` out of facts; a page left without content goes."""
    if rel == "memory.md":
        facts["memory"] = [e for e in facts["memory"] if prov.key(rel, _bullet(e)) not in drop]
    elif rel[6:] in facts["pages"]:
        rows = [l for l in facts["pages"][rel[6:]].rstrip("\n").split("\n") if prov.key(rel, l) not in drop]
        _set_page(facts, rel[6:], rows)


def _set_page(facts, name, rows):
    if [l for l in rows if l.strip() and not wiki.WHEN.match(l.strip())]:
        facts["pages"][name] = "\n".join(rows) + "\n"
    else:
        facts["pages"].pop(name, None)


def merge(base, mine, theirs):
    """(the facts both sides' changes since `base` make, [(page, [my lines that overlap with theirs])]). Pure: it
    reads and changes nothing but its arguments' copies."""
    out, lost = _empty(), []
    out["memory"] = _merge_list(base["memory"], mine["memory"], theirs["memory"])
    for name in sorted(set(mine["pages"]) | set(theirs["pages"])):
        text, left_out = _merge_page(*(side["pages"].get(name) for side in (base, mine, theirs)))
        if text is not None:
            out["pages"][name] = text
        if left_out:
            lost.append((name, left_out))

    def record(k):
        """A record is no change of its own: one side's is kept when the other has none. The side that left it as it
        was gives way: two members whose own records of one line differ would else push them in turn for ever."""
        old, my, their = (side["lines"].get(k) for side in (base, mine, theirs))
        return _three(old, my, their) if my and their else my or their

    # one line reworded on both sides: the wording said later
    new = {}
    for side, other in ((mine, theirs), (theirs, mine)):
        known = set(base["memory"]) | set(other["memory"])
        for e in side["memory"]:
            was = (side["lines"].get(prov.key("memory.md", _bullet(e))) or {}).get("was")
            if was and e not in known:
                new.setdefault(was, {}).setdefault(side is mine, []).append(prov.key("memory.md", _bullet(e)))
    for both in new.values():
        if len(both) == 2:
            when = dict((k, max(_said(record(x)) for x in both[k])) for k in both)
            _without(out, "memory.md", both[when[True] <= when[False]])

    tags = [dict((e["tag"], e) for e in side["forgotten"]) for side in (base, mine, theirs)]
    for tag in _merge_list(*(list(t) for t in tags)):
        old, my, their = (t.get(tag) for t in tags)
        both = my and their and my != old and their != old
        out["forgotten"].append(max((their, my), key=lambda e: e["time"]) if both else _three(old, my, their) if my and their
                                else my or their)
    # a forgotten line that is there again: the later of the two, what was said or the forgetting
    if out["forgotten"]:
        when = dict((e["tag"], e["time"]) for e in out["forgotten"])
        for k in _keys(out):
            tag = k.split("#")[1][:8]
            if tag in when and _said(record(k)) > when[tag]:
                out["forgotten"] = [e for e in out["forgotten"] if e["tag"] != tag]
            elif tag in when:
                _without(out, _rel(k), [k])
        newest = sorted((e["time"] for e in out["forgotten"]), reverse=True)[:KEEP_FORGOTTEN]
        out["forgotten"] = [e for e in out["forgotten"] if e["time"] >= newest[-1]] if newest else []
    out["lines"] = dict((k, record(k)) for k in _keys(out) if record(k))
    return out, lost


KEEP_FORGOTTEN = 200  # forgotten facts a team keeps (more only when they were forgotten in one second)


# ---------------------------------------------------------------- what comes in

def _clean_record(record, text):
    got = prov._team_record(record, text)
    if got is not None:
        del got["text"]  # the line says it
    return got


def _readable(text):
    """Whether a session may be shown `text` somebody else wrote."""
    try:
        wiki.scan(text)
        return True
    except wiki.WikiError:
        return False


def _visible(facts):
    """(`facts` as they may be shown here, {file: the numbers of its hidden lines}). What wiki.scan refuses is hidden: it
    is not written here, and a push leaves it there (_with_hidden)."""
    out, hidden = _empty(), {}
    for rel, rows in _rows(facts).items():
        bad = set(i for i, l in enumerate(rows) if not _readable(l))
        left = [l for i, l in enumerate(rows) if i not in bad]
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in left]
        elif _readable("\n".join(left)):
            _set_page(out, rel[6:], left)
        if rel != "memory.md" and rel[6:] not in out["pages"]:  # refused as a whole, or nothing else in it
            bad = set(range(len(rows)))
        hidden[rel] = bad
    out["lines"] = dict((k, facts["lines"][k]) for k in _keys(out) if k in facts["lines"] and
                        _readable("\n".join(_strings(facts["lines"][k]))))
    out["forgotten"] = [_shown_entry(e) for e in facts["forgotten"]]
    return out, hidden


def _strings(value):
    """Every text in a record."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def _shown_entry(e):
    return dict(e, text=e["text"] if _readable(e["text"]) else None, by=e["by"] if _readable(e["by"]) else None)


def _put_hidden(rows, theirs, bad):
    """`rows` with the lines of `theirs` numbered `bad`, each after the line it follows there."""
    out, at = list(rows), 0
    for i, l in enumerate(theirs):
        if i in bad:
            if l not in rows:
                out.insert(at, l)
                at += 1
        elif l in out[at:]:
            at = out.index(l, at) + 1
    return out


def _with_hidden(facts, theirs, hidden):
    """What to push for `facts`: with what _visible hid of `theirs`."""
    out, rows, there = dict(facts, pages=dict(facts["pages"])), _rows(facts), _rows(theirs)
    for rel, bad in hidden.items():
        if bad and rel == "memory.md":
            out["memory"] = [l[2:] for l in _put_hidden(rows[rel], there[rel], bad)]
        elif bad:
            out["pages"][rel[6:]] = "\n".join(_put_hidden(rows.get(rel, []), there[rel], bad)) + "\n"
    out["lines"] = dict((k, facts["lines"].get(k) or theirs["lines"][k]) for k in _keys(out)
                        if k in facts["lines"] or k in theirs["lines"])
    full = dict((e["tag"], e) for e in theirs["forgotten"])
    out["forgotten"] = [full[e["tag"]] if e["tag"] in full and _shown_entry(full[e["tag"]]) == e else e
                        for e in facts["forgotten"]]
    return out


def _fetch_facts(remote, base):
    """(the facts branch's facts, its pages that are not read: too large, too many, a name Windows cannot have). What is
    not read or broken there counts as unchanged: it is as in `base`, the facts of the last sync."""
    commit = remote.facts_commit()
    there = remote.listing(commit) if commit else {}
    listed = sorted(p for p in there if p.startswith("pages/") and p.count("/") == 1)
    names = [p[6:] for p in listed if _page_name(p[6:]) and there[p][1] <= MAX_FILE][:MAX_PAGES]
    if "memory.md" in there and there["memory.md"][1] > MAX_FILE:
        raise TeamError("the memory.md on the branch %s is over %d bytes: nothing was received or sent. Shorten it there"
                        % (BRANCH, MAX_FILE))
    want = [p for p in ("memory.md", ".meta.json", "forgotten.json") if p in there and there[p][1] <= MAX_FILE]
    want += ["pages/" + n for n in names]
    texts = dict(zip(want, remote.contents([there[p][0] for p in want]))) if want else {}

    def read(rel):  # as files.read_text and wiki._read read it once it is here
        if rel in texts:
            text = texts[rel].decode("utf-8", "replace")
            return wiki.CONTROL.sub("", text[text.startswith(u"\ufeff"):].replace("\r\n", "\n").replace("\r", "\n"))
    facts = _facts_in(read, names)
    lines = _keys(facts)
    records = dict((k, _clean_record(r, prov.norm(lines[k]))) for k, r in facts["lines"].items())
    facts["lines"] = dict((k, r) for k, r in records.items() if r is not None)
    unread = set(p[6:] for p in listed) - set(names)
    facts["pages"].update((n, base["pages"][n]) for n in unread if n in base["pages"])
    facts["lines"].update((k, r) for k, r in base["lines"].items() if _rel(k)[6:] in unread)
    if facts["forgotten"] is None:
        facts["forgotten"] = base["forgotten"]
    return facts, unread


def _fetch_default(remote, link):
    """{"soul": the description, "rules": [entry]} of the default branch's .claudentity/, only what is there: no soul or
    rules come from anywhere else. TeamError when its team.json says this claudentity must leave the team's data alone."""
    commit, folder, texts = remote.default_commit(), POINTER.split("/")[0], {}
    for name in remote.names(commit, folder) if commit else ():
        if name in ("team.json", "soul.md", "rules.md"):
            data = remote.read(commit, folder + "/" + name)
            if data is not None and len(data) <= MAX_FILE:
                texts[name] = wiki.CONTROL.sub("", data.decode("utf-8-sig", "replace"))
    data, out = _json(texts.get("team.json")), {}
    ours = isinstance(data, dict) and data.get("format") == FORMAT and type(data.get("version")) is int
    if ours and data["version"] > VERSION:
        raise TeamError("the team's data has a newer format (%d) than this claudentity knows: update claudentity. "
                        "Until then nothing is received or sent" % data["version"])
    if ours and data.get("id") != link["team"]:
        raise TeamError("the repository belongs to another team now: nothing was received or sent")
    if "soul.md" in texts:
        out["soul"] = " ".join(" ".join(l for l in texts["soul.md"].splitlines() if not l.startswith("#")).split())
    if "rules.md" in texts or ours:  # a team without a rules.md has no rules; without a team.json nothing is known
        out["rules"], size = [], 0
        for e in _entries(texts.get("rules.md")):
            size += len(e) + 3
            if size <= wiki.RULES_CHARS and _readable(e):
                out["rules"].append(e)
            else:
                core.log_feedback("team", "a rule of the team is left out here: refused by the check, or over the %d "
                                  "characters of rules a session is shown" % wiki.RULES_CHARS)
    return out


# ---------------------------------------------------------------- what goes out

def _screen(facts, theirs, shown, approved, env):
    """(`facts` without what may not leave this machine, [(file, line, why)] of the lines taken out). Checked is all that
    `theirs` (the remote's facts; `shown`: those visible here) does not hold. A line taken out that had replaced one of
    the team's leaves that one in its place."""
    out, held = dict(facts, pages=dict(facts["pages"])), []
    replaced, there = _keys(shown), _rows(theirs)

    def tag(rel, line):
        return prov.key(rel, line).split("#")[1][:8]

    def refused(rel, line):
        got = share.check(line, env)
        return got[0] if got and (got[0] == "secret" or tag(rel, line) not in approved) else None

    for rel, rows in _rows(facts).items():
        old = there.get(rel, [])
        known = set(prov.norm(l) for l in old)
        added = [i for i, l in enumerate(rows) if l.strip() and prov.norm(l) not in known]
        why = dict((i, refused(rel, rows[i])) for i in added)
        if rel != "memory.md" and added:
            why = _screen_page(rel[6:], rows, added, why, [i for i in added if tag(rel, rows[i]) in approved], not old, env)
        if not any(why.values()):
            continue
        left = []
        for i, l in enumerate(rows):
            if not why.get(i):
                left.append(l)
            elif i == 0 and rel != "memory.md" and wiki.WHEN.match(l.strip()):
                left += [o for o in old[:1] if wiki.WHEN.match(o.strip())]
            else:
                held.append((rel, l, why[i]))
                was = replaced.get((facts["lines"].get(prov.key(rel, l)) or {}).get("was"))
                if was and was not in rows and was not in left:
                    left.append(was)
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in left]
        else:
            _set_page(out, rel[6:], left)
    out["lines"] = {}
    for k in _keys(out):
        rec = facts["lines"].get(k) or shown["lines"].get(k)
        if rec:
            out["lines"][k] = rec if rec == shown["lines"].get(k) else _screen_record(rec, env)
    entries = dict((e["tag"], e) for e in shown["forgotten"])
    out["forgotten"] = []
    for e in facts["forgotten"]:
        if e != entries.get(e["tag"]):
            name = (e["rel"] or "")[6:-3] if (e["rel"] or "").startswith("pages/") and e["rel"] not in there else ""
            if share.check(name, env):
                e = dict(e, text=None, rel=None)
            got = share.check(e["text"], env)
            if got and (got[0] == "secret" or e["tag"] not in approved):
                e = dict(e, text=None)
        out["forgotten"].append(e)
    return out, held


def _screen_page(name, rows, added, why, approved, new, env):
    """`why` ({number of an added line: why it stays, or None}) of page `name` with what only the page as a whole shows."""
    import learn
    starts, text = [], ""
    for i in added:
        starts.append((len(text), i))
        text += rows[i] + "\n"
    for block in learn.PEM_KEY.finditer(text):  # a key's inner lines have no form of their own
        why.update((i, "secret") for at, i in starts if at + len(rows[i]) > block.start() and at < block.end())
    whole = share.check(name[:-3], env) if new else None  # a page that is not there yet: its name goes out too
    head = added[0] == 0 and wiki.WHEN.match(rows[0].strip())
    whole = whole[0] if whole else why.get(0) if head else None
    if whole and whole != "secret" and approved:  # the user shared a line of it, having read where it stands
        whole = None
        why.update({0: None} if head else {})
    if whole:
        why = dict((i, why[i] or whole) for i in added)
    rest = [i for i in added if not why[i]]
    if wiki.secret_problem("\n".join(rows[i] for i in rest)):  # split over lines: which of them it is cannot be told
        why.update((i, "secret") for i in rest)
    return why


def _screen_record(record, env):
    """`record` without the paths, symbols and names in it that fail the check (`by` is who shares it: not checked)."""
    def ok(text):
        return not share.check(text, env)
    out = dict(record)
    if "repo" in out:
        out["repo"] = dict((k, v) for k, v in out["repo"].items() if k == "slug" and not wiki.secret_problem(v) or ok(v))
    if "files" in out:
        out["files"] = [dict(x, symbols=[s for s in x.get("symbols") or [] if ok(s)]) for x in out["files"]
                        if ok(x["path"]) and not prov.OUTSIDE.search(x["path"])]
    if not LINE_KEY.fullmatch(out.get("was") or ""):
        out.pop("was", None)
    return out


def _blobs(facts):
    """{path: content} of the files of the facts branch."""
    def js(value):
        return json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    out = dict(("pages/" + n, text) for n, text in facts["pages"].items())
    out.update({"memory.md": "".join(_bullet(e) + "\n" for e in facts["memory"]), "forgotten.json": js(facts["forgotten"]),
                ".meta.json": js({"version": VERSION, "lines": facts["lines"]})})
    return dict((p, text.encode("utf-8", "replace")) for p, text in out.items())


# ---------------------------------------------------------------- this machine's files of a team

LOCK_WAIT = 60  # seconds a sync waits for another sync of the same team
RECORDS_WAIT = 30  # ... and for the records lock
TRIES = 3  # times a sync starts over because somebody else pushed first
MESSAGE = "claudentity: sync [skip ci]"


def _state(ident, name):
    return os.path.join(core.team_dir(ident), name)


def hold(ident, rel, text, why):
    """Note in held.json that the line `text` of file `rel` (with its bullet or without) stays on this machine, and why:
    "secret" (its text is not kept), "word", "env", "me", "folder", "review" or "conflict". For a caller that holds the
    records lock."""
    import learn
    entry = {"tag": learn.key_tag(prov.key(rel, text)), "rel": rel, "text": None if why == "secret" else prov.norm(text),
             "why": why, "time": wiki.stamp()}
    rows = core.read_json(_state(ident, "held.json"), [])
    rows = [r for r in rows if isinstance(r, dict) and r.get("tag") != entry["tag"]] if isinstance(rows, list) else []
    core.write_json_atomic(_state(ident, "held.json"), rows + [entry])


def _to_own(own, rel, rows, when, records):
    """Write the lines `rows` of the team's file `rel` to the user's own notes: to memory.md, or to the own page of that
    name (`when`: the first line of a new one), with their `records`. A line that is there is left as it is."""
    placed = []  # (file, line, the line's key in the team's wiki)
    if rel != "memory.md":
        name, cur = rel[6:], wiki.read(own, rel[6:])
        have = set(prov.norm(l) for l in (cur["text"] or "").split("\n"))
        add = [l for l in rows if prov.norm(l) not in have]
        head = (cur["text"] or when or "when: notes on %s" % name[:-3].replace("-", " ")).rstrip("\n")
        try:
            if add:
                wiki.write(own, name, "\n".join([head] + add) + "\n", cur["base"], "team", "lines that are not shared", dup_ok=True)
            placed = [(rel, l, prov.key(rel, l)) for l in rows]
        except wiki.WikiError:  # the page is full: memory.md has no cap
            pass
    if not placed:
        for l in rows:
            text = prov.norm(l)
            try:
                wiki.memory_add(own, "memory", text, "team", dup_ok=True)
                placed.append(("memory.md", _bullet(text), prov.key(rel, l)))
            except wiki.WikiError:
                pass  # refused there too: held.json has it

    def go(meta):
        for to, line, k in placed:
            if isinstance(records.get(k), dict):
                meta["lines"].setdefault(prov.key(to, line), dict(records[k], text=prov.norm(line)[:prov.MAX_TEXT]))
    wiki.meta_update(own, go)


def _write_wiki(folder, facts):
    """Make the team's wiki `folder` hold `facts`, writing only what differs. Its other files (.roots, log.md) stay."""
    there = os.path.join(folder, "pages")
    os.makedirs(there, exist_ok=True)
    for name in sorted(os.listdir(there)):
        if _page_name(name) and name not in facts["pages"]:
            os.remove(os.path.join(there, name))
    texts = dict(("pages/" + n, text) for n, text in facts["pages"].items())
    texts["memory.md"] = "".join(_bullet(e) + "\n" for e in facts["memory"])
    for rel, text in sorted(texts.items()):
        path = os.path.join(folder, *rel.split("/"))
        if not os.path.exists(path) or files.read_text(path, errors="replace") != text:
            wiki._write(path, text)
    lines = _keys(facts)
    wiki.meta_update(folder, lambda meta: meta.update(lines=dict(
        (k, dict(r, text=prov.norm(lines[k])[:prov.MAX_TEXT])) for k, r in facts["lines"].items())))
    if core.read_json(os.path.join(folder, "forgotten.json"), None) != facts["forgotten"]:
        core.write_json_atomic(os.path.join(folder, "forgotten.json"), facts["forgotten"])
    wiki.rebuild_index(folder)


def _read_base(ident):
    """base.json: {"commit", "facts"} what the team's wiki was last level with, "log" learned.log's size then, "pending"
    {"commit", "facts"} a push whose outcome is not known. None before the first sync."""
    path = _state(ident, "base.json")
    if not os.path.exists(path):
        return None
    base = core.user_json(path)
    ok = all(isinstance(x, dict) and isinstance(x.get("facts"), dict) and
             all(type(x["facts"].get(k)) is type(v) for k, v in _empty().items())
             for x in (base, base.get("pending") or base))
    if not ok:  # without it, what others removed cannot be told from what was added here, and would go back to them
        raise TeamError("%s is damaged: nothing was received or sent. Leave the team (`claudentity team leave`) and "
                        "join it again" % prov.fwd(path))
    return base


def _write_base(ident, commit, facts, pending=None):
    import learn
    base = {"commit": commit, "facts": facts, "log": learn.learned_size()}
    core.write_json_atomic(_state(ident, "base.json"), dict(base, pending=pending) if pending else base)


def _slug_at(root):
    """The slug of the checkout at `root` (its origin's), or None."""
    try:
        p = _run(["-C", root, "config", "--get", "remote.origin.url"], _env())
        return slug(p.stdout.decode("utf-8", "replace")) if p.returncode == 0 else None
    except TeamError:
        return None


def _checkout(cwd, link):
    """{slug: checkout} of the checkout holding `cwd` when its pointer names the team, else {}."""
    there = pointer(cwd) if cwd else None
    if not there or there["id"] != link["team"]:
        return {}
    root = prov.git_info(cwd)["main_root"]
    return {_slug_at(root) or slug(there["url"]): root}


def _outgoing(facts, base, author, roots):
    """`facts` as teammates get them: the records this machine wrote become team records, `by` the author. `roots` gets
    {slug: checkout} of their repositories: the records do not say any more where those are here."""
    lines, slugs = _keys(facts), {}
    out = dict(facts, lines={})
    for k, rec in facts["lines"].items():
        if rec.get("session") or not rec.get("by") and k not in base["lines"]:
            repo = rec.get("repo") if isinstance(rec.get("repo"), dict) else {}
            root = repo.get("main_root") or repo.get("root")
            if isinstance(root, str) and root not in slugs:
                slugs[root] = _slug_at(root) if os.path.isdir(root) else None
                if slugs[root]:
                    roots[slugs[root]] = prov.fwd(root)
            rec = prov.team_record(rec, author, slugs.get(root))
        rec = _clean_record(rec, prov.norm(lines[k]))  # the form it comes back in
        if rec is not None:
            out["lines"][k] = rec
    return out


# ---------------------------------------------------------------- syncing

def _changes(before, after):
    """([key of a line only `after` has], [one only `before` has that none of those replaced], {new key: the keys it
    replaced}) of two facts."""
    old, now = _keys(before), _keys(after)
    new, gone, replaced = [k for k in now if k not in old], [k for k in old if k not in now], {}
    for k in new:
        was = (after["lines"].get(k) or {}).get("was")
        if was in gone:
            gone.remove(was)
            replaced[k] = [was]
    return new, gone, replaced


def _log_received(ident, mine, merged, changes, since):
    """Lines others learned or removed, into learned.log: what sessions are shown as learned elsewhere. A page's are one
    row. `since`: the log's size at the last finished sync; a row written after it is an interrupted one's."""
    import learn
    new, gone, replaced = changes
    lines = dict(_keys(mine), **_keys(merged))
    forgot = dict((e["tag"], e["by"]) for e in merged["forgotten"])
    groups = {}  # (file, or the key of a memory line; added?): keys
    for keys, added in ((new, True), (gone, False)):
        for k in keys:
            groups.setdefault((k if _rel(k) == "memory.md" else _rel(k), added), []).append(k)
    rows = []
    for (what, added), keys in groups.items():
        if not added and (what, True) in groups:
            continue  # a page's row of new lines tells what they replaced
        rel, text = _rel(what), prov.norm(lines[keys[0]])
        row = {"time": wiki.stamp(), "identity": ident, "wiki": learn.TEAM, "session": None,
               "target": "memory" if rel == "memory.md" else "page"}
        if row["target"] == "page":
            text = "page %s: %s (%s%d lines)" % (rel[6:], learn._short(text), "+" if added else "-", len(keys))
        if added:
            row.update(key=keys[0], by=(merged["lines"].get(keys[0]) or {}).get("by"), text=text)
            took = [x for k in keys for x in replaced.get(k, [])] + groups.get((what, False), [])
        else:
            row.update(action="remove", by=forgot.get(learn.key_tag(keys[0])), text="removed: " + text)
            took = keys
        rows.append(dict(row, replaces=took) if took else row)

    def same(r):
        return r.get("action"), r.get("key"), r.get("replaces")
    if since > learn.learned_size():
        since = 0
    done = [same(r) for r in learn.read_learned(since)[0] if r.get("identity") == ident and learn.received(r)]
    rows = [r for r in rows if same(r) not in done]
    if rows:
        os.makedirs(learn.learn_dir(), exist_ok=True)
        with open(learn.learned_path(), "a", encoding="utf-8", newline="\n") as f:
            f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _apply_default(name, own, folder, default):
    """The approved soul and rules: the soul into the identity's own folder, the rules into the team's wiki."""
    if default.get("soul") and default["soul"] != wiki.soul_about(own):
        try:
            wiki.write_soul(own, name, default["soul"])
        except wiki.WikiError:
            core.log_feedback("team", "the soul.md of the team of %s is not used: refused by the check, or over %d "
                              "characters" % (name, wiki.SOUL_CHARS))
    if "rules" in default:
        text = "".join(_bullet(e) + "\n" for e in default["rules"])
        if (wiki.read_text(os.path.join(folder, "rules.md")) or "") != text:
            wiki._write(os.path.join(folder, "rules.md"), text)


def _receive(name, ident, link, base, author, roots, came, default, done):
    """The part of a sync under the records lock: merge what came into the team's wiki, and move what may not leave this
    machine to the own notes. Returns what the facts branch should show. In an order in which a stop anywhere loses
    nothing: what is taken out of the team's wiki is first written where it goes, and base.json, which says what the wiki
    is level with, comes last."""
    import learn
    if core.identities().get(name) != ident or core.team_link(name) != link:
        raise TeamError("identity %s was renamed, removed or unlinked during the sync" % name)
    own, folder = core.identity_wiki_path(name), _state(ident, "wiki")
    commit, theirs, shown, unread = came
    facts = base["facts"]
    raw = load(folder, facts) if os.path.isdir(folder) else facts
    mine = _outgoing(raw, facts, author, roots)
    merged, lost = merge(facts, mine, shown)
    env, overlap = share.machine(), []
    for page, rows in lost:  # together: a key block's inner lines have no form of their own
        why = dict((i, "secret" if wiki.secret_problem(l) else None) for i, l in enumerate(rows))
        why = _screen_page(page, rows, sorted(why), why, False, False, env)
        overlap += [("pages/" + page, l, why[i] or "conflict") for i, l in enumerate(rows)]

    gone_home = set(prov.key(rel, l) for rel, l, _ in overlap)
    new, gone, replaced = _changes(mine, merged)
    gone = [k for k in gone if k not in gone_home]
    done["pulled"] += len(new) + len(gone)
    _log_received(ident, mine, merged, (new, gone, replaced), base.get("log") or 0)
    known = set(e["tag"] for e in mine["forgotten"])
    tags = [e["tag"] for e in merged["forgotten"] if e["tag"] not in known]
    if tags:
        learn.forget_links(ident, learn.team_owner(ident), None, None, tags=tags)

    approved = core.read_json(_state(ident, "approved.json"), [])
    approved = set(t for t in approved if isinstance(t, str)) if isinstance(approved, list) else set()
    kept, held = _screen(merged, theirs, shown, approved, env)
    held = overlap + held
    done["held"] += len(held)
    for rel in sorted(set(rel for rel, _, why in held if why != "secret")):
        page = mine["pages"].get(rel[6:], "").split("\n")[0]
        _to_own(own, rel, [l for r, l, why in held if r == rel and why != "secret"],
                page if wiki.WHEN.match(page) and len(page) <= wiki.WHEN_CHARS and _readable(page) else None, raw["lines"])
    for rel, l, why in held:
        hold(ident, rel, l, why)
    _write_wiki(folder, kept)
    _apply_default(name, own, folder, default)
    if roots:
        path = os.path.join(folder, prov.ROOTS_FILE)
        now = dict(core.user_json(path), **roots)
        if now != core.user_json(path):
            core.write_json_atomic(path, now)
    _write_base(ident, commit, shown)
    for n in unread:  # what is there of it is not known here: it stays as it is
        kept["pages"].pop(n, None)
        if n in shown["pages"]:
            kept["pages"][n] = shown["pages"][n]
    kept["lines"] = dict((k, kept["lines"].get(k) or shown["lines"][k]) for k in _keys(kept)
                         if k in kept["lines"] or k in shown["lines"])
    return kept


def _sync(name, ident, link, cwd, done):
    """sync's work, under the team's lock; `done` gets the counts."""
    remote = Remote(_state(ident, "repo"), link["url"], user_name(cwd or core.claudentity_home()))
    for _ in range(TRIES):
        remote.fetch()
        base, commit = _read_base(ident), remote.facts_commit()
        if base and base.get("pending") and remote.holds(base["pending"]["commit"]):
            base.update(base["pending"])  # that push arrived: what it held is no change of this machine any more
        if base and base.get("commit") and not commit:
            raise TeamError("the branch %s, which held the team's facts, is gone from the repository. Nothing was sent, and "
                            "the facts stay here. To bring it back: git --git-dir \"%s\" push %s %s:refs/heads/%s . If the "
                            "team has ended: claudentity team leave %s"
                            % (BRANCH, prov.fwd(remote.path), remote.url, base["commit"], BRANCH, name))
        if not os.path.isdir(_state(ident, "wiki")):  # the copy here is gone, not the team's facts: it is made anew
            base = None
        base = base or {"facts": _empty()}
        default = _fetch_default(remote, link)
        theirs, unread = _fetch_facts(remote, base["facts"])
        shown, hidden = _visible(theirs)
        roots = _checkout(cwd, link)
        with core.locked(timeout=RECORDS_WAIT):
            kept = _receive(name, ident, link, base, remote.author, roots, (commit, theirs, shown, unread), default, done)
        before, after = _blobs(theirs), _blobs(_with_hidden(kept, theirs, hidden))
        change = dict((p, after.get(p)) for p in set(before) | set(after) if before.get(p) != after.get(p) or not commit)
        if commit and not change:
            return
        for p, b in change.items():
            if b is not None and len(b) > MAX_FILE:
                raise TeamError("%s would be over %d bytes for the team: nothing was sent" % (p, MAX_FILE))
        sent = remote.commit(change, commit, commit is not None, MESSAGE)
        _write_base(ident, commit, shown, {"commit": sent, "facts": kept})
        try:
            remote.push(sent, BRANCH)
        except Rejected:
            continue
        _write_base(ident, sent, kept)
        new, gone, _ = _changes(shown, kept)
        done["pushed"] += len(new) + len(gone)
        return
    raise TeamError("others pushed at the same time, %d times in a row: what was learned here goes with the next sync" % TRIES)


def _write_status(ident, error):
    """status.json: {"synced": when the last sync without an error was, "error": the last one's, "told": whether the user
    was told of that error}."""
    path = _state(ident, "status.json")
    old = core.user_json(path)
    core.write_json_atomic(path, {"synced": old.get("synced") if error else wiki.stamp(), "error": error,
                                  "told": bool(error and error == old.get("error") and old.get("told"))})


def sync(name, cwd=None):
    """Bring what the team of identity `name` learned here, and what was learned here to the team. {"pulled", "pushed",
    "held": lines received, sent, kept on this machine, "error": None or why it stopped; what was not sent goes with the
    next sync}. `cwd`: where the user works (their git name; the checkout, when it is one of the team's). Does nothing for an
    identity without a team. Never raises. Not for a caller that holds the records lock."""
    done = {"pulled": 0, "pushed": 0, "held": 0, "error": None}
    ident = None
    try:
        link = core.team_link(name)
        ident = core.identities().get(name) if link else None
        if not ident:
            return done
        import learn
        learn.use_lock()
        with core.locked("team-" + ident, LOCK_WAIT):
            try:
                _sync(name, ident, link, cwd, done)
            except (TeamError, core.StateError) as e:
                done["error"] = str(e)
            except OSError as e:
                done["error"] = "cannot read or write the team's files here: %s" % e
            except Exception as e:  # noqa: BLE001 - its text may hold a fact: only its kind is told
                done["error"] = "the sync failed: %s" % type(e).__name__
                core.log_feedback("team", "sync of %s: %s in %s" % (name, type(e).__name__, _where(e)))
            _write_status(ident, done["error"])
    except (core.StateError, OSError) as e:
        done["error"] = str(e)
    return done


def _where(e):
    """The function and line an exception came from."""
    last = traceback.extract_tb(e.__traceback__)[-1]
    return "%s:%d" % (last.name, last.lineno)
