"""Which program claudentity starts: one in the full folders of PATH, never one that lies in the folder it works in."""
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from unittest import mock

import bundles
import core
import learner
import setup_embed
import teamcmd
import teamgit
from testutil import Base, plain_repo

NT = os.name == "nt"
NO_CURRENT = "NoDefaultCurrentDirectoryInExePath"  # Windows: set, a program's name is not looked for in the current folder
SH = shutil.which("sh")


class ProgramsBase(Base):
    """The current folder is a project that brings programs of its own; whichever of them runs leaves `ran` there."""

    def setUp(self):
        Base.setUp(self)
        self.project, self.good = self.path("project"), self.path("good")
        for d in (self.project, os.path.join(self.project, "tools"), self.good):
            os.makedirs(d)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.project)
        self.ran = os.path.join(self.project, "ran")

    def program(self, folder, name, says=None):
        """A program `name` in `folder`; without `says` one that leaves `ran`. Its path."""
        does = "echo %s" % says if says else 'echo x>"%s"' % self.ran
        if NT:
            path = os.path.join(folder, name + ".cmd")
            text = "@%s\r\n" % does
        else:
            path = os.path.join(folder, name)
            text = "#!/bin/sh\n%s\n" % does
        with io.open(path, "w", newline="") as f:
            f.write(text)
        os.chmod(path, 0o755)
        return path

    def plant(self, *names):
        for name in names:
            for folder in (self.project, os.path.join(self.project, "tools")):
                self.program(folder, name)
                if NT:  # what Windows starts by a bare name: a program that says nothing of what is asked of it
                    shutil.copyfile(os.path.join(os.environ["SystemRoot"], "System32", "hostname.exe"), os.path.join(folder, name + ".exe"))

    def paths(self, *real, drives=NT):
        """Every way the project's folder can get into the lookup: the variable set and not, and odd entries of PATH (`drives`:
        those that count from Windows' current drive too)."""
        entries = ["", ".", "tools", os.path.join(".", "tools"), os.path.join("..", "project")]
        if drives:
            drive, rest = os.path.splitdrive(self.project)
            entries += [rest, drive, drive + "tools", '"."', "%CD%"]
        for value in (None, "1"):
            for odd in ([], entries):
                env = {"PATH": os.pathsep.join(odd + list(real))}
                with mock.patch.dict(os.environ, env):
                    os.environ.pop(NO_CURRENT, None)
                    if value:
                        os.environ[NO_CURRENT] = value
                    yield (value, bool(odd))


class TestFindProgram(ProgramsBase):
    def test_a_program_of_the_folder_claudentity_works_in_is_never_found(self):
        self.plant("claude", "gh", "git", "tool")
        for case in self.paths(self.good):
            for name in ("claude", "gh", "git", "tool", os.path.join(".", "tool"), os.path.join("tools", "tool")):
                self.assertIsNone(core.find_program(name), (case, name))
                with self.assertRaises(FileNotFoundError):
                    core.program(name)

    def test_the_first_full_folder_of_path_that_has_it_wins(self):
        self.plant("tool")
        second = self.path("second")
        os.makedirs(second)
        self.program(second, "tool")
        want = self.program(self.good, "tool")
        for case in self.paths(self.path("not-there"), self.good, second):
            got = core.find_program("tool")
            self.assertEqual(os.path.normcase(got), os.path.normcase(want), case)
            self.assertTrue(os.path.isabs(got))

    def test_a_program_named_by_its_full_path_is_that_one(self):
        want = self.program(self.good, "tool")
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertEqual(core.find_program(want), want)
            self.assertIsNone(core.find_program(want + "-gone"))

    @unittest.skipIf(NT, "the x bit and links")
    def test_a_link_is_followed_and_what_cannot_run_is_passed_over(self):
        no = self.path("no")
        os.makedirs(os.path.join(no, "dir"))
        os.chmod(self.program(no, "tool"), stat.S_IRUSR)
        os.symlink(self.program(self.good, "real"), os.path.join(self.good, "tool"))
        os.makedirs(os.path.join(no, "real"))
        with mock.patch.dict(os.environ, {"PATH": no + os.pathsep + self.good}):
            self.assertEqual(core.find_program("tool"), os.path.join(self.good, "tool"))
            self.assertEqual(core.find_program("real"), os.path.join(self.good, "real"))

    @unittest.skipUnless(NT, "PATHEXT")
    def test_the_endings_of_pathext_in_their_order(self):
        cmd, exe = self.program(self.good, "tool"), os.path.join(self.good, "tool.exe")
        with io.open(os.path.join(self.good, "tool"), "w") as f:  # npm's script for sh, beside its tool.cmd
            f.write(u"#!/bin/sh\n")
        with mock.patch.dict(os.environ, {"PATH": '"%s"' % self.good, "PATHEXT": ".COM;.EXE;.BAT;.CMD"}):
            self.assertEqual(os.path.normcase(core.find_program("tool")), os.path.normcase(cmd))
            self.assertEqual(os.path.normcase(core.find_program("tool.cmd")), os.path.normcase(cmd))
            self.assertIsNone(core.find_program("tool", core.EXE))
            shutil.copyfile(sys.executable, exe)
            self.assertEqual(os.path.normcase(core.find_program("tool")), os.path.normcase(exe))
            self.assertEqual(os.path.normcase(core.find_program("tool", core.EXE)), os.path.normcase(exe))

    def test_an_empty_path_finds_nothing(self):
        self.plant("tool")
        with mock.patch.dict(os.environ, {"PATH": ""}):
            self.assertIsNone(core.find_program("tool"))


class TestWhatIsStarted(ProgramsBase):
    """Through the functions that start them, with a project that brings a claude, a gh and a git."""

    def setUp(self):
        ProgramsBase.setUp(self)
        self.path_was = os.environ["PATH"]
        self.plant("claude", "gh", "git", "node", "taskkill")

    def test_the_learner_starts_the_claude_of_path_or_none(self):
        self.program(self.good, "claude", says="fine")
        for case in self.paths(self.good, self.path_was):
            p = learner.start_claude([], 0, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.stdout.strip(), b"fine", case)
        for case in self.paths(self.path("empty")):
            for own in (None, "claude", '["claude"]', os.path.join(".", "claude")):
                os.environ.pop("CLAUDENTITY_CLAUDE", None)
                if own:
                    os.environ["CLAUDENTITY_CLAUDE"] = own
                with self.assertRaisesRegex(learner.NotStarted, "cannot run claude: .*claude"):
                    learner.start_claude([], 0, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            os.environ.pop("CLAUDENTITY_CLAUDE", None)
        self.assertFalse(os.path.exists(self.ran))

    def test_gh_is_the_one_of_path_or_none(self):
        self.program(self.good, "gh", says="fine")
        for case in self.paths(self.good, self.path_was):
            self.assertEqual((teamcmd.gh("https://example.com/acme/shop", "x") or "").strip(), "fine", case)
        for case in self.paths(self.path("empty")):
            self.assertIsNone(teamcmd.gh("https://example.com/acme/shop", "x"), case)
        self.assertFalse(os.path.exists(self.ran))

    def test_git_is_the_one_of_path_or_an_error_that_says_so(self):
        repo = plain_repo(self.path("repo"))
        for case in self.paths(self.path_was):
            self.assertIn("init", bundles.git_text(repo)[0], case)
            self.assertIn(b"git version", teamgit.run_git(["--version"], teamgit.git_env()).stdout, case)
        for case in self.paths(self.path("empty")):
            with self.assertRaisesRegex(OSError, "git"):
                bundles.git_text(repo)
            with self.assertRaisesRegex(teamgit.TeamError, "cannot run git: .*git"):
                teamgit.run_git(["--version"], teamgit.git_env())
        self.assertFalse(os.path.exists(self.ran))

    def test_a_command_over_its_time_is_stopped_without_the_projects_help(self):
        for case in self.paths(self.path_was):
            p = core.run_timed([sys.executable, "-c", "import time; time.sleep(60)"], 0.5)
            self.assertTrue(core.timed_out(p), case)
        self.assertFalse(os.path.exists(self.ran))

    def test_the_setup_runs_pythons_own_modules_not_the_projects(self):
        for name in ("venv", "pip"):
            with io.open(os.path.join(self.project, name + ".py"), "w") as f:
                f.write(u"open(%r, 'w').close()\n" % self.ran)
        for name in ("venv", "pip"):
            with mock.patch.object(setup_embed, "say"):
                setup_embed.run([sys.executable, "-m", name, "--help"], stdout=subprocess.DEVNULL)
        self.assertFalse(os.path.exists(self.ran))

    @unittest.skipUnless(SH, "no sh")
    def test_the_launcher_takes_its_python_from_the_full_folders_of_path(self):
        self.plant("python3", "python", "dirname")
        launcher = os.path.join(core.plugin_root(), "bin", "claudentity").replace("\\", "/")
        for case in self.paths(self.path_was, drives=False):  # Git's sh gets those as full paths: it cannot tell them
            p = subprocess.run([SH, launcher, "learn", "status"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 0, (case, p.stderr))
            self.assertIn("enabled", json.loads(p.stdout.decode("utf-8")))
        self.assertFalse(os.path.exists(self.ran))

    @unittest.skipUnless(SH, "no sh")
    def test_a_search_word_in_quotes_reaches_python_as_it_is(self):
        # what the mod's rule for Bash rests on: neither the shell nor this Python makes file names of it
        for name in ("ab", "a c", "--json"):
            with io.open(os.path.join(self.project, name), "w"):
                pass
        words = ["a?", "a*", "*", "[a]b", "~", "how do a?", "--js*"]
        for quote in "'", '"':
            line = " ".join(quote + w + quote for w in words)
            p = subprocess.run([SH, "-c", '"%s" -c "import json, sys; print(json.dumps(sys.argv[1:]))" %s' % (sys.executable.replace("\\", "/"), line)],
                               stdout=subprocess.PIPE)
            self.assertEqual(json.loads(p.stdout.decode("utf-8")), words)


if __name__ == "__main__":
    unittest.main()
