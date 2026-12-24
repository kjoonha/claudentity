"""What a team's rules and soul are changed by: proposals, as pull requests."""
import os
import unittest
from unittest import mock

from testutil import read_text
from test_team_sync import GITHUB
from test_teamcmd import LINT, SHOP, Commands
import core
import curator
import learnbase
import team
import teamgit
import teamcmd
import wiki

PUSH, PULL = "Never push to main", "https://example.com/acme/shop/pull/7"


class TestRules(Commands):
    def setUp(self):
        Commands.setUp(self)
        self.joined(LINT)
        self.sync("a")

    def spoken(self, text, scope="team", cwd=None):
        """The curator files a rule the user spoke in a session in the project, and the sync after it runs."""
        cwd = cwd or self.code
        learnbase.use_lock()
        curator.apply_entry({"session": "s1", "identity": self.id("shop"), "meta": {"cwd": cwd, "cwds": [cwd], "said": "2026-12-19T10:00:00Z"},
                             "items": [{"target": "rules", "text": text, "scope": scope, "evidence": "user"}]})
        self.assertIsNone(team.sync("shop", cwd)["error"])

    def spoken_item(self, item, sync=True):
        """The curator files `item`, a rule the user spoke in the project; and the sync after it runs."""
        learnbase.use_lock()
        curator.apply_entry({"session": "s1", "identity": self.id("shop"), "meta": {"cwd": self.code, "cwds": [self.code],
                           "said": "2026-12-19T10:00:00Z"}, "items": [dict({"scope": "team", "evidence": "user"}, **item)]})
        if sync:
            self.assertIsNone(team.sync("shop", self.code)["error"])

    def state_of(self):
        return [(p["kind"], p["text"], p["state"]) for p in self.ask("team", "status")["shop"]["proposals"]]

    def proposed(self):
        """The branches of proposals at the remote."""
        rows = self.bare("for-each-ref", "--format=%(refname)", "refs/heads/claudentity-rules").split()
        return [r[len("refs/heads/"):] for r in rows if r[len("refs/heads/"):] != self.first]

    def founded(self, *lines, **kw):
        got = Commands.founded(self, *lines, **kw)
        self.first = got["proposed"]["branch"]
        return got

    def rules(self, who):
        """(own rules, team rules) at `who`."""
        self.use(who)
        return wiki.memory_entries(self.own, "rules"), wiki.memory_entries(self.wiki, "rules")

    def test_a_rule_holds_for_me_now_and_for_the_team_after_the_merge(self):
        self.gh(pr=PULL)
        self.spoken(PUSH)
        self.assertEqual(self.rules("a"), ([PUSH], ["Ask first"]))
        branch, = self.proposed()
        self.assertEqual(self.bare("show", branch + ":.claudentity/rules.md"), "- Ask first\n- " + PUSH)
        self.assertEqual(self.bare("rev-parse", branch + "~1"), self.bare("rev-parse", "main"))
        self.assertIn(PULL, read_text(learnbase.notice_path("s1")))
        self.assertEqual([(p["state"], p["url"]) for p in self.ask("team", "status")["shop"]["proposals"]], [("sent", PULL)])
        self.sync("b")
        self.assertNotIn(PUSH, core.memory_snapshot("shop"))
        self.use("a")
        self.spoken(PUSH)  # said again: not proposed again
        self.assertTrue(self.ask("rules", "add", PUSH, "--team")["proposed"]["already"])
        self.assertEqual(self.proposed(), [branch])
        self.merge(branch)
        self.sync("b")
        self.assertIn(PUSH, core.memory_snapshot("shop"))
        self.sync("a")
        self.assertEqual(self.rules("a"), ([], ["Ask first", PUSH]))
        self.assertEqual(core.memory_snapshot("shop").count(PUSH), 1)
        self.assertEqual(self.ask("team", "status")["shop"]["proposals"], [])

    def test_a_team_rule_i_unpin_holds_until_the_merge(self):
        self.assertEqual(self.cli("rules", "remove", "Ask first", "--identity", "shop"), 1)
        self.assertIn("--team", self.err)
        got = self.ask("rules", "remove", "Ask", "--team")
        self.assertEqual(got["rule"], "Ask first")
        self.assertIn("until", got["holds"])
        self.sync("a")
        self.assertIn("Ask first", core.memory_snapshot("shop"))
        self.assertEqual(self.bare("show", got["proposed"]["branch"] + ":.claudentity/rules.md"), "")
        self.merge(got["proposed"]["branch"])
        self.sync("a")
        self.assertNotIn("Ask first", core.memory_snapshot("shop"))
        self.assertEqual(self.ask("rules", "remove", "Ask", "--team", code=1)["rules"], [])

    def test_a_spoken_removal_or_change_of_a_team_rule_is_proposed(self):
        self.spoken_item({"target": "rules", "remove": "Ask first"})
        branch, = self.proposed()
        self.assertEqual(self.bare("show", branch + ":.claudentity/rules.md"), "")
        self.assertIn(branch, read_text(learnbase.notice_path("s1")))
        self.assertIn("Ask first", core.memory_snapshot("shop"))  # it holds until the merge
        self.spoken_item({"target": "rules", "text": "Ask twice", "replaces": "Ask first"})
        self.assertEqual(self.rules("a"), (["Ask twice"], ["Ask first"]))
        self.assertEqual(len(self.proposed()), 2)  # the removal is proposed once; the new rule beside it
        self.assertEqual(sorted(self.state_of()), [("add", "Ask twice", "sent"), ("remove", "Ask first", "sent")])
        self.merge(branch)
        self.sync("a")
        self.assertNotIn("Ask first", core.memory_snapshot("shop"))

    def test_with_auto_off_a_spoken_removal_waits_for_the_user(self):
        path = os.path.join(self.own, ".team")
        core.write_json_atomic(path, dict(core.read_json(path, {}), auto=False))
        self.spoken_item({"target": "rules", "remove": "Ask first"})
        self.spoken_item({"target": "rules", "remove": "Ask first"}, sync=False)
        self.assertEqual((self.proposed(), self.state_of()), ([], [("remove", "Ask first", "review")]))
        self.spoken_item({"target": "rules", "remove": "Ask"}, sync=False)  # in other words: still one
        self.ask("rules", "remove", "Ask first", "--team")
        self.assertEqual(len(self.proposed()), 1)

    def test_a_removal_from_another_folder_is_left_alone(self):
        learnbase.use_lock()
        curator.apply_entry({"session": "s1", "identity": self.id("shop"), "meta": {"cwd": self.tmp, "cwds": [self.tmp],
                           "said": "2026-12-19T10:00:00Z"}, "items": [{"target": "rules", "remove": "Ask first", "scope": "team",
                                                                        "evidence": "user"}]})
        self.sync("a")
        self.assertEqual((self.proposed(), self.state_of()), ([], []))

    def test_one_proposal_is_sent_once(self):
        real = teamgit.Remote.fetch

        def meanwhile(remote):  # another command sent it while this one waited for the lock
            real(remote)
            rows = teamcmd.proposals(self.id("shop"))
            if rows and rows[0]["state"] != "sent":
                teamcmd.keep(self.id("shop"), [dict(rows[0], state="sent", branch="claudentity-rules/0000aaaa")])
        with mock.patch.object(teamgit.Remote, "fetch", meanwhile):
            got = self.ask("rules", "add", PUSH, "--team")
        self.assertEqual(got["proposed"], {"branch": "claudentity-rules/0000aaaa", "url": None, "already": True})
        self.assertEqual(self.proposed(), [])

    def test_a_closed_proposal_is_proposed_again_when_asked(self):
        first = self.ask("rules", "add", PUSH, "--team")["proposed"]["branch"]
        self.bare("update-ref", "-d", "refs/heads/" + first)  # closed, not merged
        self.assertTrue(self.ask("rules", "add", PUSH, "--team")["proposed"]["already"])
        got = self.ask("rules", "add", PUSH, "--team", "--again")["proposed"]
        self.assertNotEqual(got["branch"], first)
        self.assertEqual(self.proposed(), [got["branch"]])

    def test_no_access_keeps_a_spoken_rule_waiting(self):
        real, told = teamgit.Remote.push, []

        def refused(remote, commit, branch):
            if branch.startswith("claudentity-rules/"):
                raise teamgit.AuthError("git push failed: Permission denied")
            return real(remote, commit, branch)
        with mock.patch.object(teamgit.Remote, "push", refused), mock.patch.object(learnbase, "tell", lambda s, t: told.append(t)):
            self.spoken(PUSH)
            self.sync("a")
        self.assertEqual(len(told), 1)
        self.assertEqual(self.state_of(), [("add", PUSH, "waiting")])
        self.sync("a")
        self.assertEqual(self.state_of(), [("add", PUSH, "sent")])

    def test_a_list_that_cannot_be_written_fails_no_sync(self):
        self.spoken_item({"target": "rules", "text": PUSH}, sync=False)
        with mock.patch.object(teamcmd, "keep", side_effect=wiki.WikiError("broken")):
            self.assertIsNone(team.sync("shop", self.code)["error"])

    def test_a_merged_soul_leaves_the_list_without_a_rules_file(self):
        branch = self.ask("identity", "soul", "shop", "--about", "the web shop")["proposed"]["branch"]
        self.merge(branch)
        self.push_main({".claudentity/rules.md": None, ".claudentity/team.json": None})
        self.sync("a")
        self.assertEqual((wiki.soul_about(self.own), self.state_of()), ("the web shop", []))

    def test_a_rule_with_a_secret_word_is_not_proposed(self):
        rule = "Read the deploy token from $DEPLOY_TOKEN only"
        self.spoken(rule)
        self.spoken("My own rule", scope="me")
        self.spoken("From another folder", cwd=self.tmp)
        self.assertEqual((self.proposed(), self.rules("a")[0]), ([], [rule, "My own rule", "From another folder"]))
        self.assertEqual([(h["text"], h["why"], h["rel"]) for h in self.ask("team", "held")["shop"]["held"]],
                         [(rule, "word", "rules.md"), ("From another folder", "folder", "rules.md")])
        got = self.ask("rules", "add", rule, "--team")  # the user read it and asks for it
        self.assertEqual(self.proposed(), [got["proposed"]["branch"]])
        refs = self.refs()
        self.assertIn("GitHub", self.ask("rules", "add", "Use " + GITHUB, "--team", code=1)["error"])
        self.assertEqual(self.refs(), refs)

    def test_with_auto_off_a_rule_waits_for_the_user(self):
        path = os.path.join(self.own, ".team")
        core.write_json_atomic(path, dict(core.read_json(path, {}), auto=False))
        self.spoken(PUSH)
        self.assertEqual((self.proposed(), self.rules("a")[0]), ([], [PUSH]))
        self.assertEqual([(h["text"], h["why"]) for h in self.ask("team", "held")["shop"]["held"]], [(PUSH, "review")])
        self.ask("rules", "add", PUSH, "--team")
        self.assertEqual(len(self.proposed()), 1)

    def test_no_gh_gives_the_link_the_host_printed(self):
        link = "https://example.com/acme/shop/pull/new/x"
        self.server_hook("post-receive", "echo 'Create a pull request by visiting:'\necho 'https://evil.example.org/x'\n"
                         "echo '  %s'\n" % link)
        real = teamcmd.shutil.which
        with mock.patch.object(teamcmd.shutil, "which", lambda name, *a, **kw: None if name == "gh" else real(name, *a, **kw)):
            self.assertEqual(self.ask("rules", "add", PUSH, "--team")["proposed"]["url"], link)
        self.assertEqual(self.ask("rules", "add", "Another rule", "--team")["proposed"]["url"], link)  # gh is there, not logged in
        os.remove(self.path("srv.git/hooks/post-receive"))
        got = self.ask("rules", "add", "A third rule", "--team")["proposed"]
        self.assertIsNone(got["url"])
        self.assertIn(got["branch"], self.proposed())
        for said in ("https://example.com.evil.org/x", "http://example.com/x", "see https://example.com/x", "https://kim@example.com/x"):
            self.assertIsNone(teamcmd.link_in(said, SHOP), said)
        self.assertEqual(teamcmd.link_in(" https://example.com/x ", "git@example.com:acme/shop.git"), "https://example.com/x")

    def test_no_rule_text_in_branch_message_or_pr(self):
        self.gh(pr=PULL)
        got = self.ask("rules", "add", PUSH, "--team")
        self.assertEqual(got["proposed"]["url"], PULL)
        branch, = self.proposed()
        said = [branch, self.bare("log", "-1", "--format=%s%b", branch)]
        call = [c for c in self.gh_calls() if c["args"][:2] == ["pr", "create"]][-1]
        self.assertEqual((call["prompts_off"], call["args"][call["args"].index("--repo") + 1]), ("1", "example.com/acme/shop"))
        said += call["args"]
        for text in said:
            self.assertNotIn("push to main", text)
            self.assertNotIn("@", text)

    def test_one_line_changes_whatever_else_is_there(self):
        self.push_main({".claudentity/rules.md": "# Ours\r\n\r\nSome words\r\n- Ask first\r\n- Two  spaces \r\n- Last"})
        self.sync("a")
        got = self.ask("rules", "add", PUSH, "--team")
        self.assertEqual(self.bare("cat-file", "-s", got["proposed"]["branch"] + ":.claudentity/rules.md"),
                         str(len("# Ours\r\n\r\nSome words\r\n- Ask first\r\n- Two  spaces \r\n- Last\r\n- %s\r\n" % PUSH)))
        for data, rule, left in ((b"- a\r\n- b \r\n- c", "b", b"- a\r\n- c"), (b"- a\n", "x", b"- a\n"), (b"# - a\n- a\n", "a", b"# - a\n")):
            self.assertEqual(teamcmd.without_rule(rule)(data), left)
        self.assertEqual(teamcmd.with_rule("a")(b"- a\n"), b"- a\n")

    def test_a_push_nobody_answered_is_looked_up_not_repeated(self):
        real = teamgit.Remote.push

        def lost(remote, commit, branch):
            real(remote, commit, branch)
            raise teamgit.TeamError("the connection was lost")
        with mock.patch.object(teamgit.Remote, "push", lost):
            got = self.ask("rules", "add", PUSH, "--team", code=1)
        self.assertIn("not proposed yet", got["error"])
        self.assertEqual(got["rule"], PUSH)
        self.sync("a")
        self.assertEqual(len(self.proposed()), 1)
        self.assertEqual(self.ask("team", "status")["shop"]["proposals"][0]["state"], "sent")

    def test_a_refused_proposal_is_not_tried_at_every_sync(self):
        self.server_hook("pre-receive", "while read a b ref; do case $ref in *rules*) echo no >&2; exit 1;; esac; done\n")
        self.spoken(PUSH)
        self.assertEqual(self.ask("team", "status")["shop"]["proposals"][0]["state"], "refused")
        self.assertIn("holds for you", read_text(learnbase.notice_path("s1")))
        with mock.patch.object(teamcmd, "send_row", side_effect=AssertionError("tried again")):
            self.sync("a")
        os.remove(self.path("srv.git/hooks/pre-receive"))
        self.ask("rules", "add", PUSH, "--team")
        self.assertEqual(len(self.proposed()), 1)

    def test_the_soul_of_a_team_is_proposed(self):
        got = self.ask("identity", "soul", "shop", "--about", "the web shop and its worker")
        self.assertEqual(wiki.soul_about(self.own), "the shop code")
        branch = got["proposed"]["branch"]
        self.assertEqual(self.bare("show", branch + ":.claudentity/soul.md"), "# shop\n\nthe web shop and its worker")
        self.merge(branch)
        self.sync("a")
        self.assertEqual(wiki.soul_about(self.own), "the web shop and its worker")
        self.assertEqual(self.ask("team", "status")["shop"]["proposals"], [])
        self.assertTrue(self.ask("identity", "soul", "shop", "--about", "the web shop and its worker")["already"])

    def test_a_proposal_is_a_branch_and_one_with_a_secret_is_not_sent(self):
        def send(text):
            remote = teamcmd.at(self.id("shop"), core.team_link("shop")["url"], self.code)
            remote.fetch()
            return teamcmd.send(remote, {".claudentity/rules.md": text}, "A title")
        got = send(b"- One\n")
        self.assertEqual(sorted(got), ["branch", "url"])
        self.assertEqual(self.bare("show", got["branch"] + ":.claudentity/rules.md"), "- One")
        with self.assertRaises(teamcmd.Stop):
            send(b"- %s\n" % GITHUB.encode("ascii"))


if __name__ == "__main__":
    unittest.main()
