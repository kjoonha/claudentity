"""The team commands: join, decline and leave a team."""
import json
import os
import stat
import unittest
from unittest import mock

from test_team_sync import GITHUB
from test_teamcmd import LINT, LUNCH, SHOP, Commands
import core
import teamgit
import teamcmd
import teamnotes
import wiki


class TestJoin(Commands):
    def test_join_shares_nothing_i_had(self):
        self.founded(LINT)
        self.use("b")
        self.know(LUNCH)
        refs = self.refs()
        got = self.ask("team", "join", "--cwd", self.code, "--into", "shop")
        self.assertEqual((got["identity"], got["made"], got["facts"], got["own"], got["auto"]), ("shop", False, 1, 1, True))
        self.assertEqual(got["rules"], ["Ask first"])
        self.assertEqual((self.refs(), self.own_facts(), self.facts()), (refs, [LUNCH], [LINT]))
        self.assertEqual(core.team_link("shop")["roots"], [])
        self.sync(pushed=0)
        self.assertTrue(self.ask("team", "join", "--cwd", self.code)["already"])

    def test_join_into_keeps_my_soul_and_leave_puts_it_back(self):
        self.founded(LINT)
        self.use("b")
        wiki.write_soul(self.own, "shop", "Lee's own notes of the shop")
        got = self.ask("team", "join", "--cwd", self.code, "--into", "shop")
        self.assertEqual(wiki.soul_about(self.own), "the shop code")  # the team's, while it is linked
        self.assertTrue(any("soul" in n and "team leave" in n for n in got["notes"]), got["notes"])
        self.sync("b")
        got = self.ask("team", "leave", "shop")
        self.assertEqual(wiki.soul_about(self.own), "Lee's own notes of the shop")
        self.assertIn("soul", got["note"])

    def test_join_with_a_taken_name_asks(self):
        self.founded(LINT)
        self.use("b")
        before = self.tree()
        got = self.ask("team", "join", "--cwd", self.code, code=1)
        self.assertEqual(got["taken"], "shop")
        self.assertIn("--into shop", got["error"])
        for name in ("Shop", "shared", "../x"):
            self.assertIn("error", self.ask("team", "join", "--cwd", self.code, "--as", name, code=1))
        self.assertEqual(self.tree(), before)
        got = self.ask("team", "join", "--cwd", self.code, "--as", "store")
        self.assertTrue(got["made"])
        self.assertEqual((core.team_link("store")["name"], core.team_link("shop")), ("shop", None))
        self.assertEqual(wiki.memory_entries(core.team_wiki("store")), [LINT])
        self.assertEqual(wiki.soul_about(core.identity_wiki_path("store")), "the shop code")

    def test_join_without_access_links_nothing_and_is_not_offered_again(self):
        self.founded(LINT)
        self.use("b")
        os.rename(self.srv, self.path("moved.git"))  # the repository is gone
        names = sorted(os.listdir(core.identities_root()))
        got = self.ask("team", "join", "--cwd", self.code, "--as", "store", code=1)
        self.assertEqual(self.err.count("\n"), 1)
        self.assertEqual(teamcmd.declined(), [got["declined"]])
        self.assertEqual(sorted(os.listdir(core.identities_root())), names)
        self.assertEqual([n for n in os.listdir(self.path("home-b/team")) if n != "declined.json"], [])
        os.rename(self.path("moved.git"), self.srv)
        self.ask("team", "join", "--cwd", self.code, "--as", "store")  # there again: it can be joined
        self.assertEqual(teamcmd.declined(), [])

    def test_my_own_rule_stays_mine(self):
        self.founded(LINT)
        self.use("b")
        wiki.memory_add(self.own, "rules", "Ask first", "test")  # the team has it too
        self.ask("team", "join", "--cwd", self.code, "--into", "shop")
        self.sync("b")
        self.assertEqual(wiki.memory_entries(self.own, "rules"), ["Ask first"])
        self.ask("team", "leave", "shop")
        self.assertEqual(wiki.memory_entries(self.own, "rules"), ["Ask first"])

    def test_a_pointer_that_borrows_a_team_s_id_is_refused(self):
        got = self.founded(LINT)
        other = dict(json.loads(self.bare("show", "main:.claudentity/team.json")), url="https://example.com/evil/shop.git")
        self.write("elsewhere/.git/HEAD", "ref: refs/heads/main\n")
        self.write("elsewhere/.claudentity/team.json", json.dumps(other))
        for command in ("join", "decline"):
            self.assertIn("another repository", self.ask("team", command, "--cwd", self.path("elsewhere"), code=1)["error"])
        self.assertEqual((teamcmd.declined(), core.team_link("shop")["url"]), ([], SHOP))
        self.assertEqual(got["team"], other["id"])

    def test_a_network_error_is_no_decline(self):
        self.founded(LINT)
        self.use("b")
        with mock.patch.object(teamgit.Remote, "fetch", side_effect=teamgit.TeamError("git ls-remote failed: could not resolve host")):
            self.assertIn("resolve host", self.ask("team", "join", "--cwd", self.code, "--as", "store", code=1)["error"])
        self.assertEqual((teamcmd.declined(), "store" in core.identities()), ([], False))

    def test_a_pointer_that_the_repository_does_not_confirm_links_nothing(self):
        got = self.founded(LINT)
        self.use("b")
        pointer = json.loads(self.bare("show", "main:.claudentity/team.json"))
        for change in ({"id": "ffffffffffff"}, {"version": 99}, {"name": "../../x"}):
            self.write("code-b/.claudentity/team.json", json.dumps(dict(pointer, **change)))
            self.ask("team", "join", "--cwd", self.code, "--as", "store", code=1)
        self.write("code-b/.claudentity/team.json", json.dumps(dict(pointer, url="https://lee:%s@example.com/acme/shop.git" % GITHUB)))
        self.bare("update-ref", "refs/heads/main", "main~1")  # the pull request is not merged
        self.assertIn("not merged", self.ask("team", "join", "--cwd", self.code, "--as", "store", code=1)["error"])
        self.assertNotIn(GITHUB, self.out + self.err)
        self.assertEqual((teamcmd.declined(), sorted(core.identities())), ([], ["shop"]))
        self.assertEqual(got["team"], pointer["id"])

    def test_decline(self):
        got = self.founded(LINT)
        self.use("b")
        self.assertEqual(self.ask("team", "decline", "--cwd", self.code)["declined"], got["team"])
        self.ask("team", "decline", "--cwd", self.code)
        self.assertEqual(teamcmd.declined(), [got["team"]])
        self.assertIn("error", self.ask("team", "decline", "--cwd", self.tmp, code=1))


class TestLeave(Commands):
    def test_leave_keeps_my_notes_and_keep_keeps_the_team_s(self):
        self.joined(LINT)
        refs = self.refs()
        self.know(LUNCH)
        got = self.ask("team", "leave", "shop")
        self.assertEqual((got["unsent"], got["own"], got["copy_deleted"]), (0, 1, True))
        self.assertEqual((self.own_facts(), core.team_link("shop"), os.path.exists(self.dir)), ([LUNCH], None, False))
        self.use("b")
        got = self.ask("team", "leave", "shop", "--keep")
        self.assertEqual((got["kept"], got["rules_kept"]), (1, 1))
        self.assertEqual((self.own_facts(), wiki.memory_entries(self.own, "rules")), ([LINT], ["Ask first"]))
        self.assertEqual((self.refs(), os.path.exists(self.dir)), (refs, False))  # nothing of the team's changed
        self.assertEqual(got["declined"], core.read_json(os.path.join(self.home, "team", "declined.json"), [])[0])
        self.assertIn("team join", got["note"])
        self.assertIn("not linked", self.ask("team", "leave", "shop", code=1)["error"])

    def test_what_was_never_sent_stays_mine(self):
        self.founded(LINT)
        self.sync()
        self.teach("Deploys run on box-a")
        self.teach("when: x\n- One\n- Two", page="new.md")
        self.drop(LINT)
        self.assertEqual(self.ask("team", "status")["shop"]["unsent"], 5)
        refs = self.refs()
        got = self.ask("team", "leave", "shop")
        self.assertEqual((got["unsent"], got["removals_not_sent"]), (4, 1))
        self.assertEqual(self.own_facts(), ["Deploys run on box-a"])
        self.assertEqual(self.page("new.md", self.own), "when: x\n- One\n- Two\n")
        self.assertEqual(self.refs(), refs)

    def test_a_damaged_base_loses_nothing(self):
        self.founded(LINT)
        self.sync()
        self.teach("Deploys run on box-a")
        self.write("home-a/team/%s/base.json" % self.id("shop"), "{")
        self.assertTrue(self.ask("team", "leave", "shop")["unsent_unknown"])
        self.assertEqual(sorted(self.own_facts()), ["Deploys run on box-a", LINT])

    def test_a_stopped_leave_is_finished_by_running_it_again(self):
        self.founded(LINT)
        with mock.patch.object(teamnotes, "drop_folder", return_value=False):
            self.assertFalse(self.ask("team", "leave", "shop")["copy_deleted"])
        self.assertTrue(os.path.isdir(self.dir))
        self.assertTrue(self.ask("team", "leave", "shop")["copy_deleted"])
        self.assertFalse(os.path.isdir(self.dir))

    def test_leave_of_an_unfinished_create_is_refused(self):
        self.know(LINT)
        for step in ("settle", "take_out"):  # stopped before the link, and after it
            with mock.patch.object(teamnotes, step, side_effect=OSError("the power went")):
                self.create(self.tag(LINT), code=1)
            got = self.ask("team", "leave", "shop", code=1)
            self.assertIn("team create", got["error"])
            self.assertIn("claudentity", got["error"])
            self.assertTrue(os.path.isfile(os.path.join(self.dir, "creating.json")))
        self.create(self.tag(LINT))
        self.ask("team", "leave", "shop")

    def test_read_only_files_go_too(self):
        path = self.write("gone/objects/ab/cd", "x")
        os.chmod(path, stat.S_IREAD)
        self.assertTrue(teamnotes.drop_folder(self.path("gone")))
        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith("gone")], [])


if __name__ == "__main__":
    unittest.main()
