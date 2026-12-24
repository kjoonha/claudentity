"""core.py: the home and its config, the identities and their ids, paths, names, the feedback log and the command line."""
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import testutil
from testutil import Base, HERE
import core
import wiki


class TestState(Base):
    def test_first_run_creates_home_and_defaults(self):
        home = os.path.join(self.tmp, "nope")
        os.environ["CLAUDENTITY_HOME"] = home
        self.assertEqual(core.identities(), {})
        self.assertIs(core.load_config()["statusline"], True)
        self.assertTrue(os.path.isdir(home))

    def test_the_home_defaults_to_dot_claudentity(self):
        os.environ.pop("CLAUDENTITY_HOME")
        os.environ["HOME"] = os.environ["USERPROFILE"] = self.path("user")
        self.assertEqual(os.path.normcase(core.claudentity_home()),
                         os.path.normcase(os.path.join(self.path("user"), ".claudentity")))

    def test_config_file_overrides_defaults(self):
        self.write("home/config.json", '{"icons": "plain", "wiki_path": "~/w"}')
        c = core.load_config()
        self.assertEqual(c["icons"], "plain")
        self.assertFalse(c["wiki_path"].startswith("~"))

    def test_normalize_windows_forms(self):
        self.assertEqual(core.normalize_path("/c/Users/X/r/.git", windows=True), "c:/users/x/r/.git")
        self.assertEqual(core.normalize_path("C:\\Users\\X\\r\\.git\\", windows=True), "c:/users/x/r/.git")
        self.assertEqual(core.normalize_path("/home/U/r/.git/", windows=False), "/home/U/r/.git")

    def test_slug(self):
        self.assertEqual(core.slug("My.Repo_v2"), "my-repo-v2")
        self.assertEqual(core.slug("9lives"), "x9lives")
        self.assertEqual(len(core.slug("a" * 40)), 24)
        self.assertEqual(core.slug("--a--b--"), "a-b")

    def test_the_wiki_is_one_folder_per_identity(self):
        root = core.load_config()["wiki_path"]
        ident = core.new_identity("backend")
        path = core.identity_wiki_path("backend")
        self.assertEqual(os.path.normcase(path), os.path.normcase(os.path.join(root, "identities", "backend")))
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(core.identities(), {"backend": ident})

    def test_identity_names(self):
        self.assertIsNone(core.identity_name_problem("web-backend"))
        for bad in ("Web", "9x", "a_b", "x" * 25, "shared"):
            self.assertTrue(core.identity_name_problem(bad), bad)


class TestIdentityCli(Base):
    def test_add_list_soul_rename_remove(self):
        self.assertEqual(self.cli("identity", "add", "backend", "--about", "the API and its database"), 0, self.err)
        self.assertEqual(self.cli("identity", "add", "backend", "--about", "again"), 1)
        self.assertIn("exists already", self.err)
        self.assertEqual(self.cli("identity", "add", "shared", "--about", "x"), 1)
        self.assertEqual(self.cli("identity", "soul", "backend", "--about", "the API"), 0, self.err)
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        rows = json.loads(self.out)
        self.assertEqual([(r["name"], r["about"], r["knows"]) for r in rows], [("backend", "the API", False)])
        self.assertEqual(self.cli("identity", "rename", "backend", "api"), 0, self.err)
        self.assertEqual(list(core.identities()), ["api"])
        self.assertEqual(self.cli("identity", "remove", "api"), 0, self.err)
        self.assertEqual(core.identities(), {})
        self.assertTrue(json.loads(self.out)["wiki_kept_at"].startswith(
            core.identity_wiki_path("api").replace("\\", "/") + ".removed-"))
        self.assertEqual(self.cli("identity", "remove", "api"), 1)
        self.assertIn("no identity api", self.err)


class TestCli(Base):
    def test_cli_prints_non_ascii_text_under_a_legacy_locale(self):
        self.assertEqual(self.cli("identity", "add", "web", "--about", u"❯ 1. Yes 한글"), 0, self.err)
        env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="ascii")
        p = subprocess.Popen([sys.executable, os.path.join(HERE, "claudentity.py"), "identity", "list"],
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate()
        self.assertEqual(p.returncode, 0, err)
        self.assertIn(u"❯ 1. Yes 한글", out.decode("utf-8"))

    def test_a_failing_command_is_logged_by_itself(self):
        self.assertNotEqual(self.cli("identity", "soul", "no-such-identity", "--about", "x"), 0)
        self.assertIn("cli", [e["kind"] for e in core.read_feedback()])

    def test_a_broken_log_line_never_stops_a_command(self):
        with open(core.feedback_path(), "w") as f:
            f.write('7\nnull\n{"kind": "cli", "ts": "x"}\n{torn')
        self.assertEqual(self.cli("identity", "soul", "no-such-identity", "--about", "x"), 1)  # fails, no crash
        self.assertTrue(any(e.get("kind") == "cli" for e in core.read_feedback()))

    def test_unknown_commands_are_refused(self):
        for gone in (["job", "new", "x"], ["board"], ["feedback", "x"]):
            self.assertEqual(self.cli(*gone), 1, gone)


class TestNoWindow(Base):
    @unittest.skipUnless(os.name == "nt", "console windows are Windows'")
    def test_a_command_and_the_kill_of_one_that_hangs_open_no_console_window(self):
        started, real = [], subprocess.Popen

        class Popen(real):
            def __init__(self, argv, **kw):
                started.append((argv[0], kw.get("creationflags", 0) & subprocess.CREATE_NO_WINDOW))
                real.__init__(self, argv, **kw)
        with mock.patch.object(subprocess, "Popen", Popen):
            p = core.run_timed([sys.executable, "-c", "import time; time.sleep(60)"], 1)
        self.assertTrue(core.timed_out(p))
        taskkill = os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe")  # Windows' own, by its full path
        self.assertEqual([(os.path.normcase(program), flag) for program, flag in started],
                         [(os.path.normcase(program), subprocess.CREATE_NO_WINDOW) for program in (sys.executable, taskkill)])


class TestIsolation(Base):
    def test_the_real_home_is_out_of_reach(self):
        os.environ["CLAUDENTITY_HOME"] = testutil.REAL_HOME
        with self.assertRaises(AssertionError):
            core.claudentity_home()

    def test_a_command_installs_the_records_lock(self):
        self.assertIsNone(wiki.LOCK)
        self.assertEqual(self.cli("learned"), 0, self.err)
        with wiki.LOCK():
            self.assertTrue(core.holds("records"))
            self.assertIsNone(wiki.LOCK())  # held already: no nesting

    def test_a_records_lock_an_earlier_test_set_is_gone(self):
        import test_prov
        seen = []

        def probe(base):
            class Probe(base):
                def runTest(self):
                    seen.append(wiki.LOCK)
            return Probe()
        for case in (probe(test_prov.Base), probe(Base)):
            wiki.LOCK = lambda: None  # what learnbase.use_lock leaves for the process
            unittest.TextTestRunner(stream=io.StringIO()).run(case)
            self.assertEqual(seen.pop(), None)
            self.assertIsNone(wiki.LOCK)  # and none is left for the next test

if __name__ == "__main__":
    unittest.main()
