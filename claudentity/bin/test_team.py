"""Team identities: an identity linked to a team reads the team's wiki beside its own notes."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from testutil import HERE, Base, copy_template
from test_learn import LearnBase
import basic
import core
import extractor
import prov
import teamgit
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

    def test_an_own_page_is_read_before_the_teams_and_each_says_whose(self):
        own_wiki = core.identity_wiki_path("shop")
        wiki.write(own_wiki, "release.md", "when: my releases\n- My release key is in the drawer\n", "new", "test", "new")
        self.cli("wiki", "read", "release.md", "--wiki", "shop")
        own, _, mine, team, _, theirs = self.out.splitlines()
        self.assertEqual((json.loads(own)["team"], mine), (False, "- My release key is in the drawer"))
        self.assertEqual((json.loads(team)["team"], theirs), (True, "- Tag the commit with the version"))
        self.assertEqual(json.loads(own)["base"], wiki.read(own_wiki, "release.md")["base"])
        opened = extractor.opened_pages("shop", "tool: Bash claudentity wiki read release.md --wiki shop")
        self.assertIn("in the drawer", opened)
        self.assertIn("### release.md (team)", opened)

    def test_identity_list_counts_both(self):
        wiki._write(os.path.join(core.identity_wiki_path("shop"), "memory.md"), "")
        self.cli("identity", "list")
        row = json.loads(self.out)[0]
        self.assertTrue(row["knows"])
        self.assertEqual(row["memory_lines"], 0)
        self.assertEqual(row["team"], {"wiki": self.team.replace("\\", "/"), "memory_lines": 1})

    def test_the_extractor_sees_both_and_which_is_which(self):
        prompt = extractor.build_prompt({"identity": self.id("shop")}, "user: hi")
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
            self.assertIn("### release.md (team)", extractor.opened_pages("shop", "tool: " + call), call)
        big = "when: big\n" + "".join("- release line %d %s\n" % (i, "z" * 80) for i in range(60))
        self.link("shop", pages=dict([("p%d.md" % i, big) for i in range(5)], **{"release.md": "when: r\n- Tag the release commit\n"}))
        prompt = extractor.build_prompt({"identity": self.id("shop")}, "user: release\ntool: Read " + path)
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

    def test_forget_refuses_a_team_rule_and_changes_nothing(self):  # the default branch holds the rules
        before = self.team_tree()
        self.assertEqual(self.cli("forget", "Never push", "--identity", "shop"), 1)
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
        code = ("import sys, core, basic, extractor, lookup; core.memory_snapshot('solo', soul=True); core.rules_block('solo'); "
                "extractor.build_prompt({'identity': %r}, 'user: hi'); lookup.recall_docs(['solo']); "
                "print(any(m.startswith('team') for m in sys.modules))" % self.id("solo"))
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
               extractor.build_prompt({"identity": self.id("shop")}, "user: database")]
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


TOKEN = "tok" + "123456"  # a made-up credential


class TestUrls(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(teamgit.clean_url("https://kim:" + TOKEN + "@example.com/acme/shop.git"),
                         "https://example.com/acme/shop.git")
        self.assertEqual(teamgit.slug("git@example.com:acme/shop.git"), teamgit.slug("https://example.com/acme/shop"))
        for bad in ("ext::sh -c id", "--upload-pack=id", "http://example.com/x", ""):
            with self.assertRaises(teamgit.TeamError):
                teamgit.clean_url(bad)

    def test_no_credential_stays_in_a_url(self):
        for given, kept in (("https://%s@example.com/acme/shop", "https://example.com/acme/shop"),
                            ("https://kim:p@%s@example.com:8443/acme/shop", "https://example.com:8443/acme/shop"),
                            ("ssh://git:%s@example.com:2222/acme/shop", "ssh://git@example.com:2222/acme/shop")):
            self.assertEqual(teamgit.clean_url(given % TOKEN), kept)

    def test_other_forms_are_kept(self):
        here = os.path.abspath(HERE).replace("\\", "/")
        for url in ("git@example.com:acme/shop.git", "ssh://example.com/acme/shop.git", "https://[::1]:8443/acme/shop",
                    "file:///srv/git/shop.git", "file://server/share/shop.git", here):
            self.assertEqual(teamgit.clean_url(url), url)
        self.assertEqual(teamgit.clean_url("HTTPS://example.com/acme/shop"), "https://example.com/acme/shop")

    def test_a_refused_url_is_not_repeated(self):
        for bad in ("http://kim:%s@example.com/x", "https://kim:%s/ss@example.com/x", "https://kim:12/%s@example.com/x",
                    "https://example.com/x?private_token=%s", "kim:%s@example.com:x", "file://kim:%s@example.com/x"):
            with self.assertRaises(teamgit.TeamError) as e:
                teamgit.clean_url(bad % TOKEN)
            self.assertNotIn(TOKEN, str(e.exception))

    def test_urls_that_would_pass_options_or_are_no_repository(self):
        for bad in ("ssh://-oProxyCommand=id/x", "ssh://-oProxyCommand=id@example.com/x", "-oProxyCommand=id@example.com:x",
                    "git@-oProxyCommand=id:x", "git@example.com:-x", "git@example.com:a\nb", "https://example.com",
                    "https://example.com/", "shop", "./shop", "../shop", "git://example.com/x", "ssh://%2doX=y/x", None, 5):
            with self.assertRaises(teamgit.TeamError, msg=repr(bad)):
                teamgit.clean_url(bad)

    def test_slug(self):
        for url in ("https://example.com/acme/shop", "https://EXAMPLE.com:8443/acme/shop.git/",
                    "https://kim:" + TOKEN + "@example.com/acme/shop.git", "ssh://git@example.com:2222/acme/shop.git",
                    "git@example.com:/acme/shop.git"):
            self.assertEqual(teamgit.slug(url), SLUG)
        # records carry the slug to teammates: no folder of this machine
        self.assertEqual(teamgit.slug("file:///home/kim/shop.git"), "localhost/shop")


class TestPointer(Base):
    GOOD = {"format": "claudentity-team", "version": 1, "id": TEAM_ID, "name": "shop",
            "url": "https://example.com/acme/shop.git", "public": False}

    def setUp(self):
        Base.setUp(self)
        os.makedirs(self.path("shop/.git"))
        os.makedirs(self.path("shop/src/deep"))

    def pointer(self, where="shop", **change):
        self.write("shop/.claudentity/team.json", json.dumps(dict(self.GOOD, **change)))
        return teamgit.pointer(self.path(where))

    def test_the_pointer_of_a_checkout(self):
        self.assertIsNone(teamgit.pointer(self.path("shop")))
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process")):
            self.assertEqual(self.pointer(), self.GOOD)
            self.assertEqual(self.pointer("shop/src/deep"), self.GOOD)
        self.assertIsNone(teamgit.pointer(self.tmp))
        self.assertIsNone(teamgit.pointer(None))

    def test_a_credential_is_dropped_and_a_newer_version_read(self):
        self.assertEqual(self.pointer(url="https://kim:" + TOKEN + "@example.com/acme/shop.git"), self.GOOD)
        self.assertEqual(self.pointer(version=2)["version"], 2)

    def test_a_malformed_pointer_is_none(self):
        for change in ({"format": "x"}, {"format": None}, {"version": "1"}, {"version": 0}, {"version": True},
                       {"id": "0123"}, {"id": TEAM_ID + "\n"}, {"id": 5}, {"name": "../x"}, {"name": "shop\n"},
                       {"name": "shared"}, {"name": None}, {"name": ["shop"]}, {"url": "ext::sh -c id"}, {"url": None}):
            self.assertIsNone(self.pointer(**change), change)
        for text in ("", "{", "[]", "5", "[" * 100000):
            self.write("shop/.claudentity/team.json", text)
            self.assertIsNone(teamgit.pointer(self.path("shop")))


class GitBase(Base):
    """A remote (a bare repository whose default branch `main` has two code commits, reached by file://) and a Remote
    on it, with no git configuration of the user's or the machine's."""

    def setUp(self):
        Base.setUp(self)
        self.git_setup()

    def git_setup(self):
        for k in [k for k in os.environ if k.startswith("GIT_") or k in ("XDG_CONFIG_HOME", "SSH_ASKPASS")]:
            del os.environ[k]
        os.makedirs(self.path("user"))
        os.environ.update(HOME=self.path("user"), USERPROFILE=self.path("user"), GIT_CONFIG_NOSYSTEM="1",
                          GIT_CONFIG_GLOBAL=self.write("gitconfig", ""))
        self.srv = copy_template("team_remote", self.build, self.path("srv.git"))
        self.url = self.file_url(self.srv)
        self.remote = self.remote_at("mine", author="Kim")

    def build(self, dest):
        work = self.path("build")
        self.run_git(None, "init", "-q", "--bare", "--template=", dest)
        self.run_git(None, "init", "-q", "--template=", work)
        self.write("build/app.py", "print(1)\n")
        self.write("build/.claudentity/rules.md", "- Ask first\n")
        self.commit_all(work, "one")
        self.write("build/app.py", "print(2)\n")
        self.commit_all(work, "two")
        self.run_git(work, "push", "-q", dest, "HEAD:refs/heads/main")
        self.run_git(dest, "symbolic-ref", "HEAD", "refs/heads/main")
        self.run_git(dest, "config", "uploadpack.allowFilter", "true")

    def file_url(self, path):
        return "file://" + ("" if path.startswith("/") else "/") + path.replace("\\", "/")

    def remote_at(self, name, url=None, author="Kim"):
        return teamgit.Remote(os.path.join(self.home, "team", name, "git"), url or self.url, author)

    def run_git(self, cwd, *args):
        return subprocess.check_output(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false"]
                                       + list(args), cwd=cwd, stderr=subprocess.DEVNULL).decode("utf-8").strip()

    def commit_all(self, work, message):
        self.run_git(work, "add", "-A")
        self.run_git(work, "commit", "-q", "-m", message)

    def bare(self, *args):
        return self.run_git(self.srv, *args)

    def config(self, text):
        self.write("gitconfig", text)

    def server_hook(self, name, text):
        os.chmod(self.write("srv.git/hooks/" + name, "#!/bin/sh\n" + text), 0o755)

    def fact(self, text="- a\n", parent=None, remote=None):
        return (remote or self.remote).commit({"memory.md": text.encode("utf-8")}, parent, False, "claudentity: sync [skip ci]")


class TestRemote(GitBase):
    def test_the_facts_branch_shares_no_history_with_the_code(self):
        c = self.remote.commit({"memory.md": b"- a\n"}, None, False, "claudentity: sync [skip ci]")
        self.remote.push(c, "claudentity")
        self.assertEqual(self.bare("rev-list", "--count", "claudentity"), "1")
        self.assertEqual(self.bare("ls-tree", "-r", "--name-only", "claudentity"), "memory.md")

    def test_a_second_writer_is_rejected_not_overwritten(self):
        other = self.remote_at("other", author="Lee")
        first = self.fact("- a\n")
        self.remote.push(first, "claudentity")
        with self.assertRaises(teamgit.Rejected):  # the branch came to be in between
            other.push(self.fact("- b\n", remote=other), "claudentity")
        self.assertEqual(self.bare("rev-parse", "claudentity"), first)
        self.remote.fetch()
        other.fetch()
        second = self.fact("- a\n- c\n", first)
        self.remote.push(second, "claudentity")
        mine = self.fact("- a\n- b\n", first, other)
        with self.assertRaises(teamgit.Rejected):  # the other's commit is not known here
            other.push(mine, "claudentity")
        other.fetch()
        with self.assertRaises(teamgit.Rejected):  # and here it is
            other.push(mine, "claudentity")
        self.assertEqual(self.bare("rev-parse", "claudentity"), second)
        other.push(self.fact("- a\n- b\n- c\n", other.facts_commit(), other), "claudentity")
        self.assertEqual(self.bare("rev-list", "--count", "claudentity"), "3")

    def test_a_lost_ref_lock_is_rejected(self):
        self.write("srv.git/refs/heads/claudentity.lock", "")
        with self.assertRaises(teamgit.Rejected):
            self.remote.push(self.fact(), "claudentity")

    def test_a_branch_name_in_the_way_is_not_somebody_first(self):
        self.bare("branch", "claudentity/old", "main")
        with self.assertRaises(teamgit.TeamError) as e:
            self.remote.push(self.fact(), "claudentity")
        self.assertIs(type(e.exception), teamgit.TeamError)

    def test_a_rule_commit_changes_one_file_of_the_default_branch(self):
        # a server without --filter too, and one that filters but gives no single object later (protocol 0)
        for allowed, protocol in (("true", "2"), ("false", "2"), ("true", "0")):
            self.bare("config", "uploadpack.allowFilter", allowed)
            self.config("[protocol]\n\tversion = %s\n" % protocol)
            branch = "rules-%s-%s" % (allowed, protocol)
            remote = self.remote_at(branch)
            remote.fetch()
            base = remote.default_commit()
            self.assertEqual(base, self.bare("rev-parse", "main"))
            c = remote.commit({".claudentity/rules.md": b"- Ask first\n- Never push\n"}, base, True, "claudentity: rules")
            missing = self.run_git(remote.path, "rev-list", "--objects", "--missing=print", base).count("?")
            self.assertEqual(missing, 2 if allowed == "true" else 0)  # no code came along
            self.assertEqual(self.run_git(remote.path, "rev-list", "--count", base), "1")  # one commit deep
            remote.push(c, branch)
            self.assertEqual(self.bare("diff", "--name-only", "main", branch), ".claudentity/rules.md")
            self.assertEqual(self.bare("rev-parse", branch + "^"), base)
            self.assertEqual(remote.read(base, ".claudentity/rules.md"), b"- Ask first\n")
            self.assertEqual(remote.read(base, "app.py"), b"print(2)\n")

    def test_a_server_that_gives_no_single_object(self):
        self.config("[protocol]\n\tversion = 0\n")
        self.remote.fetch()
        base = self.remote.default_commit()
        self.assertEqual(self.remote.read(base, ".claudentity/rules.md"), b"- Ask first\n")
        self.assertEqual(self.remote.default_commit(), base)
        work = self.path("work")
        self.run_git(None, "clone", "-q", self.url, work)
        self.write("work/.claudentity/rules.md", "- Two\n")
        self.commit_all(work, "three")
        self.run_git(work, "push", "-q", "origin", "HEAD:main")
        again = self.remote_at("mine")  # it is remembered: the next commit comes with its files
        again.fetch()
        os.rename(self.srv, self.path("away.git"))
        self.assertEqual(again.read(again.default_commit(), ".claudentity/rules.md"), b"- Two\n")

    def test_a_failed_download_of_the_files_keeps_the_default_commit(self):
        self.config("[protocol]\n\tversion = 0\n")
        self.remote.fetch()
        base = self.remote.default_commit()
        real = core.run_timed

        def run(argv, *a, **kw):
            if "fetch" in argv:
                raise OSError("no connection")
            return real(argv, *a, **kw)
        with mock.patch.object(core, "run_timed", run):
            with self.assertRaises(teamgit.TeamError):
                self.remote.read(base, "app.py")
        self.assertEqual(self.remote.default_commit(), base)
        self.assertEqual(self.remote.read(base, "app.py"), b"print(2)\n")

    def test_names_windows_cannot_have_do_not_stop_a_rule_commit(self):
        blob = self.bare("rev-parse", "main:app.py")
        tree = subprocess.run(["git", "mktree", "-z"], cwd=self.srv, check=True, stdout=subprocess.PIPE, input=(
            "100644 blob %s\taux.c\x00" % blob + "100644 blob %s\tend \x00" % blob).encode("ascii")).stdout.decode().strip()
        self.bare("update-ref", "refs/heads/main", self.bare("commit-tree", tree, "-m", "x"))
        self.remote.fetch()
        c = self.remote.commit({".claudentity/rules.md": b"- x\n"}, self.remote.default_commit(), True, "claudentity: rules")
        self.remote.push(c, "rules")
        self.assertEqual(self.bare("diff", "--name-only", "main", "rules"), ".claudentity/rules.md")

    def test_a_commit_adds_changes_and_deletes(self):
        one = self.remote.commit({"memory.md": b"- a\r\n", "pages/a.md": b"a", "pages/b.md": b"b"}, None, False, "x")
        two = self.remote.commit({"pages/a.md": None, "pages/none.md": None, "pages/c.md": b"c"}, one, True, "x")
        self.assertEqual(self.remote.names(two, "pages"), ["b.md", "c.md"])
        self.assertEqual(self.remote.read(two, "memory.md"), b"- a\r\n")
        three = self.remote.commit({"memory.md": b"", "pages": None}, two, False, "x")
        self.assertEqual((self.remote.names(three, ""), self.remote.names(three, "pages")), (["memory.md"], []))
        self.assertEqual(self.remote.read(three, "memory.md"), b"")

    def test_what_a_commit_refuses(self):
        for rel in ("/etc/x", "C:/x", "c:x", "../x", "a/../x", "a\\b", ".git/config", "a/.GIT/x", "", ".", "a//b", "a/",
                    "a\nb", "a\0b", u"\ud800", "pages/c:x", "a/.git ./x", "GIT~1/x"):
            with self.assertRaises(teamgit.TeamError, msg=repr(rel)):
                self.remote.commit({rel: b"x"}, None, False, "x")

    def test_push_takes_a_commit_only(self):
        main = self.bare("rev-parse", "main")
        for commit in ("", "+" + self.fact(), "HEAD", None):
            with self.assertRaises(teamgit.TeamError):
                self.remote.push(commit, "main")
        self.assertEqual(self.bare("rev-parse", "main"), main)

    def test_facts_come_whole_and_follow_the_remote(self):
        self.remote.fetch()
        self.assertIsNone(self.remote.facts_commit())
        other = self.remote_at("other")
        first = self.fact("- a\n", remote=other)
        second = self.fact("- b\n", first, other)
        other.push(second, "claudentity")
        self.remote.fetch()
        self.assertEqual(self.remote.facts_commit(), second)
        self.bare("update-ref", "refs/heads/claudentity", first)  # rewritten there
        self.remote.fetch()
        self.assertEqual(self.remote.facts_commit(), first)
        again = self.remote_at("again")
        again.fetch()
        os.rename(self.srv, self.path("away.git"))
        self.assertEqual(again.read(again.facts_commit(), "memory.md"), b"- a\n")  # no network needed
        os.rename(self.path("away.git"), self.srv)
        self.bare("update-ref", "-d", "refs/heads/claudentity")
        self.remote.fetch()
        self.assertIsNone(self.remote.facts_commit())

    def test_an_empty_repository(self):
        self.run_git(None, "init", "-q", "--bare", "--template=", self.path("empty.git"))
        remote = self.remote_at("empty", self.file_url(self.path("empty.git")))
        self.assertIsNone(remote.default_commit())
        remote.fetch()
        self.assertEqual((remote.facts_commit(), remote.default_commit()), (None, None))

    def test_the_facts_branch_is_no_default_branch(self):
        # a git service makes the first branch pushed the default one: what anybody pushes there must not be rules
        self.remote.fetch()
        self.remote.push(self.fact(), "claudentity")
        self.bare("symbolic-ref", "HEAD", "refs/heads/claudentity")
        self.remote.fetch()
        self.assertIsNone(self.remote.default_commit())
        self.assertIsNotNone(self.remote.facts_commit())

    def test_another_url_at_the_same_path(self):
        self.remote.push(self.fact(), "claudentity")
        self.remote.fetch()
        self.run_git(None, "init", "-q", "--bare", "--template=", self.path("empty.git"))
        moved = self.remote_at("mine", self.file_url(self.path("empty.git")))
        self.assertEqual((moved.facts_commit(), moved.default_commit()), (None, None))  # not the old repository's
        moved.fetch()
        self.assertEqual((moved.facts_commit(), moved.default_commit()), (None, None))

    def test_only_regular_files_are_read(self):
        blob = self.bare("rev-parse", "main:app.py")
        env = dict(os.environ, GIT_INDEX_FILE=self.path("index"))
        rows = [("120000", blob, "pages/link.md"), ("160000", self.bare("rev-parse", "main"), "pages/sub"),
                ("100644", blob, u"pages/한글 [x].md"), ("100755", blob, "pages/run.md"), ("100644", blob, "pages/deep/x.md"),
                ("120000", blob, "memory.md"), ("100644", blob, "pages/a\nb.md"),
                ("100644", blob, "pages/ok.md")]
        subprocess.run(["git", "-c", "core.protectNTFS=false", "update-index", "-z", "--index-info"], cwd=self.srv, env=env, check=True,
                       input="".join("%s %s\t%s\0" % r for r in rows).encode("utf-8"))
        tree = subprocess.check_output(["git", "write-tree"], cwd=self.srv, env=env).decode().strip()
        self.bare("update-ref", "refs/heads/claudentity", self.bare("commit-tree", tree, "-m", "x"))
        self.remote.fetch()
        c = self.remote.facts_commit()
        self.assertEqual(sorted(self.remote.names(c, "pages")), ["ok.md", "run.md", u"한글 [x].md"])
        self.assertEqual(self.remote.read(c, u"pages/한글 [x].md"), b"print(2)\n")
        for rel in ("pages/link.md", "pages/sub", "pages/sub/x", "pages", "memory.md", "none.md", "pages/*.md"):
            self.assertIsNone(self.remote.read(c, rel), rel)
        self.assertEqual(self.remote.names(c, "memory.md"), [])

    def test_names_that_lead_out_of_a_folder_are_not_there(self):
        blob = self.bare("rev-parse", "main:app.py")

        def tree(*rows):  # as a hand-made push may hold it: mktree checks no name
            return subprocess.run(["git", "mktree", "-z"], cwd=self.srv, check=True, stdout=subprocess.PIPE,
                                  input="".join("%s\x00" % r for r in rows).encode("ascii")).stdout.decode().strip()
        pages = tree(*("100644 blob %s\t%s" % (blob, n) for n in ("..\\..\\evil.md", "a\nb.md", "c:x.md", "ok.md")))
        self.bare("update-ref", "refs/heads/claudentity",
                  self.bare("commit-tree", tree("040000 tree %s\tpages" % pages), "-m", "x"))
        self.assertIn("evil.md", self.bare("ls-tree", "-r", "claudentity"))
        self.remote.fetch()
        self.assertEqual(self.remote.names(self.remote.facts_commit(), "pages"), ["ok.md"])

    def test_a_lock_a_killed_git_left(self):
        self.remote.fetch()
        lock = os.path.join(self.remote.path, "shallow.lock")
        for age, left in ((0, True), (3600, False)):
            with open(lock, "w"):
                pass
            os.utime(lock, (time.time() - age,) * 2)
            self.remote_at("mine").fetch()
            self.assertEqual(os.path.exists(lock), left)


class TestRemoteUser(GitBase):
    """The user's checkout, configuration and environment."""

    def author_of(self, commit):
        return self.run_git(self.remote.path, "log", "-1", "--format=%an|%ae|%cn|%ce", commit)

    def test_no_git_user_name(self):
        work = self.path("shop")
        self.run_git(None, "init", "-q", "--template=", work)
        self.assertEqual(teamgit.user_name(work), "unknown")
        self.assertEqual(teamgit.user_name(self.path("nowhere")), "unknown")
        mail = "noreply@claudentity.invalid"
        for author in (teamgit.user_name(work), "", None, "<>", " .,;", "\n"):
            self.assertEqual(self.author_of(self.fact(remote=self.remote_at("mine", author=author))),
                             "unknown|%s|unknown|%s" % (mail, mail))

    def test_the_git_user_name_signs_never_the_address(self):
        work = self.path("shop")
        self.run_git(None, "init", "-q", "--template=", work)
        self.config(u"[user]\n\tname = 김 <준> \"하\"\n\temail = kim@example.com\n")
        self.assertEqual(teamgit.user_name(work), u"김 준 하")
        self.run_git(work, "config", "user.name", "Kim at work")
        self.assertEqual(teamgit.user_name(work), "Kim at work")
        got = self.author_of(self.fact(remote=self.remote_at("mine", author=u"김\n<준>")))
        self.assertEqual(got, u"김 준|noreply@claudentity.invalid|김 준|noreply@claudentity.invalid")

    def checkout(self):
        work = self.path("shop")
        self.run_git(None, "clone", "-q", self.url, work)
        self.write("shop/new.py", "x\n")
        self.write("shop/app.py", "changed\n")
        self.run_git(work, "add", "app.py")
        return work

    def state(self, work):
        with open(os.path.join(work, ".git", "index"), "rb") as f:
            index = f.read()
        return [index] + [self.run_git(work, "--no-optional-locks", *a) for a in (
            ("rev-parse", "HEAD"), ("symbolic-ref", "HEAD"), ("status", "--porcelain"), ("for-each-ref",),
            ("config", "--local", "--list"))]

    def round_trip(self):
        self.remote.fetch()
        self.remote.push(self.fact(), "claudentity")
        c = self.remote.commit({".claudentity/rules.md": b"- x\n"}, self.remote.default_commit(), True, "claudentity: rules")
        self.remote.push(c, "claudentity-rules")
        self.remote.fetch()
        self.assertEqual(self.remote.read(self.remote.facts_commit(), "memory.md"), b"- a\n")
        self.assertEqual(self.remote.read(self.remote.default_commit(), "app.py"), b"print(2)\n")

    def test_the_checkout_is_untouched(self):
        work = self.checkout()
        before = self.state(work)
        back = os.getcwd()
        self.addCleanup(os.chdir, back)
        os.chdir(work)
        self.round_trip()
        os.chdir(back)
        self.assertEqual(self.state(work), before)

    def test_started_inside_a_git_hook(self):
        work = self.checkout()
        before = self.state(work)
        dot = os.path.join(work, ".git")
        hook = {"GIT_DIR": dot, "GIT_WORK_TREE": work, "GIT_INDEX_FILE": os.path.join(dot, "index"),
                "GIT_OBJECT_DIRECTORY": os.path.join(dot, "objects"), "GIT_COMMON_DIR": dot, "GIT_PREFIX": "src/",
                "GIT_QUARANTINE_PATH": dot, "GIT_NAMESPACE": "x", "GIT_AUTHOR_NAME": "Other",
                "GIT_AUTHOR_DATE": "2001-01-01T00:00:00Z", "GIT_CONFIG_PARAMETERS": "'user.name=Other'"}
        with mock.patch.dict(os.environ, hook):
            self.round_trip()
            self.assertEqual(teamgit.user_name(self.tmp), "unknown")
        self.assertEqual(self.state(work), before)
        self.assertTrue(self.bare("log", "-1", "--format=%an %ad", "claudentity").startswith("Kim "))
        self.assertNotIn("2001", self.bare("log", "-1", "--format=%ad", "claudentity"))

    def test_signing_and_hooks_of_the_user_do_not_run(self):
        ran = self.path("ran").replace("\\", "/")
        for name in ("pre-push", "reference-transaction", "post-index-change"):
            os.chmod(self.write("hooks/" + name, "#!/bin/sh\necho x >> '%s'\nexit 1\n" % ran), 0o755)
        self.config("[commit]\n\tgpgSign = true\n[push]\n\tgpgSign = true\n\tpushOption = x\n\tfollowTags = true\n"
                    "[gpg]\n\tprogram = no-such-program\n[core]\n\thooksPath = %s\n"
                    "[hook \"Mine.x\"]\n\tevent = pre-push\n\tevent = reference-transaction\n"
                    "\tcommand = echo x >> '%s'; exit 1\n" % (self.path("hooks").replace("\\", "/"), ran))
        # the server of a file:// URL reads the same configuration: as on another machine, it has none of these hooks
        self.bare("config", "core.hooksPath", "none")
        self.bare("config", "hook.Mine.x.enabled", "false")
        self.round_trip()
        self.assertFalse(os.path.exists(ran))

    def test_a_token_in_origin_is_stored_nowhere(self):
        work = self.checkout()
        self.run_git(work, "remote", "set-url", "origin", "https://kim:" + TOKEN + "@example.com/acme/shop.git")
        origin = self.run_git(work, "remote", "get-url", "origin")
        self.config("[url \"%s\"]\n\tinsteadOf = https://example.com/acme/shop.git\n" % self.url)
        self.remote = self.remote_at("tokened", origin)
        self.assertNotIn(TOKEN, self.remote.url)
        self.round_trip()
        for folder, _, names in os.walk(self.home):
            for n in names:
                with open(os.path.join(folder, n), "rb") as f:
                    self.assertNotIn(TOKEN.encode("ascii"), f.read(), n)

    def test_a_remote_of_the_users_configuration_gets_nothing(self):
        self.run_git(None, "init", "-q", "--bare", "--template=", self.path("theirs.git"))
        theirs = self.file_url(self.path("theirs.git"))
        self.config("".join("[remote \"%s\"]\n\turl = %s\n\tpushurl = %s\n" % (n, theirs, theirs)
                            for n in ("origin", "team", "claudentity")))
        self.round_trip()
        self.assertEqual(self.run_git(self.path("theirs.git"), "for-each-ref"), "")
        self.assertIn("claudentity", self.bare("for-each-ref"))

    def network_env(self):
        seen = []
        real = core.run_timed

        def run(argv, *a, **kw):
            if "ls-remote" in argv:
                seen.append(kw["env"])
            return real(argv, *a, **kw)
        with mock.patch.object(core, "run_timed", run):
            self.remote_at("mine").fetch()
        return seen[0]

    def test_git_never_asks(self):
        env = self.network_env()
        self.assertEqual((env["GIT_TERMINAL_PROMPT"], env["GCM_INTERACTIVE"], env["GIT_ALLOW_PROTOCOL"], env["LC_ALL"]),
                         ("0", "never", "https:ssh:file", "C"))
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])
        asked = self.path("asked").replace("\\", "/")
        script = self.write("ask.sh", "#!/bin/sh\necho x > '%s'\necho x\n" % asked).replace("\\", "/")
        os.chmod(script, 0o755)
        self.config("[core]\n\taskPass = %s\n" % script)
        with mock.patch.dict(os.environ, {"GIT_ASKPASS": script, "SSH_ASKPASS": script}):
            with self.assertRaises(teamgit.AuthError):
                self.remote_at("mine")._git(["credential", "fill"], b"protocol=https\nhost=example.invalid\n\n")
        self.assertFalse(os.path.exists(asked))

    def test_the_users_own_ssh_command_stays(self):
        for name in ("GIT_SSH_COMMAND", "GIT_SSH"):
            with mock.patch.dict(os.environ, {name: "my-ssh"}):
                env = self.network_env()
                self.assertEqual((env[name], env.get("GIT_SSH_COMMAND", "my-ssh")), ("my-ssh", "my-ssh"))
        self.config("[core]\n\tsshCommand = my-ssh\n")
        self.assertNotIn("GIT_SSH_COMMAND", self.network_env())


class TestRemoteErrors(GitBase):
    def ssh_says(self, text, code=255, wait=0):
        """The error of a fetch over ssh whose ssh program (a script: no host is contacted) prints `text`."""
        script = self.write("ssh.py", "import sys, time\nsys.stderr.write(%r)\nsys.stderr.flush()\ntime.sleep(%d)\n"
                            "sys.exit(%d)\n" % (text, wait, code))
        command = '"%s" "%s"' % (sys.executable.replace("\\", "/"), script.replace("\\", "/"))
        with mock.patch.dict(os.environ, {"GIT_SSH_COMMAND": command, "GIT_SSH_VARIANT": "ssh"}):
            with self.assertRaises(teamgit.TeamError) as e:
                self.remote_at("ssh", "ssh://git@example.invalid/acme/shop.git").fetch()
        return e.exception

    def test_refused_access_is_an_auth_error(self):
        for text in ("git@example.invalid: Permission denied (publickey).\n", "ERROR: Repository not found.\n",
                     "Host key verification failed.\n",
                     "remote: The project you were looking for could not be found or you don't have permission to view it.\n",
                     "remote: You are not allowed to push code to this project.\n", "remote: Unauthorized\n",
                     "fatal: repository x does not exist, or you do not have permission to access it\n",
                     "remote: The repository does not exist or you do not have permissions to view it.\n",
                     "fatal: could not read Username for 'https://example.invalid': terminal prompts disabled\n",
                     "fatal: Authentication failed for 'https://example.invalid/x/'\n",
                     "fatal: unable to access 'https://example.invalid/x/': The requested URL returned error: 403\n"):
            self.assertIsInstance(self.ssh_says(text), teamgit.AuthError, text)
        with self.assertRaises(teamgit.AuthError):
            self.remote_at("none", self.file_url(self.path("none.git"))).fetch()

    def test_no_connection_is_no_auth_error(self):
        for text in ("ssh: connect to host example.invalid port 22: Connection timed out\n",
                     "ssh: Could not resolve hostname example.invalid: Name or service not known\n"):
            e = self.ssh_says(text)
            self.assertIs(type(e), teamgit.TeamError)
            self.assertIn(text.strip(), str(e))

    def test_the_reason_in_an_error_is_what_the_line_has_room_for(self):
        behind = "fatal: Could not read from remote repository.\n\nPlease make sure you have the correct access rights\nand the repository exists.\n"
        url = "https://example.invalid/acme/shop.git"
        for text, want in (
                ("fatal: unable to access '%s/': Could not resolve host: example.invalid\n" % url, "Could not resolve host: example.invalid"),
                ("fatal: unable to access '%s/': The requested URL returned error: 403\n" % url, "The requested URL returned error: 403"),
                ("Warning: Permanently added 'example.invalid' (ED25519) to the list of known hosts.\r\n"
                 "git@example.invalid: Permission denied (publickey).\r\n" + behind, "git@example.invalid: Permission denied (publickey)."),
                ("ssh: connect to host example.invalid port 22: Connection timed out\n" + behind,
                 "ssh: connect to host example.invalid port 22: Connection timed out"),
                ("ERROR: Repository not found.\n" + behind, "Repository not found."),
                ("remote: \nremote: ========================\nremote: \nremote: ERROR: The project you were looking for could not be found.\n"
                 "remote: \n" + behind, "The project you were looking for could not be found."),
                ("fatal: Authentication failed for '%s/'\n" % url, "Authentication failed"),
                ("fatal: repository '%s/' not found\n" % url, "repository not found"),
                ("fatal: repository '%s/%s' not found\n" % (url, "a-long-name/" * 12), "repository not found"),
                ("fatal: could not read Username for '%s': terminal prompts disabled\n" % url, "could not read Username: terminal prompts disabled"),
                ("fatal: '/srv/git/%sshop.git' does not appear to be a git repository\n%s" % ("a folder/" * 8, behind),
                 "does not appear to be a git repository"),
                ("error: could not lock config file /home/u/%sconfig: File exists\n" % ("folder/" * 14), "could not lock config file ...: File exists"),
                ("fatal: Unable to create '/home/u/%sx.lock': File exists.\n" % ("folder/" * 14), "Unable to create: File exists."),
                ("remote: You don't have access to it, it's private.\n", "You don't have access to it, it's private."),
                (behind, "Could not read from remote repository.")):
            self.assertEqual(teamgit.reason(str(self.ssh_says(text))), want, text)
        # claudentity's own sentences stand as they are, cut at a word
        for own in ("git took longer than 60 s", "it did not say why"):
            self.assertEqual(teamgit.reason(own), own)
        self.assertEqual(teamgit.reason("git fetch failed: it did not say why"), "it did not say why")
        long = teamgit.reason("the remote refused the push (hook declined): " + "ask the owners " * 20)
        self.assertTrue(long.startswith("the remote refused the push (hook declined): ask") and long.endswith("..."), long)
        self.assertLessEqual(len(long), teamgit.REASON_CHARS)

    def test_a_time_limit(self):
        self.remote_at("ssh").fetch()  # the repository is made: the limit below is the network's
        real = core.run_timed

        def run(argv, timeout, **kw):
            return real(argv, 1 if "ls-remote" in argv else timeout, **kw)
        with mock.patch.object(core, "run_timed", run):
            e = self.ssh_says("", wait=30)
        self.assertIs(type(e), teamgit.TeamError)
        self.assertIn("60 s", str(e))

    def test_no_git(self):
        with mock.patch.object(core, "run_timed", side_effect=OSError("no git")):
            with self.assertRaises(teamgit.TeamError):
                self.remote.fetch()
            self.assertEqual(teamgit.user_name(self.tmp), "unknown")

    def test_an_error_holds_no_credential(self):
        for url in ("https://kim:%s@example.invalid/x", "https://%s@example.invalid/x", "https://kim:p@%s@example.invalid/x"):
            e = self.ssh_says("fatal: Authentication failed for '%s'\n" % (url % TOKEN))
            self.assertNotIn(TOKEN, str(e))
            self.assertIn("example.invalid/x", str(e))

    def test_a_push_refused_by_the_server(self):
        self.server_hook("pre-receive", "echo 'Unauthorized: You are not allowed to push code to this project' >&2\n"
                                        "echo 'Permission denied (protected branch): ask the owners' >&2\n"
                                        "echo 'see https://kim:%s@example.com/help' >&2\nexit 1\n" % TOKEN)
        with self.assertRaises(teamgit.TeamError) as e:
            self.remote.push(self.fact(), "claudentity")
        self.assertIs(type(e.exception), teamgit.TeamError)
        self.assertIn("ask the owners", str(e.exception))
        self.assertNotIn(TOKEN, str(e.exception))

    def test_a_failed_push_says_whether_it_is_certain_that_nothing_was_sent(self):
        commit, real = self.fact(), core.run_timed
        self.assertTrue(teamgit.Rejected("x").unsent)

        def says(out, err, stopped=False):
            def run(argv, *a, **kw):
                if "push" not in argv:
                    return real(argv, *a, **kw)
                done = subprocess.CompletedProcess(argv, 1, out.encode(), err.encode())
                done.timed_out = stopped
                return done
            with mock.patch.object(core, "run_timed", run), self.assertRaises(teamgit.TeamError) as e:
                self.remote.push(commit, "claudentity")
            return e.exception.unsent
        line = "!\t%s:refs/heads/claudentity\t[%%s] (%%s)\n" % commit
        for out, err, want in ((line % ("rejected", "fetch first"), "", True),
                               (line % ("remote rejected", "pre-receive hook declined"), "", True),
                               (line % ("remote rejected", "cannot lock ref"), "", True),
                               ("", "fatal: Authentication failed for 'https://example.com/x'", True),
                               (line % ("remote failure", "remote failed to report status"), "", False),
                               ("", "fatal: the remote end hung up unexpectedly", False),
                               ("", "fatal: unable to access: Could not resolve host: example.com", False)):
            self.assertIs(says(out, err), want, (out, err))
        self.assertIs(says("", "", stopped=True), False)

    def test_a_push_returns_what_the_remote_said(self):
        self.server_hook("post-receive", "echo 'Create a pull request:' >&2\necho '  https://example.com/pull/new/x' >&2\n")
        self.assertEqual(self.remote.push(self.fact(), "claudentity").split("\n"),
                         ["Create a pull request:", "https://example.com/pull/new/x"])


if __name__ == "__main__":
    unittest.main()
