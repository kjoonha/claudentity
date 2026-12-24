"""The team commands for single facts: share and restore."""
import json
import os
import unittest
from unittest import mock

from test_team_sync import GITHUB
from test_teamcmd import LINT, LUNCH, RELEASE, WORD, Commands
import core
import learnbase
import learnlog
import prov
import teamstate
import wiki

class TestShare(Commands):
    def setUp(self):
        Commands.setUp(self)
        self.founded(LINT)
        self.sync()

    def test_share_refuses_a_secret_and_takes_a_word_i_read(self):
        wiki._write(os.path.join(self.own, "memory.md"), "- %s\n- %s\n- It is %s\n" % (LUNCH, WORD, GITHUB))
        refs = self.refs()
        got = self.ask("share", "It is", code=1)
        self.assertIn("GitHub", got["error"])
        self.assertNotIn(GITHUB, self.out + self.err)
        self.assertEqual(self.refs(), refs)
        got = self.ask("share", "the deploy token is in $DEPLOY_TOKEN".replace("the", "The", 1))
        self.assertEqual(([s["text"] for s in got["shared"]], got["sent"]), ([WORD], True))
        self.assertEqual(self.there(), "- %s\n- %s" % (LINT, WORD))
        self.assertEqual(json.loads(self.there(".meta.json"))["lines"][prov.key("memory.md", WORD)]["by"], "Kim")
        self.assertNotIn(WORD, self.own_facts())
        self.sync(pushed=0, held=0)  # it stays approved

    def test_a_piece_of_text_never_lets_a_held_line_pass(self):
        self.know(WORD)
        got = self.ask("share", "deploy", code=1)
        self.assertEqual([(c["tag"], c["why"]) for c in got["candidates"]], [(self.tag(WORD), "word")])
        self.assertNotIn(self.tag(WORD), teamstate.approved_tags(self.id("shop")))
        self.assertEqual((self.there(), self.own_facts()), ("- " + LINT, [WORD]))
        self.ask("share", "--tags", self.tag(WORD))
        self.assertIn(WORD, self.there())

    def test_no_match_or_more_than_one_gives_the_candidates(self):
        self.know("The db port is 5433", "The web port is 8080", LUNCH)
        got = self.ask("share", "port is", code=1)
        self.assertEqual([c["tag"] for c in got["candidates"]], [self.tag("The db port is 5433"), self.tag("The web port is 8080")])
        got = self.ask("share", "the port of the web server", code=1)
        self.assertIn(self.tag("The web port is 8080"), [c["tag"] for c in got["candidates"]])
        self.assertIn("error", self.ask("share", "--tags", "00000000", code=1))
        self.assertIn("error", self.ask("share", code=1))
        self.assertEqual(self.there(), "- " + LINT)
        got = self.ask("share", "--tags", self.tag("The db port is 5433"), self.tag("The web port is 8080"))
        self.assertEqual((len(got["shared"]), self.own_facts()), (2, [LUNCH]))

    def test_what_has_to_go_with_it_is_listed_and_named(self):
        self.know(release=RELEASE)
        rel = "pages/release.md"
        got = self.ask("share", "Tell the team", code=1)
        self.assertEqual([a["text"] for a in got["also"]], ["release.md", "when: before a release"])
        self.assertTrue(all(a["tag"] and a["reason"] for a in got["also"]))
        self.assertIsNone(self.there("pages/release.md"))
        tags = [a["tag"] for a in got["also"]] + [self.tag("Tell the team", rel)]
        self.ask("share", "--tags", *tags)
        self.assertEqual(self.there(rel), "when: before a release\n- Tell the team")
        self.assertEqual(self.page("release.md", self.own), "when: before a release\n- Tag the commit with the version\n")
        self.ask("share", "Tag the commit")  # the page is the team's now: nothing more to name
        self.assertEqual(self.there(rel), "when: before a release\n- Tell the team\n- Tag the commit with the version")
        self.assertIsNone(self.page("release.md", self.own))

    def test_a_held_line_leaves_the_list(self):
        self.know(LUNCH)
        with core.locked():
            teamstate.hold(self.id("shop"), "memory.md", "- " + LUNCH, "review")
        self.ask("share", "--tags", self.ask("team", "held")["shop"]["held"][0]["tag"])
        self.assertEqual(self.ask("team", "held")["shop"]["held"], [])

    def test_a_push_that_fails_says_what_was_done(self):
        self.know(LUNCH)
        self.server_hook("pre-receive", "exit 1\n")
        got = self.ask("share", LUNCH, code=1)
        self.assertIs(got["sent"], False)
        self.assertIn("in the team's facts on this machine", got["error"])
        self.assertEqual((sorted(self.facts()), self.own_facts()), (sorted([LINT, LUNCH]), []))
        os.remove(self.path("srv.git/hooks/pre-receive"))
        self.sync(pushed=1)

    def test_stopped_before_the_own_line_goes_the_fact_is_in_both(self):
        self.know(LUNCH)
        with mock.patch("teamnotes.take_out", side_effect=OSError("the power went")):
            self.ask("share", LUNCH, code=1)
        self.assertEqual((self.own_facts(), sorted(self.facts())), ([LUNCH], sorted([LINT, LUNCH])))
        self.ask("share", LUNCH)
        self.assertEqual((self.own_facts(), self.there()), ([], "- %s\n- %s" % (LINT, LUNCH)))


class TestRestore(Commands):
    def test_restore_brings_back_what_another_forgot(self):
        self.joined(LINT, WORD)
        self.sync("a")
        record = json.loads(self.there(".meta.json"))["lines"][prov.key("memory.md", LINT)]
        self.use("b")
        self.assertEqual(self.cli("forget", LINT, "--identity", "shop"), 0, self.err)
        self.sync("b")
        self.sync("a")
        self.assertEqual(self.facts(), [WORD])
        got = self.ask("restore", "make lint")
        self.assertEqual((got["restored"], got["rel"], got["team"], got["already"], got["sent"]), (LINT, "memory.md", True, False, True))
        self.assertEqual(sorted(self.there().splitlines()), sorted(["- " + LINT, "- " + WORD]))
        self.assertEqual(json.loads(self.there("forgotten.json")), [])
        self.assertEqual(json.loads(self.there(".meta.json"))["lines"][prov.key("memory.md", LINT)], record)
        self.sync("b")
        self.assertEqual(sorted(self.facts()), sorted([LINT, WORD]))
        self.assertIn("error", self.ask("restore", "make lint", code=1))  # it is on the list no more

    def test_a_piece_of_text_restores_no_held_line(self):
        self.joined(LINT, WORD)
        self.assertEqual(self.cli("forget", WORD, "--identity", "shop"), 0, self.err)
        got = self.ask("restore", "deploy", code=1)
        self.assertEqual([(c["tag"], c["why"]) for c in got["candidates"]], [(self.tag(WORD), "word")])
        self.assertEqual(self.facts(), [LINT])
        self.ask("restore", WORD)
        self.assertEqual(sorted(self.facts()), sorted([LINT, WORD]))

    def test_a_dropped_text_cannot_be_restored(self):
        self.joined(LINT, WORD)
        self.use("b")
        self.assertEqual(self.cli("forget", WORD, "--identity", "shop"), 0, self.err)
        self.sync("b")
        self.sync("a")
        tag = self.tag(WORD)
        rows = json.loads(self.there("forgotten.json"))
        self.assertEqual([r["tag"] for r in rows], [tag])
        if rows[0]["text"] is None:
            self.assertIn("cannot be restored", self.ask("restore", tag, code=1)["error"])
        with core.locked():
            learnlog.set_forgotten([(learnbase.team_owner(self.id("shop")), dict(rows[0], text=None), True)])
        for said in (tag, WORD):
            self.assertIn("cannot be restored", self.ask("restore", said, code=1)["error"])
        self.assertEqual(self.facts(), [LINT])

    def test_the_own_list(self):
        self.know(LINT, release=RELEASE)
        records = wiki.load_meta(self.own)["lines"]
        for text in (LINT, "Tell the team"):
            self.assertEqual(self.cli("forget", text, "--identity", "shop"), 0, self.err)
        self.assertIn("2 forgotten facts", self.ask("restore", "e", code=1)["error"])
        self.assertEqual(self.ask("restore", LINT)["team"], False)
        self.assertEqual(self.ask("restore", "Tell the team")["rel"], "pages/release.md")
        self.assertEqual((self.own_facts(), self.page("release.md", self.own)), ([LINT], RELEASE))
        self.assertEqual(wiki.load_meta(self.own)["lines"][prov.key("memory.md", LINT)], records[prov.key("memory.md", LINT)])
        self.assertEqual(learnlog.forgotten(self.id("shop")), [])

    def test_a_line_that_is_there_is_not_doubled(self):
        self.know(LINT)
        with core.locked():
            learnlog.set_forgotten([(self.id("shop"), {"text": LINT, "tag": self.tag(LINT), "rel": "memory.md"}, True)])
        self.assertTrue(self.ask("restore", LINT)["already"])
        self.assertEqual((self.own_facts(), learnlog.forgotten(self.id("shop"))), ([LINT], []))


if __name__ == "__main__":
    unittest.main()
