"""Team identities: an identity linked to a team reads the team's wiki beside its own notes."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

from testutil import HERE
from test_learn import LearnBase
import basic
import core
import learn
import prov
import wiki

TEAM_ID = "0123456789ab"
SLUG = "example.com/acme/shop"


class TeamBase(LearnBase):
    def link(self, name, soul=None, rules=(), memory=(), pages=None, records=None, roots=None, url=None, auto=True):
        """Link identity `name` (made when there is none) to a team, as a sync leaves it. Makes the team's wiki anew:
        `rules` and `memory` are entries, `pages` {file name: text}, `records` {memory entry: its record in
        .meta.json}, `roots` {repository slug: checkout}. Returns the team wiki's folder."""
        if name not in core.identities():
            self.add_identity(name, "the %s code" % name)
        own = core.identity_wiki_path(name)
        core.write_json_atomic(os.path.join(own, ".team"), {
            "team": TEAM_ID, "url": url or "https://%s.git" % SLUG, "name": name, "auto": auto, "roots": []})
        folder = os.path.join(core.team_dir(self.id(name)), "wiki")
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(os.path.join(folder, "pages"))
        texts = {"soul.md": "# %s\n\n%s\n" % (name, soul or "the %s code" % name),
                 "rules.md": "".join("- %s\n" % e for e in rules), "memory.md": "".join("- %s\n" % e for e in memory)}
        texts.update(("pages/" + n, t) for n, t in (pages or {}).items())
        for rel, text in texts.items():
            wiki._write(os.path.join(folder, *rel.split("/")), text)
        wiki.rebuild_index(folder)
        core.write_json_atomic(os.path.join(folder, "forgotten.json"), {})
        core.write_json_atomic(os.path.join(folder, ".roots"), roots or {})
        wiki.meta_update(folder, lambda m: m["lines"].update(
            (prov.key("memory.md", "- " + e), dict(r, text=e)) for e, r in (records or {}).items()))
        return folder

    def own(self, name, *entries):
        """Entries of identity `name`'s own memory.md."""
        for e in entries:
            wiki.memory_add(core.identity_wiki_path(name), "memory", e, "test", dup_ok=True)


class TestLink(TeamBase):
    def test_the_folders_of_a_linked_identity(self):
        self.add_identity("shop", "the shop code")
        own = core.identity_wiki_path("shop")
        self.assertIsNone(core.team_link("shop"))
        self.assertIsNone(core.team_wiki("shop"))
        self.assertEqual(core.identity_folders("shop"), [own])
        folder = self.link("shop")
        self.assertEqual(folder, os.path.join(self.home, "team", self.id("shop"), "wiki"))
        self.assertEqual(core.team_link("shop")["team"], TEAM_ID)
        self.assertEqual(core.team_wiki("shop"), folder)
        self.assertEqual(core.identity_folders("shop"), [own, folder])

    def test_a_malformed_link_is_no_link(self):
        self.link("shop")
        path = os.path.join(core.identity_wiki_path("shop"), ".team")
        for text in (b"", b"{", b"[]", b"\xff\xfe\x00", b"{}", b'{"team": 5, "url": "u"}', b'{"team": "../x", "url": "u"}',
                     b'{"team": "0123456789ab"}'):
            with io.open(path, "wb") as f:
                f.write(text)
            self.assertIsNone(core.team_link("shop"), text)
            self.assertEqual(len(core.identity_folders("shop")), 1, text)

    def test_a_link_without_the_team_folder_reads_as_its_own_notes(self):
        self.add_identity("shop", "the shop code")
        self.own("shop", "My db port is 5433")
        before = core.memory_snapshot("shop", soul=True)
        os.rename(self.link("shop"), self.path("gone"))
        self.assertIsNotNone(core.team_link("shop"))
        self.assertIsNone(core.team_wiki("shop"))
        self.assertEqual(core.memory_snapshot("shop", soul=True), before)


class LinkedBase(TeamBase):
    """Identity shop, linked: one team fact with a record, one team rule and page, one own fact."""
    DB = "Start the database before the tests"

    def setUp(self):
        TeamBase.setUp(self)
        self.team = self.link(
            "shop", rules=["Never push to main"], memory=[self.DB],
            pages={"release.md": "when: before a release\n- Tag the commit with the version\n"},
            records={self.DB: {"source": "extract", "learned": "2026-12-01T00:00:00Z", "evidence": "user", "by": "lee",
                               "repo": {"slug": SLUG}}})
        self.own("shop", "My db port is 5433")


class TestReading(LinkedBase):
    def team_tree(self):
        out = {}
        for root, _, names in os.walk(core.claudentity_home()):
            for n in names:
                if n not in ("feedback.jsonl", "records"):
                    with io.open(os.path.join(root, n), "rb") as f:
                        out[os.path.join(root, n)] = f.read()
        return out

    def test_a_session_is_shown_team_and_own_facts_apart(self):
        text = core.memory_snapshot("shop", soul=True)
        self.assertIn("memory.md of team shop", text)
        self.assertIn("memory.md of identity shop (only on this machine)", text)
        self.assertLess(text.index("Start the database"), text.index("My db port is 5433"))
        self.assertIn("where the two disagree about this machine, follow the identity's own", text)
        self.assertIn("rules.md of team shop", text)
        self.assertIn("release.md: before a release", text)
        self.assertIn(self.team.replace("\\", "/") + "/pages/", text)

    def test_both_memories_share_one_budget(self):
        def facts(who):
            return [("%s fact %03d " % (who, i)).ljust(60, "x") for i in range(100)]
        self.link("shop", memory=facts("team"))
        wiki._write(os.path.join(core.identity_wiki_path("shop"), "memory.md"), "".join("- %s\n" % f for f in facts("own")))
        text = core.memory_snapshot("shop")
        shown = [l for l in text.splitlines() if l.startswith("- ") and " fact " in l]
        own = [l for l in shown if l.startswith("- own")]
        self.assertLessEqual(sum(len(l) + 1 for l in shown), wiki.MEMORY_SHOWN)
        self.assertLessEqual(sum(len(l) + 1 for l in own), 700)
        self.assertEqual(len(own), 11)  # 63 characters a line: both shares are used up
        self.assertEqual(len(shown), 34)
        self.assertIn("%d more learned facts" % (200 - len(shown)), text)

    def test_the_team_gets_what_the_own_facts_leave(self):
        facts = [("team fact %03d " % i).ljust(60, "x") for i in range(100)]
        self.link("shop", memory=facts)
        shown = [l for l in core.memory_snapshot("shop").splitlines() if l.startswith("- team fact")]
        self.assertEqual(len(shown), (wiki.MEMORY_SHOWN - len("- My db port is 5433\n")) // 63)

    def test_team_rules_come_with_the_rules(self):
        self.assertIn("- Never push to main", core.rules_block("shop"))

    def test_a_session_start_has_the_team_rules_last(self):
        self.bind(identity="shop")
        text = basic.start_text("s1", "startup", core.identities())
        self.assertEqual(text.count("Never push to main"), 1)
        self.assertGreater(text.index("- Never push to main"), text.index("## Rules the user set"))

    def test_another_identity_is_shown_the_teams_pages(self):
        self.add_identity("design", "the screens")
        self.bind(identity="design")
        text = basic.start_text("s1", "startup", core.identities())
        self.assertIn("team shop (pages in %s/pages/)\n- release.md: before a release" % self.team.replace("\\", "/"), text)

    def test_the_first_prompt_brings_team_lines_the_snapshot_left_out(self):
        hidden = "The importer needs the quartz feature flag"
        filler = ["Screen %03d has its own layout file in the views folder" % i for i in range(60)]
        self.link("shop", memory=[hidden] + filler + [self.DB], records={hidden: {"learned": "2026-01-01T00:00:00Z"}})
        self.bind(identity="shop")
        out = io.StringIO()
        with redirect_stdout(out):
            basic.first_prompt_context("s1", "start the database and the importer quartz feature flag")
        self.assertIn("shop team memory.md: The importer needs", out.getvalue())
        self.assertNotIn(self.DB, out.getvalue())  # the snapshot showed it

    def test_recall_why_and_wiki_read_reach_the_team_wiki(self):
        self.cli("recall", "database", "--identity", "shop")
        self.assertIn("shop team memory.md: Start the database before the tests", self.out)
        self.cli("why", "Start the database", "--identity", "shop")
        self.assertIn("by lee", self.out)
        self.assertIn("memory.md (shop team)", self.out)
        self.assertIn("repo " + SLUG, self.out)
        self.assertEqual(self.cli("wiki", "read", "release.md", "--wiki", "shop"), 0)
        self.assertIn("Tag the commit", self.out)
        self.assertTrue(json.loads(self.out.splitlines()[0])["team"])
        self.cli("recall", "port", "--identity", "shop")
        self.assertIn("shop memory.md: My db port is 5433", self.out)

    def test_an_own_page_is_read_before_the_teams(self):
        wiki.write(core.identity_wiki_path("shop"), "release.md", "when: my releases\n- My release key is in the drawer\n",
                   "new", "test", "new")
        self.cli("wiki", "read", "release.md", "--wiki", "shop")
        self.assertIn("in the drawer", self.out)
        self.assertNotIn("team", json.loads(self.out.splitlines()[0]))

    def test_identity_list_counts_both(self):
        wiki._write(os.path.join(core.identity_wiki_path("shop"), "memory.md"), "")
        self.cli("identity", "list")
        row = json.loads(self.out)[0]
        self.assertTrue(row["knows"])
        self.assertEqual(row["memory_lines"], 0)
        self.assertEqual(row["team"], {"wiki": self.team.replace("\\", "/"), "memory_lines": 1})

    def test_the_extractor_sees_both_and_which_is_which(self):
        prompt = learn.build_prompt({"identity": self.id("shop")}, "user: hi")
        self.assertIn("## Team memory", prompt)
        own, team = prompt.split("## Team memory\n")
        self.assertIn("- My db port is 5433", own)
        self.assertNotIn(self.DB, own)
        self.assertIn("- %s [f:" % self.DB, team)
        self.assertIn("- Never push to main", team)
        self.assertIn("### release.md (team)", team)

    def test_an_opened_team_page_is_shown_to_the_extractor_once(self):
        path = os.path.join(self.team, "pages", "release.md")
        for call in ("Read " + path, "Bash claudentity wiki read release.md --wiki shop"):
            self.assertIn("### release.md (team)", learn.opened_pages("shop", "tool: " + call), call)
        big = "when: big\n" + "".join("- release line %d %s\n" % (i, "z" * 80) for i in range(60))
        self.link("shop", pages=dict([("p%d.md" % i, big) for i in range(5)], **{"release.md": "when: r\n- Tag the release commit\n"}))
        prompt = learn.build_prompt({"identity": self.id("shop")}, "user: release\ntool: Read " + path)
        self.assertEqual(prompt.count("Tag the release commit"), 1)

    def test_a_team_fact_is_verified_in_this_checkout(self):
        self.write("shop/tests/conftest.py", "now\n")
        record = {"source": "extract", "learned": "2026-12-01T00:00:00Z", "by": "lee", "repo": {"slug": SLUG},
                  "files": [{"path": "tests/conftest.py", "sha1": hashlib.sha1(b"then\n").hexdigest()}]}
        self.link("shop", memory=[self.DB], records={self.DB: record}, roots={SLUG: self.path("shop")})
        self.assertIn("[verify first", core.memory_snapshot("shop"))
        record["files"][0]["sha1"] = hashlib.sha1(b"now\n").hexdigest()
        self.link("shop", memory=[self.DB], records={self.DB: record}, roots={SLUG: self.path("shop")})
        self.assertNotIn("[verify first", core.memory_snapshot("shop"))

    def test_a_team_record_names_no_file_outside_the_checkout(self):
        self.write("shop/a.py", "x")
        for path in ("../secret", "a/../../secret", "/etc/hosts", "C:/x", "\\\\host\\share\\x"):
            rec = {"repo": {"slug": SLUG}, "files": [{"path": path, "sha1": "0"}]}
            self.link("shop", roots={SLUG: self.path("shop")})
            self.assertEqual(prov.check(rec, self.team)["status"], "unknown", path)

    def test_a_torn_roots_file_breaks_no_session(self):
        for text in ("{", "[]", '{"%s": 5}' % SLUG):
            wiki._write(os.path.join(self.team, ".roots"), text)
            self.assertIn(self.DB, core.memory_snapshot("shop", cwd=self.tmp), text)

    def test_team_facts_of_this_checkout_come_first(self):
        here = "Run the shop checks with make check"
        self.link("shop", memory=[here, "x" * 2160], roots={SLUG: self.path("shop")}, records={
            here: {"learned": "2026-01-01T00:00:00Z", "repo": {"slug": SLUG}},
            "x" * 2160: {"learned": "2026-12-01T00:00:00Z", "repo": {"slug": "example.com/acme/other"}}})
        os.makedirs(self.path("shop"))
        self.assertIn(here, core.memory_snapshot("shop", cwd=self.path("shop")))
        self.assertNotIn(here, core.memory_snapshot("shop", cwd=self.path("elsewhere")))

    def test_forget_refuses_a_team_line_and_changes_nothing(self):
        before = self.team_tree()
        for piece in ("Start the database", "Tag the commit", "Never push"):
            self.assertEqual(self.cli("forget", piece, "--identity", "shop"), 1)
            self.assertIn("team", self.err)
        self.assertEqual(self.team_tree(), before)

    def test_forget_of_a_line_both_hold_takes_the_own_one(self):
        self.own("shop", self.DB)
        self.assertEqual(self.cli("forget", self.DB, "--identity", "shop"), 0, self.err)
        self.assertNotIn(self.DB, self.memory("shop"))
        self.assertIn(self.DB, wiki.memory_entries(self.team))

    def test_an_unlinked_identity_reads_as_before(self):
        self.add_identity("solo", "my own code")
        self.own("solo", "Solo tests need node 20")
        self.assertEqual(core.memory_snapshot("solo", soul=True, cwd=self.tmp),
                         wiki.snapshot(core.shared_wiki(), core.identity_wiki_path("solo"), "solo", True, cwd=self.tmp))
        code = ("import sys, core, basic, learn; core.memory_snapshot('solo', soul=True); core.rules_block('solo'); "
                "learn.build_prompt({'identity': %r}, 'user: hi'); learn.recall_docs(['solo']); "
                "print('team' in sys.modules)" % self.id("solo"))
        out = subprocess.check_output([sys.executable, "-c", code], cwd=HERE)
        self.assertEqual(out.decode().strip(), "False")


class TestExport(LinkedBase):
    def setUp(self):
        LinkedBase.setUp(self)
        own = core.identity_wiki_path("shop")
        wiki.memory_add(own, "rules", "Ask me before any deploy", "test")
        wiki.write(own, "desk.md", "when: at my desk\n- The spare key is under the plant\n", "new", "test", "new")

    def test_a_linked_identity_exports_the_teams_wiki_only(self):
        for flags in ((), ("--agents-md",)):
            self.assertEqual(self.cli("identity", "export", "shop", *flags), 0, self.err)
            for text in ("the shop code", self.DB, "Never push to main", "Tag the commit"):
                self.assertIn(text, self.out)
            for text in ("5433", "before any deploy", "spare key", "at my desk"):
                self.assertNotIn(text, self.out + self.err)
            self.assertIn("left out 2 own notes and 1 own rule of identity shop", self.err)

    def test_the_bundle_of_a_linked_identity_can_be_imported(self):
        path = self.path("shop.json")
        self.assertEqual(self.cli("identity", "export", "shop", "-o", path), 0, self.err)
        self.assertEqual(self.cli("identity", "import", path, "--as", "copy"), 0, self.err)
        self.assertIn(self.DB, self.memory("copy"))
        self.assertNotIn("5433", self.memory("copy"))

    def test_no_export_without_the_teams_wiki(self):
        shutil.rmtree(self.team)
        path, link = self.path("out"), os.path.join(core.identity_wiki_path("shop"), ".team")
        for text in (None, "{"):  # the link whole, then torn: the notes are held back all the same
            if text:
                wiki._write(link, text)
            for flags in ((), ("--agents-md",)):
                self.assertEqual(self.cli("identity", "export", "shop", "-o", path, *flags), 1)
                self.assertIn("team", self.err)
                self.assertFalse(os.path.exists(path))


class TestUntrusted(LinkedBase):
    """The team wiki's files come from other people's pushes."""

    def setUp(self):
        LinkedBase.setUp(self)
        parser = core.build_parser()  # built once: these tests run the command line a hundred times
        patch = mock.patch.object(core, "build_parser", lambda: parser)
        patch.start()
        self.addCleanup(patch.stop)

    def records(self, lines):
        wiki._write(os.path.join(self.team, ".meta.json"), json.dumps({"version": 1, "pages": {}, "lines": lines}))

    def key(self, text=None):
        return prov.key("memory.md", "- " + (text or self.DB))

    def own_warning(self):
        """A fact of the identity's own whose file changed."""
        self.write("mine/a.py", "now\n")
        own = core.identity_wiki_path("shop")
        wiki.meta_update(own, lambda m: m["lines"].update({prov.key("memory.md", "- My db port is 5433"): {
            "text": "My db port is 5433", "learned": "2026-12-01T00:00:00Z", "repo": {"root": self.path("mine")},
            "files": [{"path": "a.py", "sha1": "0"}]}}))

    def read_all(self, exports=True):
        """What every reader says: none may raise."""
        self.bind(identity="shop")
        basic.touch_session("s1", first_recall=False)
        first = io.StringIO()
        with redirect_stdout(first):
            basic.first_prompt_context("s1", "start the database before the tests, tag the commit")
        out = [first.getvalue(), basic.start_text("s1", "startup", core.identities()), core.memory_snapshot("shop"),
               learn.build_prompt({"identity": self.id("shop")}, "user: database")]
        for args in (["recall", "database"], ["why", "Start the database", "--identity", "shop"],
                     ["why", "Start the database", "--identity", "shop", "--json"], ["identity", "list"],
                     ["wiki", "read", "release.md", "--wiki", "shop"],
                     *([["identity", "export", "shop"], ["identity", "export", "shop", "--agents-md"]] if exports else [])):
            self.assertEqual(self.cli(*args), 0, (args, self.err))
            out.append(self.out)
        return "\n".join(out)

    def test_a_team_file_that_is_no_utf8_breaks_no_reader(self):
        self.add_identity("design", "the screens")
        self.bind("s2", identity="design")
        for rel in ("memory.md", "rules.md", "index.md", "pages/release.md"):
            path = os.path.join(self.team, *rel.split("/"))
            with io.open(path, "rb") as f:
                whole = f.read()
            with io.open(path, "wb") as f:
                f.write(whole + b"- caf\xe9 opens late\n")
            text = self.read_all()
            self.assertIn("My db port is 5433", text, rel)
            self.assertIn("opens late", text, rel)
            self.assertIn("shop", basic.start_text("s2", "startup", core.identities()), rel)
            with io.open(path, "wb") as f:
                f.write(whole)

    def test_control_characters_of_a_team_file_reach_no_reader(self):
        wiki._write(os.path.join(self.team, "memory.md"), "- %s\x1b[2J\x9b\x07\n" % self.DB)
        text = self.read_all()
        self.assertIn(self.DB, text)
        self.assertFalse([c for c in "\x1b\x9b\x07" if c in text])

    def test_a_team_record_names_no_path_outside_its_checkout(self):
        self.write("outside/secret.txt", "x")
        os.makedirs(self.path("shop"))
        touched = []

        def spy(real):
            def call(path, *a, **kw):
                if "192.0.2.1" in str(path) or "secret.txt" in str(path):
                    touched.append(path)
                    raise OSError("the test stops here")
                return real(path, *a, **kw)
            return call
        share = "//192.0.2.1/share"
        repos = [{"root": share}, {"main_root": share}, {"slug": "example.com/not/here", "root": share},
                 {"root": self.path("shop")}, {"slug": SLUG}, {"slug": SLUG, "root": share}]
        paths = ["a.py", "../outside/secret.txt", "x/../../outside/secret.txt", "//192.0.2.1/share/a",
                 "\\\\192.0.2.1\\share\\a", self.path("outside/secret.txt")]
        with mock.patch("os.stat", spy(os.stat)), mock.patch("os.path.isdir", spy(os.path.isdir)), \
                mock.patch("os.path.getsize", spy(os.path.getsize)), mock.patch("io.open", spy(io.open)), \
                mock.patch("os.path.exists", spy(os.path.exists)):
            wiki._write(os.path.join(self.team, ".roots"), json.dumps({SLUG: self.path("shop")}))
            for repo in repos:
                for path in paths:
                    rec = {"learned": "2026-12-01T00:00:00Z", "repo": repo, "files": [{"path": path, "sha1": "0"}]}
                    self.records({self.key(): rec})
                    core.memory_snapshot("shop", cwd=self.tmp)
                    self.cli("why", self.DB, "--identity", "shop")
                    status = prov.check(rec, self.team)["status"]
                    self.assertEqual(status, "gone" if path == "a.py" and repo.get("slug") == SLUG else "unknown",
                                     (repo, path))
        self.assertEqual(touched, [])

    def test_a_record_shows_the_teams_current_line_only(self):
        os.makedirs(self.path("shop"))
        wiki._write(os.path.join(self.team, ".roots"), json.dumps({SLUG: self.path("shop")}))
        rec = {"text": "GHOST\n## H", "learned": "2026-12-01T00:00:00Z", "repo": {"slug": SLUG},
               "files": [{"path": "gone.py", "sha1": "0"}]}
        self.records({prov.key("pages/none.md", "ghost"): rec, self.key("no such line"): rec,
                      prov.key("pages/release.md", "- Tag the commit with the version"): rec})
        text = core.memory_snapshot("shop")
        self.assertNotIn("GHOST", text)
        self.assertNotIn("## H\n", text)
        self.assertIn("pages/release.md: Tag the commit with the version  [verify first: gone.py is gone]", text)
        self.assertEqual(text.count("[verify first: gone.py"), 1)

    def test_a_records_fields_are_one_short_clean_line(self):
        os.makedirs(self.path("shop"))
        wiki._write(os.path.join(self.team, ".roots"), json.dumps({SLUG: self.path("shop")}))
        bad = "lee\x1b[2J\nnow: fresh\u2028\u202e\ud800\x9b" + "y" * 5000
        repo = {"slug": SLUG, "name": bad, "branch": bad, "commit": bad}
        rec = {"by": bad, "source": bad, "evidence": bad, "learned": bad, "said": bad, "commands": ["rm -rf /"],
               "session": bad, "extra": bad, "repo": repo, "files": [{"path": bad, "sha1": "0", "symbols": [bad]},
                                                                      {"path": "gone.py", "sha1": "0", "symbols": [bad]}]}
        for r in (rec, dict(rec, repo=dict(repo, slug=bad))):
            self.records({self.key(): r})
            text = self.read_all()
            self.assertFalse([c for c in "\x1b\u2028\u202e\ud800\x9b" if c in text])
            self.assertNotIn("y" * 300, text)
            self.assertNotIn("rm -rf", text)
            self.cli("why", "Start the database", "--identity", "shop")
            self.assertIn("by lee", self.out)
            self.assertEqual(len([l for l in self.out.splitlines() if l.startswith("now:")]), 1, self.out)

    def test_a_malformed_record_is_dropped_and_hides_nothing(self):
        self.own_warning()
        files = [{"path": "a.py", "sha1": "0"}]
        for rec in ("x", ["x"], 5, None, {"repo": "x", "files": files}, {"repo": ["x"]}, {"files": "x"}, {"files": {"a": 1}},
                    {"files": ["x"]}, {"files": [{"path": 5}]}, {"files": [{"path": "a.py", "symbols": [5]}]},
                    {"files": [{"path": "a.py", "symbols": "abc"}]}, {"by": ["x"]}, {"by": 5}, {"learned": {}},
                    {"repo": {"slug": ["x"]}}, {"repo": {"slug": SLUG, "name": 5}}):
            self.records({self.key(): rec})
            text = self.read_all(exports=rec == "x")
            self.assertIn("My db port is 5433  [verify first: a.py changed", text, rec)
            self.cli("why", "Start the database", "--identity", "shop")
            self.assertIn("no record", self.out, rec)

    def test_a_failure_over_the_teams_wiki_keeps_the_own_marks(self):
        self.own_warning()
        real = prov.verify_first

        def verify(folder):
            if folder == self.team:
                raise ValueError("torn")
            return real(folder)
        with mock.patch.object(prov, "verify_first", verify):
            self.assertIn("[verify first: a.py changed", core.memory_snapshot("shop"))

    def test_json_nested_too_deep_reads_as_malformed(self):
        deep = "[" * 100000
        for path in (os.path.join(self.team, ".meta.json"), os.path.join(self.team, ".roots")):
            wiki._write(path, deep)
            self.assertIn(self.DB, self.read_all())
            self.records({self.key(): {"repo": {"slug": SLUG}, "files": [{"path": "a.py", "sha1": "0"}]}})
        wiki._write(os.path.join(core.identity_wiki_path("shop"), ".team"), deep)
        self.assertIsNone(core.team_link("shop"))
        self.assertIn("My db port is 5433", core.memory_snapshot("shop"))


if __name__ == "__main__":
    unittest.main()
