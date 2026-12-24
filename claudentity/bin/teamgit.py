"""A team's repository: its URL, the pointer file that names it, and git run on a bare copy of it (Remote)."""
import os
import re
import shutil
import subprocess
import tempfile
import time

import core
import prov
import teamfacts


class TeamError(Exception):
    """Something about the team's repository did not work. Its text never holds a credential."""
    unsent = False  # of a push: whether it is certain that nothing arrived. Not after a time-out or a lost connection


class Rejected(TeamError):
    """Somebody else pushed first: fetch, merge, try again."""
    unsent = True


class AuthError(TeamError):
    """The repository refuses this user, or there is none: it stays so until the user does something."""
    unsent = True


# ---------------------------------------------------------------- the repository's URL

_HOST = r"(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*|\[[0-9A-Fa-f:.]+\])"
_USER = r"(?P<user>[A-Za-z0-9_][A-Za-z0-9._%+~-]*)"
_REST = r"(?P<port>:\d+)?/(?P<path>[^\s@?#\\]+)"  # no `@`: it would be the rest of a password with a `/` in it
HTTPS = re.compile(r"https://(?:[^/]*@)?" + _HOST + _REST)
SSH = re.compile(r"ssh://(?:" + _USER + r"(?::[^/]*)?@)?" + _HOST + _REST)
SCP = re.compile(_USER + "@" + _HOST + r":(?P<path>[^\s@:\\-][^\s@\\]*)")
FILE = re.compile(r"file://(?P<host>[A-Za-z0-9][A-Za-z0-9._-]*)?/(?P<path>[^\\]+)")


def parse_url(url):
    """(`url` without credentials, host or None, path). Raises TeamError, which does not repeat the URL."""
    url = url.strip() if isinstance(url, str) else ""
    if re.search(r"[\"'`<>]", url):  # never in a URL claudentity uses; a text Claude is shown would carry them
        raise TeamError("not a repository URL claudentity uses: it holds a quote, a backtick, < or >")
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
    return parse_url(url)[0]


def slug(url):
    """`host/owner/repo`: the same for every URL of one repository. A repository on this machine is `localhost/<its
    folder's name>`: teammates see slugs, and its path is not theirs to see."""
    _, host, path = parse_url(url)
    path = re.sub(r"\.git$", "", path.strip("/"))
    return "%s/%s" % (host.lower(), path) if host else "localhost/" + path.rsplit("/", 1)[-1]


def address(url):
    """What tells whether two URLs name one repository, or None."""
    try:
        _, host, path = parse_url(url)
    except TeamError:
        return None
    return (host or "").lower(), re.sub(r"\.git$", "", path.strip("/"))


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


def names_team(there, link):
    """Whether the pointer `there` (see pointer) names the team of `link`: its id, in the same repository. A pointer that
    anybody may have written can borrow a team's id (teamcmd.not_borrowed)."""
    if not there or there.get("id") != link.get("team"):
        return False
    here = address(there.get("url"))
    return here is not None and here == address(link.get("url"))


# ---------------------------------------------------------------- running git

LIMIT = 60  # seconds one git command may take
# The GIT_* variables a git of ours keeps: how to reach a server, and which configuration to read. All others go:
# inside a git hook they name the user's repository, index and objects, and some redirect or trace what git prints.
KEEP = re.compile(r"GIT_(?:SSH|SSH_COMMAND|SSH_VARIANT|SSL_\w+|HTTP_\w+|PROXY_\w+|EXEC_PATH"
                  r"|CONFIG_(?:GLOBAL|SYSTEM|NOSYSTEM|COUNT|KEY_\d+|VALUE_\d+))")


def git_env():
    """The environment of a git of ours: it never asks, opens no window and speaks English."""
    env = dict((k, v) for k, v in os.environ.items() if not k.startswith("GIT_") or KEEP.fullmatch(k))
    for k in ("SSH_ASKPASS", "LANGUAGE"):
        env.pop(k, None)
    # an empty GIT_ASKPASS: core.askPass and SSH_ASKPASS are not asked either
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS_REQUIRE="never",
               GIT_ALLOW_PROTOCOL="https:ssh:file", LC_ALL="C")
    return env


def run_git(args, env, cwd=None, input=None):
    """`git <args>`'s result; TeamError when git cannot run or takes longer than LIMIT."""
    kw = {"stdin": subprocess.DEVNULL} if input is None else {}
    try:
        p = core.run_timed([core.program("git", core.EXE)] + args, LIMIT, input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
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


REASON_CHARS = 100  # of an error the line above the prompt has room for
BEHIND = re.compile(r"warning:|Could not read from remote repository", re.I)  # beside or behind the reason, never the reason


QUOTED_PLACE = re.compile(r"(?<!\S)(?:for )?'[^']*[/\\:][^']*(?:'|$)")  # a URL or a path, and where the text was cut in one
LONG_PLACE = re.compile(r"(?<!\S)(?:[a-z][a-z+.-]*://|[a-z]:[/\\]|[/\\])\S{24,}?(?=:?(?:\s|$))", re.I)


def reason(error):
    """The part of a TeamError's text that says why, for one row: git's reason comes after its command, `fatal:` and the
    whole URL, or before a last line that only says that it gave up. Without the URL or the path it is about: the line's detail
    has them."""
    m = re.match(r"git [\w-]+ failed: (.*)", error, re.S)
    text = error
    if m:
        lines = [re.sub(r"^(?:(?:fatal|error|remote):\s*)+", "", l.strip(), flags=re.I) for l in m.group(1).split(" | ")]
        lines = [re.sub(r"^unable to access '[^']*':\s*", "", l) for l in lines if re.search(r"\w", l)]
        text = ([l for l in lines if not BEHIND.match(l)] or lines or [error])[0]
        text = LONG_PLACE.sub("...", QUOTED_PLACE.sub("", text)).strip() or text
        text = re.sub(r"\s+(?=:)", "", text)
    text = " ".join(text.split())
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS - 3].rsplit(" ", 1)[0] + "..."


UNKNOWN = "unknown"


def _author(name):
    """`name` as git takes it for a commit, "unknown" when nothing is left of it."""
    name = (name or "").encode("utf-8", "ignore").decode("utf-8")
    name = " ".join(re.sub(r"[\x00-\x1f\x7f<>]", " ", name).split())
    return name if name.strip(" .,:;\"'\\") else UNKNOWN


def user_name(cwd):
    """git's user.name in the checkout at `cwd`: the name the team sees on what the user shares, or "unknown"."""
    try:
        p = run_git(["-C", str(cwd), "config", "user.name"], git_env())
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
NO = ("rejected", "remote rejected")  # its answers that the branch was not changed; "remote failure" is none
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
        self._refs = None  # {ref: commit} of FACTS and DEFAULT, once read
        self._heads = None  # what `heads` found, for the next fetch

    # ---- git

    def _git(self, args, input=None, env=None, cwd=None, codes=(0,)):
        """`git <args>` in the bare repository; TeamError when its exit code is not one of `codes` (None: any)."""
        self._prepare()
        p = run_git(self._options + args, dict(self._environ, **(env or {})), cwd or self.path, input)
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
        env = dict(git_env(), GIT_DEFAULT_HASH="sha1")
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
                p = run_git(options + args, env, self.path)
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
        p = run_git(options + args, env, self.path)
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

    def empty(self):
        """Whether the remote has no branch and no tag at all."""
        return not self._out(["ls-remote", NAME])

    def has_branch(self, branch):
        """Whether the remote has `branch` now."""
        return bool(self._out(["ls-remote", NAME, "refs/heads/" + branch]))

    def first_branch(self):
        """The name an empty repository has for its default branch, "main" when it does not say. Only a clone tells."""
        self._prepare()
        tmp = tempfile.mkdtemp(prefix="claudentity-team-")
        try:
            args = ["clone", "-q", "--bare", "--template=", self.url, tmp]
            p = run_git(self._options[3:] + ["-c", "init.defaultBranch=main"] + args, self._environ, tmp)  # [3:]: not this repository's
            if p.returncode:
                raise _failed(args, p.stderr.decode("utf-8", "replace"))
            name = (core.read_text(os.path.join(tmp, "HEAD")).strip() + " ").partition("refs/heads/")[2].strip()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return name if name and name != BRANCH else "main"

    def heads(self):
        """(the commit of the facts branch, that of the default branch) at the remote now, None for one it has not."""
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
        self._heads = facts, head
        return self._heads

    def fetch(self):
        """Bring the facts branch, and the default branch's newest commit without its files' content (`read` gets
        what it needs), to what the remote has now (had, when `heads` was the last call): rewritten or deleted there is so
        here too."""
        facts, head = self._heads or self.heads()
        self._heads = self._refs = None
        for ref, source, want, how in ((FACTS, "refs/heads/" + BRANCH, facts, ["--no-filter"]),
                                       (DEFAULT, "HEAD", head, ["--depth", "1", "--no-filter" if self._whole
                                                                else "--filter=blob:none"])):
            have = self._commit_at(ref)
            if want and want != have:
                self._fetch_ref(source, ref, how)
            elif have and not want:
                self._git(["update-ref", "-d", ref])
                self._refs = None

    def _fetch_ref(self, source, ref, how):
        self._refs = None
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
                self._refs = None
                raise
            self._git(["config", "--replace-all", WHOLE, "true"])
            self._whole = True
        return self._git(args, codes=None)

    def _commit_at(self, ref):
        if self._refs is None:
            rows = self._out(["for-each-ref", "--format=%(refname) %(objectname)", FACTS, DEFAULT]).splitlines()
            self._refs = dict(r.split(" ") for r in rows)
        return self._refs.get(ref)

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
        now = self.facts_commit()
        return now == commit or now is not None and \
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

    def _files(self, commit, *paths):
        """{path: blob} of the regular files `git ls-tree` shows for `paths`."""
        return dict((rel, what[2]) for rel, what in self._rows([commit] + [p for p in paths if p]).items())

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
        return self.read_some(commit, [rel]).get(rel)

    def read_some(self, commit, rels):
        """{path: content} of those of the files `rels` that are there, as `read` gets one."""
        for rel in rels:
            _check_rel(rel)
        out = {}
        for rel, blob in self._files(commit, *rels).items():
            if rel in rels:
                args = ["cat-file", "blob", blob]
                p = self._git_or_whole(args)
                if p.returncode:
                    raise _failed(args, p.stderr.decode("utf-8", "replace"))
                out[rel] = p.stdout
        return out

    def record_of(self, key):
        """The record that the facts branch has, or had last, of the line with `key`, or None. Reads what is here: nothing is
        fetched."""
        now = self.facts_commit()
        changed = self._out(["log", "-20", "--format=%H", "-S" + key, now, "--", ".meta.json"]).split() if now else []
        for commit in [now] * bool(now) + [c + "^" for c in changed]:
            try:
                meta = teamfacts.parse_json((self.read(commit, ".meta.json") or b"").decode("utf-8", "replace"))
            except TeamError:  # the first commit has none before it
                continue
            rec = meta["lines"].get(key) if isinstance(meta, dict) and isinstance(meta.get("lines"), dict) else None
            if isinstance(rec, dict):
                return teamfacts.clean_record(rec, "")
        return None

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
        branch has moved on; never forced. The error of a push that failed says in `unsent` whether git had an answer."""
        self._check_commit(commit)
        args = ["push", "--porcelain", "--no-verify", "--no-follow-tags", "--recurse-submodules=no", NAME,
                "%s:refs/heads/%s" % (commit, branch)]
        p = self._git_or_whole(args)
        text = p.stderr.decode("utf-8", "replace")
        if p.returncode == 0:
            return "\n".join(_remote_said(text))
        refused = REFUSED.search(p.stdout.decode("utf-8", "replace"))
        kind, why = (refused.group(1), refused.group(2) or "") if refused else (None, "")
        if not refused or NO_OBJECT.search(text):  # git here could not make what it sends: no refusal
            e = _failed(args, text)
            if refused:
                e.unsent = kind in NO
            raise e
        if kind == "rejected" and why in ("fetch first", "non-fast-forward"):
            raise Rejected("somebody else pushed first (%s)" % why)
        if kind == "remote rejected" and LOST_LOCK.search(why) and not NOT_LOST.search(why + text):
            raise Rejected("somebody else pushes at this moment")
        said = " | ".join(_remote_said(text))[:MAX_SAID]
        e = TeamError("the remote refused the push (%s)%s" % (_clean(why or kind), ": " + said if said else ""))
        e.unsent = kind in NO
        raise e
