"""Shared helpers that keep the tests fast (on Windows every git or python process start costs ~80 ms, so
fixtures are built once per process and copied), and Base, the test case every CLI test starts from: a
claudentity home of its own in a temp folder."""
import atexit
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
# The temp folder by its real path: claudentity resolves the paths it keeps, and on macOS /var is a link to /private/var,
# on a Windows runner RUNNER~1 is a short name for runneradmin. Every test module of a discover run shares this.
tempfile.tempdir = os.path.realpath(tempfile.gettempdir())

_templates = {}
_root = []


def _template_root():
    if not _root:
        d = tempfile.mkdtemp(prefix="claudentity-test-templates-")
        atexit.register(shutil.rmtree, d, True)
        _root.append(d)
    return _root[0]


def copy_template(key, build, dest):
    """Copy the fixture `key` to `dest` (which must not exist), building it first with
    `build(path)` the first time this process asks for it. Only for fixtures without linked
    worktrees: a copied .git must hold no absolute paths."""
    src = _templates.get(key)
    if src is None:
        src = os.path.join(_template_root(), "t%d" % len(_templates))
        os.makedirs(src)
        build(src)
        _templates[key] = src
    parent = os.path.dirname(dest)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent)
    # git may run its maintenance in the background after a commit (seen on macOS CI): its lock file can
    # vanish between listing and copying, so lock files are never copied
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("*.lock"))
    return dest


def _git(cwd, *args):
    # no background maintenance in a template another test copies (see copy_template)
    return subprocess.check_output(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "maintenance.auto=false",
                                    "-c", "gc.auto=0"] + list(args),
                                   cwd=cwd, stderr=subprocess.DEVNULL).decode().strip()


def plain_repo(dest):
    """A repository at `dest` with one empty commit (built once per process, then copied)."""
    def build(p):
        _git(p, "init", "-q")
        _git(p, "commit", "-q", "--allow-empty", "-m", "init")
        hooks = os.path.join(p, ".git", "hooks")
        for n in os.listdir(hooks) if os.path.isdir(hooks) else ():
            if n.endswith(".sample"):  # inactive examples: fewer files to copy per test
                os.remove(os.path.join(hooks, n))
    return copy_template("plain_repo", build, dest)


def _objects(repo):
    root = os.path.join(repo, ".git", "objects")
    found = set()
    for d, _, names in os.walk(root):
        for n in names:
            found.add(os.path.relpath(os.path.join(d, n), root))
    return found


def _head_commit(repo):
    """The commit HEAD points at, read from the files (no git process); None when unsure."""
    git = os.path.join(repo, ".git")
    try:
        with open(os.path.join(git, "HEAD")) as f:
            head = f.read().strip()
        if not head.startswith("ref: "):
            return head
        with open(os.path.join(git, head[5:])) as f:
            return f.read().strip()
    except (IOError, OSError):
        return None


_branch_commits = {}


def add_branch_commit(test, repo, branch, files, msg):
    """New branch `branch` in `repo` (a Base.git_repo copy, HEAD on its first commit): one
    commit with `files` ({name: text}) on top of HEAD, the checkout left as it was. Does
    what `checkout -b`, write, `add -A`, `commit`, `checkout -` does, but builds the commit
    once per process and copies its objects in."""
    key = (branch, tuple(sorted(files.items())), msg)
    made = _branch_commits.get(key)
    if made is None:
        tpl = plain_repo(os.path.join(_template_root(), "b%d" % len(_branch_commits)))
        before = _objects(tpl)
        _git(tpl, "checkout", "-q", "-b", branch)
        for name, text in files.items():
            with io.open(os.path.join(tpl, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        _git(tpl, "add", "-A")
        _git(tpl, "commit", "-q", "-m", msg)
        made = {"commit": _git(tpl, "rev-parse", "HEAD"), "dir": tpl, "objects": sorted(_objects(tpl) - before)}
        _git(tpl, "checkout", "-q", "-")
        made["base"] = _head_commit(tpl)
        _branch_commits[key] = made
    plain = (_head_commit(repo) == made["base"] and os.listdir(repo) == [".git"]
             and not os.path.exists(os.path.join(repo, ".git", "refs", "heads", branch)))
    if not plain:  # not an untouched copy (a file `add -A` would take, another first commit): the long way
        test.git(repo, "checkout", "-q", "-b", branch)
        for name, text in files.items():
            with io.open(os.path.join(repo, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        test.git(repo, "add", "-A")
        test.git(repo, "commit", "-q", "-m", msg)
        test.git(repo, "checkout", "-q", "-")
        return
    src, dst = os.path.join(made["dir"], ".git", "objects"), os.path.join(repo, ".git", "objects")
    for rel in made["objects"]:
        target = os.path.join(dst, rel)
        if not os.path.exists(target):
            if not os.path.isdir(os.path.dirname(target)):
                os.makedirs(os.path.dirname(target))
            shutil.copy2(os.path.join(src, rel), target)
    ref = os.path.join(repo, ".git", "refs", "heads", *branch.split("/"))
    if not os.path.isdir(os.path.dirname(ref)):
        os.makedirs(os.path.dirname(ref))
    with open(ref, "w") as f:
        f.write(made["commit"] + "\n")


def read_text(path):
    """A file's text as UTF-8, closed at once (a bare open() leaks it and reads in the locale's encoding)."""
    with io.open(path, encoding="utf-8") as f:
        return f.read()


# The user's own claudentity home: no test may use it. Any claudentity code that asks for the home while
# CLAUDENTITY_HOME is unset (or names it) fails the test instead of writing there or taking its locks.
REAL_HOME = os.path.normcase(os.path.realpath(os.path.join(os.path.expanduser("~"), ".claudentity")))


def _guard_home():
    import core
    real = core.claudentity_home
    if getattr(real, "guarded", False):
        return

    def claudentity_home():
        path = os.environ.get("CLAUDENTITY_HOME") or os.path.join(os.path.expanduser("~"), ".claudentity")
        if os.path.normcase(os.path.realpath(os.path.abspath(core.native_path(path)))) == REAL_HOME:
            raise AssertionError("a test reached the real claudentity home %s: give it a home of its own "
                                 "(testutil.isolate)" % REAL_HOME)
        return real()
    claudentity_home.guarded = True
    core.claudentity_home = claudentity_home


_guard_home()


def isolate(test, home):
    """Give `test` (a TestCase, in its setUp) a claudentity home of its own, CLAUDENTITY_HOME at `home` (made), the
    environment put back after it, and no records lock left set by an earlier test (learn.use_lock sets wiki.LOCK for
    the process)."""
    import wiki
    env = dict(os.environ)

    def restore():
        os.environ.clear()
        os.environ.update(env)
    test.addCleanup(restore)
    for name in ("LOCK", "PROBLEM"):
        test.addCleanup(setattr, wiki, name, None)
        setattr(wiki, name, None)
    if not os.path.isdir(home):
        os.makedirs(home)
    os.environ["CLAUDENTITY_HOME"] = home


class Base(unittest.TestCase):
    """A claudentity home of its own (CLAUDENTITY_HOME) in a temp folder, the machine's own settings left out."""

    def setUp(self):
        import embed
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        isolate(self, self.home)
        self.addCleanup(setattr, os, "fsync", os.fsync)
        os.fsync = lambda fd: None  # durability across a power cut is not what these tests see; ~4 ms a write
        # CLAUDENTITY_EMBED_HOME: a machine with the embeddings installed gave recall's meaning ranking to tests
        # written for words alone; test_embed uses the real model on purpose
        for k in ("CLAUDENTITY_CLAUDE", "CLAUDENTITY_LEARNER", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR",
                  "CLAUDENTITY_EMBED_HOME", "CLAUDENTITY_INDEX_HOME", "CLAUDENTITY_EMBED"):
            os.environ.pop(k, None)
        embed.reset()  # embed.available() is kept per process: decided again for this home
        self.addCleanup(embed.reset)
        self.out = ""
        self.err = ""

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def write(self, name, text):
        p = self.path(name)
        d = os.path.dirname(p)
        if not os.path.isdir(d):
            os.makedirs(d)
        with io.open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return p

    def git(self, cwd, *args):
        subprocess.check_call(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t"] + list(args),
            cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def git_repo(self, name):
        """A repository with one empty commit (built once per process, copied per test)."""
        return plain_repo(self.path(name))

    def git_worktree(self, repo, name):
        p = self.path(name)
        self.git(repo, "worktree", "add", "-q", p, "-b", "wt")
        return p

    def cli(self, *args):
        import core
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = core.main([str(a) for a in args])
        self.out, self.err = out.getvalue(), err.getvalue()
        return code
