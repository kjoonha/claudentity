"""Team identities: an identity several people share through a git repository. The team's facts live on the branch
`claudentity`, which has no history in common with the code; its soul, rules and the pointer file
`.claudentity/team.json` live on the default branch. This module reaches them with git alone, in a bare repository of
claudentity's own: the user's checkout, index, branches and hooks are never touched. `sync` merges the two copies of the
facts, the branch's and the one here (core.team_dir). Only code that works for a linked identity imports it."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import traceback

from collections import Counter
from difflib import SequenceMatcher

import core
import files
import prov
import share
import wiki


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


def _parse(url):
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


def names_team(there, link):
    """Whether the pointer `there` (see pointer) names the team of `link`: its id, in the same repository. A pointer that
    anybody may have written can borrow a team's id (teamcmd.not_borrowed)."""
    import teamcmd
    if not there or there.get("id") != link.get("team"):
        return False
    here = teamcmd.address(there.get("url"))
    return here is not None and here == teamcmd.address(link.get("url"))


def eligible(link, cwd):
    """Whether what a session in the folder `cwd` learned may go to the team of `link` (core.team_link): the pointer of
    its checkout names that team, or it is one of link["roots"], the checkouts where the team was made and whose pointer
    is not merged yet. A root whose checkout shows the pointer is dropped, from `link` and its .team: an old branch there
    then counts as any other folder. For a caller that holds the records lock."""
    def shows(folder):
        return names_team(pointer(folder), link)
    roots = link["roots"] if isinstance(link.get("roots"), list) else []
    left = [r for r in roots if not (isinstance(r, str) and os.path.isdir(r) and shows(r))]
    if left != roots:
        import learn
        for name in core.identities():
            if core.team_link(name) == link:
                learn.aside("dropping a merged checkout of %s" % name, core.write_json_atomic,
                            os.path.join(core.identity_wiki_path(name), core.TEAM_FILE), dict(link, roots=left))
        link["roots"] = left
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        return False
    here = prov.git_info(cwd)
    return bool(here) and (shows(cwd) or core.real_dir(here["root"]) in [core.real_dir(r) for r in left if isinstance(r, str)])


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
            p = _run(self._options[3:] + ["-c", "init.defaultBranch=main"] + args, self._environ, tmp)  # [3:]: not this repository's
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
                meta = _json((self.read(commit, ".meta.json") or b"").decode("utf-8", "replace"))
            except TeamError:  # the first commit has none before it
                continue
            rec = meta["lines"].get(key) if isinstance(meta, dict) and isinstance(meta.get("lines"), dict) else None
            if isinstance(rec, dict):
                return _clean_record(rec, "")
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


# ---------------------------------------------------------------- a team's facts

# facts = {"memory": [entry], "pages": {name: text}, "lines": {line key: record}, "forgotten": [{"tag", "text", "rel",
# "time", "by"}]}: what the facts branch holds, and what is here of it
VERSION = 1  # of the team's format (team.json's `version`) this claudentity reads and writes
MAX_FILE = 1024 * 1024  # bytes of one file of the team that are read
MAX_PAGES = 200
DEVICE = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)\.md")  # Windows opens a device for these names, in any folder
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")  # wiki.stamp's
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
        if re.fullmatch(r"[0-9a-f]{8}", got.get("tag") or "") and STAMP.fullmatch(got.get("time") or ""):
            out[got["tag"]] = {"tag": got["tag"], "text": got.get("text") or None,
                               "rel": rel if rel == "memory.md" or rel.startswith("pages/") and _page_name(rel[6:]) else None,
                               "time": got["time"], "by": got.get("by") or None}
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


# the line that starts a code block, and the one that ends it (of the same kind, as long or longer)
FENCE = re.compile(r"\s*(?:[-*+]\s+)?(`{3,}(?=[^`]*$)|~{3,})")
FENCE_END = re.compile(r"\s*(?:[-*+]\s+)?(`{3,}|~{3,})\s*$")


def _units(rows):
    """[(the blank lines before it, its lines)] of the units of a page's lines `rows`: a line, or a whole code block."""
    out, blank, block, mark = [], [], [], None
    for l in rows:
        if mark:
            block.append(l)
            end = FENCE_END.match(l)
            if end and end.group(1).startswith(mark):
                out.append((blank, tuple(block)))
                blank, mark = [], None
        elif not l.strip():
            blank.append(l)
        else:
            start = FENCE.match(l)
            if start:
                block, mark = [l], start.group(1)
            else:
                out.append((blank, (l,)))
                blank = []
    return out + [(blank, tuple(block))] if mark else out


def _pieces(rel, rows):
    """The lines `rows` of file `rel` as [(line,)], with each code block of a page in one piece, its lines together."""
    if rel == "memory.md":
        return [(l,) for l in rows]
    out, n = [], 0
    for blank, unit in _units(rows):
        out += [(l,) for l in blank] + [unit]
        n += len(blank) + len(unit)
    return out + [(l,) for l in rows[n:]]  # blank lines at its end


def _lines(pieces):
    return [l for piece in pieces for l in piece]


def _content(unit):
    """The lines of a unit that say something: not a code block's blank lines, nor the marks around it."""
    return [l for l in unit[1:] if l.strip() and not FENCE_END.match(l)] if FENCE.match(unit[0]) else list(unit)


class _Side(object):
    """One version of a page: {(unit, number): the blank lines before it}, in order, and the lines of content that
    stand there. The numbers tell copies of a unit apart: a copy that stands in `base` too has the same one there."""

    def __init__(self, rows, base=None):
        units = _units(rows)
        self.lines = set(l for _, unit in units for l in _content(unit))
        self.row = [unit for _, unit in units]
        numbers = _numbers(self.row, base.row if base else [])
        self.units = dict(((unit, n), blank) for (blank, unit), n in zip(units, numbers))


def _numbers(row, base):
    """The number of each unit of `row` among its copies: that of its copy in `base`, or one no unit there has. With as
    many copies on both sides they go by their order, else by what stands before and after them."""
    def numbered(units):
        seen, out = {}, []
        for u in units:
            out.append(seen.get(u, 0))
            seen[u] = out[-1] + 1
        return out, seen
    (out, here), (theirs, there) = numbered(row), numbered(base)
    open_here = [i for i, u in enumerate(row) if u in there and here[u] != there[u]]
    open_there = [i for i, u in enumerate(base) if u in here and here[u] != there[u]]
    for i in open_here:
        out[i] = None

    def around(units, i, before, after):
        return (units[i], units[i - 1] if before and i else None, units[i + 1] if after and i + 1 < len(units) else None)
    for how in ((True, True), (True, False), (False, True), (False, False)):
        places = {}
        for i in reversed(open_there):
            places.setdefault(around(base, i, *how), []).append(i)
        taken = set()
        for i in open_here:
            same = places.get(around(row, i, *how))
            if same:
                taken.add(same[-1])
                out[i] = theirs[same.pop()]
        open_here = [i for i in open_here if out[i] is None]
        open_there = [i for i in open_there if i not in taken]
    for i in open_here:  # more copies than the base has
        out[i] = there[row[i]]
        there[row[i]] += 1
    return out


def _merge_rows(base, mine, theirs):
    """(the merged lines of three versions of a page, the lines of mine it leaves out). Theirs without what I took out, and
    each thing I added after what it follows in mine; what both added at one place: theirs, then mine. Not by `git
    merge-file`: that takes a line I moved for a new one, and so brings back what they took out. Here a line counts as
    the same wherever it stands, and a code block is one thing: it stays, goes or is left out whole. A line of the base
    that one side took out does not come back with the other's changes, except in a block that is new in theirs: that one
    is on the branch already. Left out is what I put in place of a line that they changed or took out too, and a block of
    mine with a line they took out. The time it takes grows with the lines only: others choose how many they are."""
    if base == theirs or mine == theirs:
        return mine, []
    if base == mine:
        return theirs, []
    old = _Side(base)
    my, their = _Side(mine, old), _Side(theirs, old)
    order = list(old.units)
    place = dict((key, i) for i, key in enumerate(order))
    # theirs, without what I took out
    gone = old.lines - my.lines
    rows, kept = [], []  # kept: the units of theirs that stay
    for (unit, n), blank in their.units.items():
        key = unit, n
        if key in place:
            if key not in my.units:
                unit = None
            elif old.units[key] == blank:
                blank = my.units[key]
        elif len(unit) == 1 and unit[0] in gone:
            unit = None
        rows.append(blank + list(unit) if unit else [])
        kept.append(key)
    # where in theirs a thing goes that follows the base's line `i` in mine
    at = dict((key, j) for j, key in enumerate(kept))
    last, after = [0] * (len(kept) + 1), {}  # last[j]: the end of what they added from j on
    for j in range(len(kept), -1, -1):
        last[j] = last[j + 1] if j < len(kept) and kept[j] not in place else j

    def spot(i, near):  # near: the nearest line of the base up to there in mine that they still have
        j = at[order[near]] + 1 if near >= 0 else 0
        if near == i and i + 1 < len(order) and order[i + 1] not in at:
            return j  # what they have there stands for the base's next line, which comes after this
        return last[j]
    both, i = set(), -1  # the base's lines that I kept and after which both sides took one out
    for j, key in enumerate(order):
        if key in my.units:
            i = j
        elif key not in at:
            both.add(i)
    gone = old.lines - their.lines
    have, had, lost, i = set(u for u, _ in kept), set(u for u, _ in order), [], -1
    near = -1
    for (unit, n), blank in my.units.items():
        if (unit, n) in place:
            i = place[unit, n]
            near = i if (unit, n) in at else near
        elif unit in have:
            continue  # it says nothing new
        elif i in both or unit in had or any(l in gone for l in _content(unit)):
            lost += [l for l in unit if l.strip()]
        else:
            have.add(unit)
            after.setdefault(spot(i, near), []).extend(blank + list(unit))
    out = []
    for j in range(len(rows) + 1):
        out += after.get(j, []) + (rows[j] if j < len(rows) else [])
    return out, lost


def _merge_page(base, mine, theirs):
    """(the page's text or None, the lines of mine it leaves out)."""
    if mine == theirs or mine == base:
        return theirs, []
    if theirs == base:
        return mine, []
    (was, old), (head, rows), (their, there) = (_head(t) for t in (base, mine, theirs))
    if not theirs:  # they took the page out: what I changed in it is left out
        known = set(unit for _, unit in _units(old))
        new = [l for _, unit in _units(rows) if unit not in known for l in unit if l.strip()]
        return None, ([head] if head and head != was else []) + new
    head = head if mine else was  # a page I took out: what they added since stays
    lost = [head] if head and head not in (was, their) and their != was else []
    rows, left_out = _merge_rows(old, rows, there)
    head = [h for h in [_three(was, head, their) if not lost else their] if h]
    return "\n".join(head + rows) + "\n" if any(l.strip() for l in rows) else None, lost + left_out


def _head(text):
    """(the `when:` line of a page, its other lines)."""
    rows = text.rstrip("\n").split("\n") if text else []
    return (rows[0], rows[1:]) if rows and wiki.WHEN.match(rows[0].strip()) else (None, rows)


def _loose(facts):
    """_keys of the lines that stand outside code blocks."""
    return dict((prov.key(rel, p[0]), p[0]) for rel, rows in _rows(facts).items() for p in _pieces(rel, rows)
                if len(p) == 1 and prov.eligible(rel, p[0]))


def _without(facts, rel, drop):
    """Take the lines of file `rel` whose key is in `drop` out of facts, none out of a code block; a page left without
    content goes."""
    if rel == "memory.md":
        facts["memory"] = [e for e in facts["memory"] if prov.key(rel, _bullet(e)) not in drop]
    elif rel[6:] in facts["pages"]:
        pieces = _pieces(rel, _rows(facts)[rel])
        _set_page(facts, rel[6:], _lines(p for p in pieces if len(p) > 1 or prov.key(rel, p[0]) not in drop))


def _set_page(facts, name, rows):
    if [l for l in rows if l.strip() and not wiki.WHEN.match(l.strip())]:
        facts["pages"][name] = "\n".join(rows) + "\n"
    else:
        facts["pages"].pop(name, None)


def _whose(facts, k):
    """What tells one person's learning of the line with key `k` from another's."""
    rec = facts["lines"].get(k) or {}
    return rec.get("by"), rec.get("said"), rec.get("learned")


def _learned_there(base, mine, theirs):
    """`mine` with the lines taken out here (by an undo, say) that somebody else has learned too since `base`: their
    record took the place of the one that was there. Not one that a line here replaced; a forgotten one goes again in
    merge, unless it was said after that."""
    old, now, replaced = _keys(base), _keys(mine), set(rec.get("was") for rec in mine["lines"].values())
    back = set(k for k in _keys(theirs) if k in old and k not in now and k not in replaced
               and theirs["lines"].get(k) and _whose(theirs, k) != _whose(base, k))
    if not back:
        return mine
    out, have = dict(mine, pages=dict(mine["pages"])), _rows(mine)
    for rel, rows in _rows(theirs).items():
        there, here = _pieces(rel, rows), _pieces(rel, have.get(rel, []))
        inside = set(l for p in here if len(p) > 1 for l in _content(p))
        numbers = set(i for i, p in enumerate(there) if _key_set(rel, p) & back
                      and not (len(p) > 1 and inside & set(_content(p))))  # a block that was changed here is not gone
        if not numbers:
            continue
        if not here and wiki.WHEN.match(there[0][0].strip()):
            numbers.add(0)
        rows = _lines(_put_back(here, there, numbers))
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in rows]
        else:
            _set_page(out, rel[6:], rows)
    return out


def merge(base, mine, theirs):
    """(the facts both sides' changes since `base` make, [(page, [my changes of lines that they changed too])]). Pure: it
    reads and changes nothing but its arguments' copies."""
    out, lost = _empty(), []
    mine = _learned_there(base, mine, theirs)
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
    drop = set()
    for both in new.values():
        if len(both) == 2:
            when = dict((k, max(_said(record(x)) for x in both[k])) for k in both)
            drop.update(both[when[True] <= when[False]])
    _without(out, "memory.md", drop)

    tags = [dict((e["tag"], e) for e in side["forgotten"]) for side in (base, mine, theirs)]
    for tag in _merge_list(*(list(t) for t in tags)):
        old, my, their = (t.get(tag) for t in tags)
        both = my and their and my != old and their != old
        out["forgotten"].append(max((their, my), key=lambda e: e["time"]) if both else _three(old, my, their) if my and their
                                else my or their)
    # a forgotten line that is there again: the later of the two, what was said or the forgetting
    if out["forgotten"]:
        when, again, drop = dict((e["tag"], e["time"]) for e in out["forgotten"]), set(), {}
        for k in _loose(out):  # a code block stays whole, whatever was forgotten of it
            tag = k.split("#")[1][:8]
            if tag in when and _said(record(k)) > when[tag]:
                again.add(tag)
            elif tag in when:
                drop.setdefault(_rel(k), set()).add(k)
        for rel, keys in drop.items():
            _without(out, rel, keys)
        out["forgotten"] = [e for e in out["forgotten"] if e["tag"] not in again]
        newest = sorted((e["time"] for e in out["forgotten"]), reverse=True)[:KEEP_FORGOTTEN]
        out["forgotten"] = [e for e in out["forgotten"] if e["time"] >= newest[-1]] if newest else []
    out["lines"] = dict((k, record(k)) for k in _keys(out) if record(k))
    return out, lost


def _level(base, here, came):
    """The facts the wiki `here` is level with when nobody knows how far `came` got: the team's facts that a sync was
    writing here when it stopped, or those of a push without an answer. `base`: what it was level with before. What two of
    the three hold: so nothing that came counts as added here, and nothing that was not written yet as taken out here."""
    out, old, now, new = _empty(), _rows(base), _rows(here), _rows(came)
    for rel in sorted(set(old) | set(new)):
        was, have, there = (side.get(rel, []) for side in (old, now, new))
        in_was, in_have, in_there = set(was), set(have), set(there)
        news = in_there - in_was
        if news and not news & in_have:  # a file is written whole: this one was not yet
            rows = was
        else:
            rows = _put_back([l for l in there if l in in_was or l in in_have], was,
                             set(i for i, l in enumerate(was) if l in in_have and l not in in_there))
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in rows]
        else:
            _set_page(out, rel[6:], rows)

    def pick(was, have, there):  # a record or an entry that all may have: came's once it is written
        return there if there and (not was or have == there) else was or there
    for k, line in _keys(out).items():
        rec = here["lines"].get(k)
        rec = pick(base["lines"].get(k), rec and _clean_record(rec, prov.norm(line)), came["lines"].get(k))
        if rec:
            out["lines"][k] = rec
    tags = [dict((e["tag"], e) for e in side["forgotten"]) for side in (base, here, came)]
    out["forgotten"] = [pick(*(t.get(tag) for t in tags)) for tag in dict.fromkeys(list(tags[0]) + list(tags[2]))
                        if sum(tag in t for t in tags) > 1]
    return out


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
    """(`facts` as they may be shown here, {file: the numbers of its hidden _pieces}). What wiki.scan refuses is hidden, a
    code block with such a line whole: it is not written here, and a push leaves it there (_with_hidden)."""
    out, hidden = _empty(), {}
    for rel, rows in _rows(facts).items():
        pieces = _pieces(rel, rows)
        bad = set(i for i, p in enumerate(pieces) if not all(_readable(l) for l in p))
        left = _lines(p for i, p in enumerate(pieces) if i not in bad)
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in left]
        elif _readable("\n".join(left)):
            _set_page(out, rel[6:], left)
        if rel != "memory.md" and rel[6:] not in out["pages"]:  # refused as a whole, or nothing else in it
            bad = set(range(len(pieces)))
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


def _put_back(rows, theirs, numbers):
    """`rows` (lines, or _pieces) with those of `theirs` numbered `numbers`, each after the one it follows there. In one
    pass: others choose how long these are."""
    places, at, after = {}, 0, {}
    for i in range(len(rows) - 1, -1, -1):
        places.setdefault(rows[i], []).append(i)  # the next place is the last of its list
    have = set(rows)
    for i, l in enumerate(theirs):
        if i in numbers:
            if l not in have:
                after.setdefault(at, []).append(l)
            continue
        left = places.get(l, [])
        while left and left[-1] < at:
            left.pop()
        if left:
            at = left.pop() + 1
    out = []
    for i in range(len(rows) + 1):
        out += after.get(i, []) + rows[i:i + 1]
    return out


def _with_hidden(facts, theirs, hidden):
    """What to push for `facts`: with what _visible hid of `theirs`."""
    out, rows, there = dict(facts, pages=dict(facts["pages"])), _rows(facts), _rows(theirs)
    for rel, bad in hidden.items():
        if not bad:
            continue
        full = _lines(_put_back(_pieces(rel, rows.get(rel, [])), _pieces(rel, there[rel]), bad))
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in full]
        else:
            out["pages"][rel[6:]] = "\n".join(full) + "\n"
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
    now = wiki.stamp()  # nobody said, learned or forgot anything later: such a time would win for ever
    facts["lines"] = dict((k, dict((f, v) for f, v in r.items() if f not in ("said", "learned") or v <= now))
                          for k, r in records.items() if r is not None)
    unread = set(p[6:] for p in listed) - set(names)
    facts["pages"].update((n, base["pages"][n]) for n in unread if n in base["pages"])
    facts["lines"].update((k, r) for k, r in base["lines"].items() if _rel(k)[6:] in unread)
    if facts["forgotten"] is None:
        facts["forgotten"] = base["forgotten"]
    first = dict((e["tag"], e["time"]) for e in base["forgotten"])  # the time it came: the same at every later sync
    facts["forgotten"] = [e if e["time"] <= now else dict(e, time=first.get(e["tag"], now)) for e in facts["forgotten"]]
    return facts, unread


def _fetch_default(remote, link, cache):
    """{"soul": the description, "rules": [entry]} of the default branch's .claudentity/, only what is there: no soul or
    rules come from anywhere else. TeamError when its team.json says this claudentity must leave the team's data alone.
    `cache`: the file that keeps the texts of the commit read last, as each takes a git or two to read."""
    commit, folder = remote.default_commit(), POINTER.split("/")[0]
    texts = core.user_json(cache)
    if commit is None:
        texts = {}
    elif texts.get("commit") != commit:
        got = remote.read_some(commit, ["%s/%s" % (folder, n) for n in ("team.json", "soul.md", "rules.md")])
        texts = dict((rel.split("/")[1], wiki.CONTROL.sub("", data.decode("utf-8-sig", "replace")))
                     for rel, data in got.items() if len(data) <= MAX_FILE)
        core.write_json_atomic(cache, dict(texts, commit=commit))
    data, out = _json(texts.get("team.json")), {}
    ours = isinstance(data, dict) and data.get("format") == FORMAT and type(data.get("version")) is int
    if ours and data["version"] > VERSION:
        raise TeamError("the team's data has a newer format (%d) than this claudentity knows: update claudentity. "
                        "Until then nothing is received or sent" % data["version"])
    if ours and data.get("id") != link["team"]:
        raise TeamError("the repository belongs to another team now: nothing was received or sent")
    if ours and "public" in data:
        out["public"] = data["public"]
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
    """(`facts` without what may not leave this machine, [(file, line, why)] of the lines taken out, [(file, why)] of the
    pages whose name may not go: all their lines stay). Checked is all that `theirs` (the remote's facts; `shown`: those
    visible here) does not hold, and each line and name passes or is `approved` by itself; a code block with a line that
    does not is taken out whole. What had replaced something of the team's leaves that in its place (_Replaced)."""
    out, held, names = dict(facts, pages=dict(facts["pages"])), [], []
    there, seen = _rows(theirs), _rows(shown)

    def refused(rel, line, text=None):
        """Why `line` (a page's name: `text` is what it says) may not go, or None."""
        got = share.check(line, env) if text is None else share.check_name(text, env)
        return got[0] if got and (got[0] == "secret" or prov.key(rel, line).split("#")[1][:8] not in approved) else None

    for rel, rows in _rows(facts).items():
        old = there.get(rel, [])
        known = set(prov.norm(l) for l in old)
        added = [i for i, l in enumerate(rows) if l.strip() and prov.norm(l) not in known]
        why = dict((i, refused(rel, rows[i])) for i in added)
        if rel != "memory.md" and added:
            why = _screen_page(rows, added, why)
            for first, last in share.logins("\n".join(rows)):  # a command over lines, of which none tells it alone
                why.update((i, "word") for i in range(first, last + 1) if i in why and not why[i] and first < last
                           and prov.key(rel, rows[i]).split("#")[1][:8] not in approved)
            name = None if rel in there else refused(rel, rel[6:], rel[6:-3])
            if name:
                names.append((rel, name))
                why = dict((i, why[i] or name) for i in added)
        if not any(why.values()):
            continue
        why = _whole(rel, rows, why)
        left, i, replaced = [], 0, _Replaced(rel, seen.get(rel, []), rows)
        for piece in _pieces(rel, rows):
            l, at, i = piece[0], i, i + len(piece)
            if not why.get(at):
                left += piece
                continue
            held += [(rel, x, why[at + n]) for n, x in enumerate(piece) if x.strip()]
            if at == 0 and rel != "memory.md" and wiki.WHEN.match(l.strip()):
                # the team's as it is shown here, never one that is hidden
                left += [o for o in seen.get(rel, [])[:1] if wiki.WHEN.match(o.strip())] or [_when(rel[6:])]
                continue
            left += replaced.by(piece, [(facts["lines"].get(prov.key(rel, x)) or {}).get("was") for x in piece])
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
            rel = e["rel"] or ""
            if rel.startswith("pages/") and rel not in there and refused(rel, rel[6:], rel[6:-3]):
                e = dict(e, text=None, rel=None)
            got = share.check(e["text"], env)
            if got and (got[0] == "secret" or e["tag"] not in approved):
                e = dict(e, text=None)
        out["forgotten"].append(e)
    return out, held, names


def _whole(rel, rows, why):
    """`why` ({number of a line of `rows`: why it stays, or None}) with all lines of a code block that holds a refused one:
    "secret" when one is, as the block is not kept without it."""
    out, at = dict(why), 0
    for piece in _pieces(rel, rows):
        there = range(at, at + len(piece))
        at += len(piece)
        got = [why[i] for i in there if why.get(i)]
        if got and len(piece) > 1:
            out.update((i, "secret" if "secret" in got else why.get(i) or got[0]) for i in there)
    return out


class _Replaced(object):
    """What of the team's lines `seen` of file `rel` is not in mine, `rows`, as something of mine took its place."""

    def __init__(self, rel, seen, rows):
        self.pieces, self.have = _pieces(rel, seen), set(_pieces(rel, rows))
        self.of_key, self.of_line = {}, {}  # {a line's key: its piece's number}, {a line of code blocks: their numbers}
        for i, piece in enumerate(self.pieces):
            self.of_key.update((prov.key(rel, l), i) for l in piece if prov.eligible(rel, l))
            for l in set(_content(piece)) if len(piece) > 1 else ():
                self.of_line.setdefault(l, []).append(i)

    def by(self, piece, was):
        """The lines that `piece` replaced, each piece given once: those with the keys `was`; else, for a code block, the
        block that shares the most lines with it."""
        hits = list(dict.fromkeys(self.of_key[k] for k in was if k in self.of_key))
        if not hits and len(piece) > 1:
            shared = {}
            for l in set(_content(piece)):
                for i in self.of_line.get(l, ()):
                    if self.pieces[i] not in self.have:
                        shared[i] = shared.get(i, 0) + 1
            hits = [max(sorted(shared), key=shared.get)] if shared else []
        hits = [self.pieces[i] for i in hits if self.pieces[i] not in self.have]
        self.have.update(hits)
        return _lines(hits)


def _when(page):
    """The `when:` line of a page whose own one is not known or may not go."""
    return "when: notes on %s" % page[:-3].replace("-", " ")


def _screen_page(rows, added, why):
    """`why` ({number of an added line: why it stays, or None}) with the secrets only a page's lines together show."""
    import learn
    starts, text = [], ""
    for i in added:
        starts.append((len(text), i))
        text += rows[i] + "\n"
    for block in learn.PEM_KEY.finditer(text):  # a key's inner lines have no form of their own
        why.update((i, "secret") for at, i in starts if at + len(rows[i]) > block.start() and at < block.end())
    rest = [i for i in added if not why[i]]
    old = set(range(len(rows))) - set(added)  # a command may have begun on a line the team has already
    if wiki.secret_problem("\n".join(rows[i] for i in rest)) or rest and old and wiki.secret_problem(
            "\n".join(rows[i] for i in sorted(old | set(rest)))) and not wiki.secret_problem("\n".join(rows[i] for i in sorted(old))):
        why.update((i, "secret") for i in rest)  # split over lines: which of them it is cannot be told
    return why


_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_HASH = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # of a commit or a file, whole: a shorter one may be a key
_SHAPES = {"source": re.compile("|".join(prov.SOURCES)), "evidence": re.compile("|".join(prov.EVIDENCE)),
           "learned": _TIME, "said": _TIME, "was": LINE_KEY}  # what these fields of a record may say


def _slug_passes(slug):
    """Whether a repository's slug may stand in a record: one may be called `acme/token-service`, so words are no reason."""
    return len(slug) <= prov.TEAM_REPO["slug"] and not wiki.secret_problem(slug) and not share.KEY_NAME.search(slug)


def _screen_record(record, env):
    """`record` without the paths, symbols and names in it that fail the check, and without the fields that are not what
    claudentity writes there (`by` is who shares it: not checked)."""
    def ok(text):
        return not share.check_name(text, env)
    out = dict((k, v) for k, v in record.items() if k not in _SHAPES or _SHAPES[k].fullmatch(v))
    if "repo" in out:
        out["repo"] = dict((k, v) for k, v in out["repo"].items() if (
            _HASH.fullmatch(v) if k == "commit" else
            k == "slug" and _slug_passes(v) or ok(v)))
    if "files" in out:
        out["files"] = [dict(((k, v) for k, v in x.items() if k != "sha1" or _HASH.fullmatch(v)),
                             symbols=[s for s in x.get("symbols") or [] if ok(s)]) for x in out["files"]
                        if ok(x["path"]) and not prov.OUTSIDE.search(x["path"])]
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
    """Note in held.json that the line `text` of file `rel` (with its bullet or without; or a page's name) stays on this
    machine, and why:
    "secret" (its text is not kept), "word", "env", "me", "folder", "review" or "conflict". For a caller that holds the
    records lock."""
    import learn
    entry = {"tag": learn.key_tag(prov.key(rel, text)), "rel": rel, "text": None if why == "secret" else prov.norm(text),
             "why": why, "time": wiki.stamp()}
    rows = core.read_json(_state(ident, "held.json"), [])
    rows = [r for r in rows if isinstance(r, dict) and r.get("tag") != entry["tag"]] if isinstance(rows, list) else []
    core.write_json_atomic(_state(ident, "held.json"), rows + [entry])


def held_gone(ident, before, after):
    """The entries of held.json whose lines are gone from the own notes (`before`, `after`: their prov.texts)."""
    was, now = (set(prov.norm(l) for text in side.values() for l in text.splitlines()) for side in (before, after))
    rows = core.read_json(_state(ident, "held.json"), [])
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get("text"), str) and r["text"] in was - now] \
        if isinstance(rows, list) else []


def change_held(ident, gone, back=()):
    """Take the entries `gone` out of held.json, as their lines do not wait to be shared any more, and put `back` those
    whose lines are in the own notes again. For a caller that holds the records lock."""
    path = _state(ident, "held.json")
    rows = core.read_json(path, [])
    rows = rows if isinstance(rows, list) else []
    left = [r for r in rows if r not in gone]
    tags = set(r.get("tag") for r in left if isinstance(r, dict))
    left += [r for r in back if isinstance(r, dict) and r.get("tag") not in tags]
    if left != rows:
        core.write_json_atomic(path, left)


def _approved(ident):
    """The tags of what the user let pass the check."""
    tags = core.read_json(_state(ident, "approved.json"), [])
    return set(t for t in tags if isinstance(t, str)) if isinstance(tags, list) else set()


def both(ident):
    """The keys of the lines here that a teammate learned too, as far as the syncs saw: one record of the two is left in
    the end, which does not tell."""
    keys = core.read_json(_state(ident, "both.json"), [])
    return set(k for k in keys if isinstance(k, str)) if isinstance(keys, list) else set()


def _note_both(ident, base, mine, shown, kept):
    """Add to both.json what came in with somebody else's record for a line that is here too (see `both`); lines that are
    gone leave it."""
    old, there, now = _keys(base), _keys(shown), _keys(kept)
    came = set(k for k in _keys(mine) if k in there and _whose(shown, k) != _whose(mine, k)
               and not (k in old and _whose(shown, k) == _whose(base, k)))
    known = both(ident)
    if (known | came) & set(now) != known:
        core.write_json_atomic(_state(ident, "both.json"), sorted((known | came) & set(now)))


def _to_own(own, rel, rows, when, records):
    """Write the lines `rows` of the team's file `rel` to the user's own notes: to memory.md, or to the own page of that
    name (`when`: the first line of a new one, unless `rows` has one), with their `records`. A line that is there is left
    as it is; a code block is written whole, unless it is there whole."""
    placed = []  # (file, line, the line's key in the team's wiki)

    def to_page(name, pieces, when):
        cur = wiki.read(own, name)
        if cur["text"] is None and wiki.WHEN.match(pieces[0][0].strip()):
            when = pieces[0][0]
        head = (cur["text"] or when or _when(name)).rstrip("\n")
        have = set(prov.norm(l) for l in head.split("\n"))
        blocks, add = set(_pieces(rel, head.split("\n"))), []
        for p in pieces:
            if p in blocks if len(p) > 1 else prov.norm(p[0]) in have:
                continue
            # a page has one `when:` line, the first: another one stands there as a note
            add += ["- " + p[0].strip()] if wiki.WHEN.match(p[0].strip()) else p
        try:
            if add or cur["text"] is None:
                wiki.write(own, name, "\n".join([head] + add) + "\n", cur["base"], "team", "lines that are not shared",
                           dup_ok=True)
        except wiki.WikiError:  # the page is full
            return False
        placed.extend(("pages/" + name, l, prov.key(rel, l)) for p in pieces for l in p)
        return True

    pieces = _pieces(rel, rows)
    if rel != "memory.md" and to_page(rel[6:], pieces, when):
        pieces = []
    for p in [p for p in pieces if len(p) > 1]:  # memory.md, which has no cap, holds single lines: another page
        names = ("%s-%d.md" % (rel[6:-3][:36], n) for n in range(2, 10))
        if any(to_page(n, [p], when) for n in names):
            pieces.remove(p)
    for l in _lines(pieces):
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


def _with_blanks(rows, text):
    """The lines `rows`, which were held of the page `text`, with the blank lines of its code blocks."""
    full = dict((tuple(l for l in unit if l.strip()), unit) for _, unit in _units(text.split("\n")) if len(unit) > 1)
    return _lines(full.get(p, p) for p in _pieces("", rows))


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
    """base.json: {"commit", "facts"} what the team's wiki was last level with, "log" learned.log's size then, and what an
    unfinished sync left open (see _settled): "incoming" {"commit", "facts"}, the team's facts it was writing here, or
    "pending", those of a push whose outcome is not known. None before the first sync."""
    path = _state(ident, "base.json")
    if not os.path.exists(path):
        return None
    base = core.user_json(path)
    ok = all(isinstance(x, dict) and isinstance(x.get("facts"), dict) and
             all(type(x["facts"].get(k)) is type(v) for k, v in _empty().items())
             for x in (base, base.get("pending") or base, base.get("incoming") or base))
    if not ok:  # without it, what others removed cannot be told from what was added here, and would go back to them
        raise TeamError("%s is damaged: nothing was received or sent. Leave the team (`claudentity team leave`) and "
                        "join it again" % prov.fwd(path))
    return base


def _write_base(ident, commit, facts, **more):
    import learn
    base = {"commit": commit, "facts": facts, "log": learn.learned_size()}
    core.write_json_atomic(_state(ident, "base.json"), dict(base, **more))


def _settled(ident, remote, base):
    """(`base`, what base.json says, with what an unfinished sync left open decided, the keys of lines only that push may
    have sent). A push that arrived: what it held is no change of this machine any more. One that did not: nothing was sent.
    When nobody can tell, as the branch was made anew since: its lines may have been there and been taken out, so they do
    not go again by themselves."""
    came, pending = base.get("incoming"), base.get("pending")
    if pending and remote.facts_commit():
        if remote.holds(pending["commit"]):
            return dict(base, **pending), set()
        if not (base.get("commit") and remote.holds(base["commit"])):
            came = pending
    if not came:
        return base, set()
    with core.locked(timeout=RECORDS_WAIT):
        facts = _level(base["facts"], load(_state(ident, "wiki"), base["facts"]), came["facts"])
    return dict(base, facts=facts), set(_keys(came["facts"])) - set(_keys(base["facts"])) if came is pending else set()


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
    if not names_team(there, link):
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
    new, gone, replaced = [k for k in now if k not in old], dict.fromkeys(k for k in old if k not in now), {}
    for k in new:
        was = (after["lines"].get(k) or {}).get("was")
        if was in gone:
            del gone[was]
            replaced[k] = [was]
    return new, list(gone), replaced


def _log_received(ident, mine, merged, changes, since):
    """Lines others learned or removed, into learned.log: what sessions are shown as learned elsewhere. A page's are one
    row. `since`: the log's size at the last finished sync; a row written after it is an interrupted one's, and what it
    says came may be gone again without having been here."""
    import learn
    new, gone, replaced = changes
    now = _keys(merged)
    lines = dict(_keys(mine), **now)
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
        return r.get("action"), r.get("key"), tuple(r.get("replaces") or ())
    if since > learn.learned_size():
        since = 0
    before = [r for r in learn.read_learned(since)[0] if r.get("identity") == ident and learn.received(r)]
    done = set(same(r) for r in before)
    rows = [r for r in rows if same(r) not in done]
    took = set(k for r in before + rows for k in r.get("replaces") or ())
    rows += [{"time": wiki.stamp(), "identity": ident, "wiki": learn.TEAM, "session": None, "target": r.get("target"),
              "action": "remove", "by": None, "text": "removed: %s" % r.get("text"), "replaces": [r["key"]]}
             for r in before if r.get("key") and r["key"] not in now and r["key"] not in took]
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
    if "rules" in default or "soul" in default:
        import teamcmd
        teamcmd.rules_came(name, default)


def _receive(name, ident, link, base, unsure, author, roots, came, default, done):
    """The part of a sync under the records lock: merge what came into the team's wiki, and move what may not leave this
    machine to the own notes (`unsure`: see _settled). Returns (what the facts branch should show, the _print of what is
    here, None when some of it is not sent). In an order in which a stop anywhere loses nothing and takes nothing for this
    machine's that is not: what is taken out of the team's wiki is first written where it goes, base.json says what comes
    before the first of it is written, and that the wiki is level with it after the last."""
    import learn
    now = core.team_link(name) or {}
    if core.identities().get(name) != ident or (now.get("team"), now.get("url")) != (link["team"], link["url"]):
        raise TeamError("identity %s was renamed, removed or unlinked during the sync" % name)
    own, folder = core.identity_wiki_path(name), _state(ident, "wiki")
    commit, theirs, shown, unread = came
    facts = base["facts"]
    raw = load(folder, facts) if os.path.isdir(folder) else facts
    mine = _outgoing(raw, facts, author, roots)
    merged, lost = merge(facts, mine, shown)
    now, overlap = _keys(merged), []
    forgot = set(e["tag"] for e in merged["forgotten"])

    def keep(rel, rows, default):
        why = dict((i, "secret" if wiki.secret_problem(l) else None) for i, l in enumerate(rows))
        if rel != "memory.md":  # together: a key block's inner lines have no form of their own
            why = _screen_page(rows, sorted(why), why)
        why = _whole(rel, rows, dict((i, why[i] or default) for i in why))
        overlap.extend((rel, l, why[i]) for i, l in enumerate(rows))
    for page, rows in lost:
        keep("pages/" + page, rows, "conflict")
    for rel, rows in _rows(mine).items() if unsure else ():
        left_out = set(_pieces(rel, [l for r, l, _ in overlap if r == rel]))
        open_lines = []
        for piece in dict.fromkeys(_pieces(rel, rows)):
            keys = [prov.key(rel, l) for l in piece if prov.eligible(rel, l)]
            some = tuple(l for l in piece if l.strip())
            if some not in left_out and any(k in unsure and k not in now and (len(piece) > 1 or k.split("#")[1][:8] not in
                                                                              forgot) for k in keys):
                open_lines += some
        keep(rel, open_lines, "review")

    gone_home = set(prov.key(rel, l) for rel, l, _ in overlap)
    new, gone, replaced = _changes(mine, merged)
    gone = [k for k in gone if k not in gone_home]
    done["pulled"] += len(new) + len(gone)
    _log_received(ident, mine, merged, (new, gone, replaced), base.get("log") or 0)
    known = set(e["tag"] for e in mine["forgotten"])
    tags = [e["tag"] for e in merged["forgotten"] if e["tag"] not in known]
    if tags:
        learn.forget_links(ident, learn.team_owner(ident), None, None, tags=tags)

    kept, held, names = _screen(merged, theirs, shown, _approved(ident), share.machine())
    # before base.json says that it came; not written, the sync stops here and the next one looks again: without the note
    # an undo would take the teammate's fact out for everybody
    _note_both(ident, facts, mine, shown, kept)
    held = overlap + held
    done["held"] += len(held) + len(names)
    for rel in sorted(set(rel for rel, _, why in held if why != "secret")):
        text = mine["pages"].get(rel[6:], "")
        page = text.split("\n")[0]
        rows = [l for r, l, why in held if r == rel and why != "secret"]
        _to_own(own, rel, rows if rel == "memory.md" else _with_blanks(rows, text),
                page if wiki.WHEN.match(page) and len(page) <= wiki.WHEN_CHARS and _readable(page) else None, raw["lines"])
    for rel, l, why in held + [(rel, rel[6:], why) for rel, why in names]:
        hold(ident, rel, l, why)
    path = os.path.join(folder, prov.ROOTS_FILE)
    roots = dict((s, root) for s, root in roots.items() if _slug_passes(s))  # no record names another one
    if roots and dict(core.user_json(path), **roots) != core.user_json(path):  # before the records that said so go
        os.makedirs(folder, exist_ok=True)
        core.write_json_atomic(path, dict(core.user_json(path), **roots))
    if shown != facts or base.get("incoming") or base.get("pending"):
        _write_base(ident, base.get("commit"), facts, log=base.get("log") or 0,
                    incoming={"commit": commit, "facts": shown})
    _write_wiki(folder, kept)
    _write_base(ident, commit, shown)
    _apply_default(name, own, folder, default)
    here = None if any(kept["pages"].get(n) != shown["pages"].get(n) for n in unread) else _print(own, folder)
    for n in unread:  # what is there of it is not known here: it stays as it is
        kept["pages"].pop(n, None)
        if n in shown["pages"]:
            kept["pages"][n] = shown["pages"][n]
    kept["lines"] = dict((k, kept["lines"].get(k) or shown["lines"][k]) for k in _keys(kept)
                         if k in kept["lines"] or k in shown["lines"])
    return kept, here


def _print(own, folder):
    """A hash of what a sync writes here, or sends: the team's wiki `folder` and the soul among the `own` notes. Not of
    what a wiki notes of itself (the usage of its pages)."""
    h = hashlib.sha256(json.dumps(wiki.load_meta(folder)["lines"], sort_keys=True).encode("utf-8"))
    there = os.path.join(folder, "pages")
    paths = [os.path.join(folder, n) for n in ("memory.md", "rules.md", "forgotten.json")] + [os.path.join(own, "soul.md")]
    for path in paths + [os.path.join(there, n) for n in (sorted(os.listdir(there)) if os.path.isdir(there) else ())]:
        data = None
        if os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
        h.update(("%s %s\0" % (os.path.basename(path), None if data is None else len(data))).encode("utf-8"))
        h.update(data or b"")
    return h.hexdigest()


def _where_from(cwd, link):
    """`cwd` when it is in a checkout whose pointer names the team (_checkout has something to find), else None."""
    there = pointer(cwd) if cwd else None
    return prov.fwd(str(cwd)) if names_team(there, link) else None


def _write_level(ident, link, remote, facts_commit, here, cwd):
    """level.json, what _idle compares: the remote's two commits and the hash of what is here after a sync that left
    nothing open."""
    old = core.user_json(_state(ident, "level.json")).get("seen")
    seen = [c for c in old if c != cwd] if isinstance(old, list) else []
    core.write_json_atomic(_state(ident, "level.json"), {
        "version": VERSION, "team": link["team"], "url": link["url"], "facts": facts_commit,
        "default": remote.default_commit(), "here": here, "seen": (seen + [cwd] if cwd else seen)[-50:]})


def _idle(name, ident, link, cwd, remote):
    """Whether there is nothing to do: the last sync ended well and left nothing open, and neither what is here nor the
    remote has changed since. Asks the remote only when the rest says so."""
    level, base, status = (core.user_json(_state(ident, n + ".json")) for n in ("level", "base", "status"))
    if not status.get("synced") or status.get("error") or base.get("pending") or base.get("incoming"):
        return False
    now = [VERSION, link["team"], link["url"], base.get("commit")]
    if [level.get(k) for k in ("version", "team", "url", "facts")] != now:
        return False
    if cwd and cwd not in (level.get("seen") or []):
        return False
    if level.get("here") != _print(core.identity_wiki_path(name), _state(ident, "wiki")):
        return False
    return remote.heads() == (level["facts"], level.get("default"))


def _sync(name, ident, link, cwd, done):
    """sync's work, under the team's lock; `done` gets the counts."""
    remote, checkout = Remote(_state(ident, "repo"), link["url"], None), _where_from(cwd, link)
    if _idle(name, ident, link, checkout, remote):
        return
    remote.author = user_name(cwd or core.claudentity_home())
    for _ in range(TRIES):
        remote.fetch()
        base, commit = _read_base(ident), remote.facts_commit()
        last = base and (base.get("commit") or (base.get("incoming") or {}).get("commit"))
        if last and not commit:
            raise TeamError("the branch %s, which held the team's facts, is gone from the repository. Nothing was sent, and "
                            "the facts stay here. To bring it back: git --git-dir \"%s\" push %s %s:refs/heads/%s . If the "
                            "team has ended: claudentity team leave %s"
                            % (BRANCH, prov.fwd(remote.path), remote.url, last, BRANCH, name))
        if not os.path.isdir(_state(ident, "wiki")):  # the copy here is gone, not the team's facts: it is made anew
            base = None
        base, unsure = _settled(ident, remote, base) if base else ({"facts": _empty()}, set())
        default = _fetch_default(remote, link, _state(ident, "default.json"))
        if default.get("public") is True and link.get("auto") is True:
            _went_public(name, ident, link)
        theirs, unread = _fetch_facts(remote, base["facts"])
        shown, hidden = _visible(theirs)
        roots = _checkout(cwd, link)
        with core.locked(timeout=RECORDS_WAIT):
            kept, here = _receive(name, ident, link, base, unsure, remote.author, roots, (commit, theirs, shown, unread),
                                  default, done)
        before, after = _blobs(theirs), _blobs(_with_hidden(kept, theirs, hidden))
        change = dict((p, after.get(p)) for p in set(before) | set(after) if before.get(p) != after.get(p) or not commit)
        if commit and not change:
            _write_level(ident, link, remote, commit, here, checkout)
            return
        for p, b in change.items():
            if b is not None and len(b) > MAX_FILE:
                raise TeamError("%s would be over %d bytes for the team: nothing was sent" % (p, MAX_FILE))
        sent = remote.commit(change, commit, commit is not None, MESSAGE)
        _write_base(ident, commit, shown, pending={"commit": sent, "facts": kept})
        try:
            remote.push(sent, BRANCH)
        except TeamError as e:
            if e.unsent:  # an answer: nothing is left open
                _write_base(ident, commit, shown)
            if isinstance(e, Rejected):
                continue
            raise
        _write_base(ident, sent, kept)
        _write_level(ident, link, remote, sent, here, checkout)
        new, gone, _ = _changes(shown, kept)
        done["pushed"] += len(new) + len(gone)
        return
    raise TeamError("others pushed at the same time, %d times in a row: what was learned here goes with the next sync" % TRIES)


def _went_public(name, ident, link):
    """The default branch's team.json says the repository is public: facts are shared by themselves no more (the link's
    `auto` goes off, never on by itself), and status.json keeps it for the user, told once (basic.tell_sync_error)."""
    with core.locked(timeout=RECORDS_WAIT):
        now = core.team_link(name)
        if not now or (now.get("team"), now.get("url")) != (link["team"], link["url"]) or now.get("auto") is not True:
            return
        core.write_json_atomic(os.path.join(core.identity_wiki_path(name), core.TEAM_FILE), dict(now, auto=False))
        path = _state(ident, "status.json")
        core.write_json_atomic(path, dict(core.user_json(path), public=wiki.stamp(), public_told=False))
    link["auto"] = False


def _write_status(ident, error):
    """status.json: {"synced": when the last sync without an error was, "tried": when the last one ended, "error": the last
    one's, "told": whether the user was told of that error, "public": when a sync found the repository public and stopped
    sharing by itself, "public_told": whether the user was told of that}."""
    path = _state(ident, "status.json")
    old = core.user_json(path)
    core.write_json_atomic(path, dict(
        dict((k, old[k]) for k in ("public", "public_told") if k in old),
        synced=old.get("synced") if error else wiki.stamp(), tried=wiki.stamp(), error=error,
        told=bool(error and error == old.get("error") and old.get("told"))))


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
                import teamcmd
                teamcmd.send_waiting(name, ident, link, cwd)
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


# ---------------------------------------------------------------- what a session learned, and its undo

def whole(ident):
    """Whether all files of the team's wiki here are there, so that one may be changed: a sync reads a file that a
    session made anew as one from which all else was taken out."""
    folder = _state(ident, "wiki")
    return os.path.isfile(os.path.join(folder, "memory.md")) and os.path.isdir(os.path.join(folder, "pages"))


def pieces(rel, text):
    """The _pieces of the text of file `rel` (None: no file)."""
    return _pieces(rel, text.rstrip("\n").split("\n")) if text else []


def _key_set(rel, piece):
    return set(prov.key(rel, l) for l in piece if prov.eligible(rel, l))


def _beyond(some, others):
    """The pieces of `some` that `others` has not, or has fewer of; blank lines aside."""
    left, out = Counter(others), []
    for p in some:
        if left[p]:
            left[p] -= 1
        elif any(l.strip() for l in p):
            out.append(p)
    return out


def change(before, after, old, new, forgot=()):
    """What an undo record keeps of a change of the team's wiki, or None: {"added": [[file, line]], "removed": [[file,
    line, record]], "was": {key of a new line: the keys of those it replaced}, "before": {file: its text}}. A code block
    is one `line`, its record {key: record}. `before`, `after`: prov.texts; `old`, `new`: the records as .meta.json has
    them; `forgot`: the tags of the lines that were taken out with nothing in their place."""
    out = {"added": [], "removed": [], "was": {}, "before": {}}
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) == after.get(rel) or not (rel == "memory.md" or rel.startswith("pages/")):
            continue
        was, now = pieces(rel, before.get(rel)), pieces(rel, after.get(rel))
        out["before"][rel] = before.get(rel)
        for p in _beyond(now, was):
            out["added"].append([rel, "\n".join(p)])
            for k in _key_set(rel, p):
                was_key = new[k].get("supersedes") if isinstance(new.get(k), dict) else None
                if was_key:
                    out["was"][k] = [was_key]
        for p in _beyond(was, now):
            records = dict((k, old[k]) for k in _key_set(rel, p) if k in old)
            out["removed"].append([rel, "\n".join(p), records if len(p) > 1 else next(iter(records.values()), None)])
        # what no record names (one line replaced by two, or twice in one go): by where they stood
        told = set(k for keys in out["was"].values() for k in keys)
        for what, i, j, x, y in SequenceMatcher(None, was, now, False).get_opcodes():
            if what != "replace":
                continue
            gone = set(k for p in was[i:j] for k in _key_set(rel, p)) - told
            gone = sorted(k for k in gone if k.split("#")[1][:8] not in forgot)
            for k in set(k for p in now[x:y] for k in _key_set(rel, p)) if gone else ():
                out["was"][k] = out["was"].get(k, []) + gone
    return out if out["added"] or out["removed"] else None


def undone(folder, done, also):
    """How the team's wiki `folder` is without the change `done` (see change), line by line: what others did since stays.
    ({file: its text then, None: no such file}, [keys of the lines taken out], {key: record of the lines put back},
    [lines left as they are]). Those are the lines it added that are not there any more (somebody changed or removed
    them, or a sync moved them to the own notes) or that a teammate learned `also` (see both), and the lines it took out
    that somebody has replaced: what they replaced, or were, does not come back. Writes nothing."""
    texts, records, out = prov.texts(folder), wiki.load_meta(folder)["lines"], {}
    taken, back, left = set(), {}, []
    for rel in sorted(done["before"]):
        now, was = pieces(rel, texts.get(rel)), pieces(rel, done["before"][rel])
        came = [tuple(x[1].split("\n")) for x in done["added"] if x[0] == rel]
        gone = [(tuple(x[1].split("\n")), x[2]) for x in done["removed"] if x[0] == rel]
        news = set().union(*[_key_set(rel, p) for p in came])
        followed = set()  # the lines that somebody's line here has replaced
        for p in now:
            for k in _key_set(rel, p) - news:
                rec = records.get(k) if isinstance(records.get(k), dict) else {}
                followed.update(x for x in (rec.get("was"), rec.get("supersedes")) if isinstance(x, str))
        rows, stay, others = list(now), [], []
        heads = [p for p in came if wiki.WHEN.match(p[0].strip())]
        for p in reversed(came):
            keys = _key_set(rel, p)
            if p in heads and not any(wiki.WHEN.match(q[0].strip()) for q, _ in gone):
                continue  # a page's first line: it goes with the page
            if p in rows and not keys & also:
                del rows[len(rows) - 1 - rows[::-1].index(p)]
                taken |= keys
            else:
                stay.append(p)
        replaced = set(x for p in stay for k in _key_set(rel, p) for x in done["was"].get(k, []))
        places = {}
        for i, p in enumerate(was):
            places.setdefault(p, []).append(i)
        numbers = set()
        for p, rec in gone:
            keys = _key_set(rel, p)
            if keys & replaced or p in stay or p in rows or not places.get(p):
                continue
            if keys & followed:
                others.append(p)
                continue
            if len(p) > 1 and any(len(q) > 1 and set(_content(p)) & set(_content(q)) for q in stay):
                continue
            if wiki.WHEN.match(p[0].strip()) and rows and wiki.WHEN.match(rows[0][0].strip()):
                continue  # somebody gave the page another one
            numbers.add(places[p].pop())
            rec = rec if isinstance(rec, dict) else {}
            back.update((k, rec.get(k) if len(p) > 1 else rec or None) for k in keys)
        if not rows:  # the file as it was, its blank lines too
            numbers |= set(i for i, p in enumerate(was) if not any(l.strip() for l in p))
        lines = _lines(_put_back(rows, was, numbers))
        taken -= set(prov.key(rel, l) for l in lines)
        left += ["\n".join(p) if len(p) > 1 else prov.norm(p[0]) for p in stay[::-1] + others]
        if rel == "memory.md":
            text = "".join(l + "\n" for l in lines)
        else:
            text = "\n".join(lines) + "\n" if any(l.strip() and not wiki.WHEN.match(l.strip()) for l in lines) else None
        if text != texts.get(rel):
            out[rel] = text
    return out, sorted(taken), back, left


def unapproved(ident, keys):
    """The lines with `keys` of the team's wiki here that the next sync will hold back: the team did not have them at the
    last one, and the user of this machine has not approved what the check says of them."""
    base, facts = (_read_base(ident) or {}).get("facts") or _empty(), load(_state(ident, "wiki"))
    _, held, _ = _screen(dict(facts, lines={}), base, base, _approved(ident), share.machine())
    return [prov.norm(l) for rel, l, _ in held if prov.key(rel, l) in keys]
