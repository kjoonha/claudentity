"""Team identities: syncs that stop half way, by an end of the process or an error."""
import os
import unittest
from unittest import mock

from test_team_sync import TwoHomes
import team
import teamgit
import teamstate
import wiki


class Stop(BaseException):
    """The process ends here."""


class TestPushedBack(TwoHomes):
    """What others took out after a sync of mine stopped half way is no news of mine."""

    def stop_after(self, owner, name):
        real = getattr(owner, name)

        def call(*a, **kw):
            real(*a, **kw)
            raise Stop()
        with mock.patch.object(owner, name, call), self.assertRaises(Stop):
            team.sync("shop")

    def received_and_gone(self):
        """b has a first sync done; a then shares what is purged later."""
        self.teach("Kept fact")
        self.teach("when: x\n- Kept line", page="x.md")
        self.sync("a")
        self.sync("b")
        self.use("a")
        self.teach("Purged fact")
        self.teach("- Purged line", page="x.md")
        self.teach("when: z\n- Purged page", page="z.md")
        self.sync("a")
        self.use("b")
        self.teach("Lee's fact")

    LEFT = {"memory.md": b"- Kept fact\n", "pages/x.md": b"when: x\n- Kept line\n", ".meta.json": None, "pages/z.md": None}

    def settles(self):
        for who in "bab":
            self.sync(who, held=0)
            self.assertEqual((self.facts(), self.page("x.md"), wiki.pages(self.wiki)),
                             (["Kept fact", "Lee's fact"], "when: x\n- Kept line\n", ["x.md"]))
        self.assertEqual(self.there(), "- Kept fact\n- Lee's fact")

    def test_purged_after_a_stop(self):
        self.received_and_gone()
        self.stop_after(teamstate, "_write_wiki")
        self.assertIn("Purged fact", self.facts())
        self.push_files(dict((k, v) for k, v in self.LEFT.items() if v), keep=False)
        self.settles()
        self.assertNotIn("Purged", self.everything())

    def test_a_purged_line_i_had_moved_is_not_pushed_back(self):
        self.teach("when: x\n- a\n- P purged line\n- b\n- c", page="x.md")
        self.sync()
        self.push_files({"pages/x.md": b"when: x\n- a\n- b\n- c\n"}, keep=False)
        wiki._write(wiki.page_path(self.wiki, "x.md"), "when: x\n- a\n- b\n- P purged line\n- mine\n")
        self.sync(held=0, pushed=2)  # "mine", and "c" gone
        self.assertEqual(self.page("x.md"), "when: x\n- a\n- b\n- mine\n")
        self.assertNotIn("P purged", self.everything())
        self.sync(held=0, pushed=0, pulled=0)

    def test_a_code_block_stays_whole_between_two_machines(self):
        old, new = "```\ncd build\nmake\n```\n", "```\ncd build\nrm -rf *\n```\n"
        self.teach("when: x\n- a\n" + old, page="x.md")
        self.sync()
        self.push_files({"pages/x.md": ("when: x\n- a\n" + new).encode()})
        wiki._write(wiki.page_path(self.wiki, "x.md"), "when: x\n- mine\n- a\n")  # I took the block out, they edited it
        self.sync(held=0, pushed=1)
        self.assertEqual(self.page("x.md"), "when: x\n- mine\n- a\n" + new)
        self.sync(held=0, pushed=0, pulled=0)
        self.push_files({"pages/x.md": b"when: x\n- mine\n- a\n"}, keep=False)  # they took it out, I have a second one
        wiki._write(wiki.page_path(self.wiki, "x.md"), "when: x\n- mine\n- a\n" + new + old)
        self.sync(held=4, pushed=0)
        self.assertEqual(self.page("x.md"), "when: x\n- mine\n- a\n")
        self.assertEqual(self.page("x.md", self.own), "when: x\n" + old)
        self.assertEqual([(h["text"], h["why"]) for h in self.state("held.json")],  # a line that stands twice is there once
                         [(l, "conflict") for l in ("cd build", "make", "```")])
        self.assertNotIn("cd build", self.everything())
        self.sync(held=0, pushed=0, pulled=0)

    def test_removed_after_an_error(self):
        self.received_and_gone()
        real = wiki._write

        def write(path, text):  # the second page is open in another program
            if path.endswith("z.md"):
                raise PermissionError(13, "in use", path)
            real(path, text)
        with mock.patch.object(wiki, "_write", write):
            self.sync(error="in use")
        self.assertIn("Purged line", self.page("x.md"))
        with mock.patch.object(team, "_apply_default", side_effect=PermissionError(13, "in use")):
            self.sync(error="in use")
        self.assertIn("Purged fact", self.facts())
        self.push_files(self.LEFT)
        self.settles()

    def lost_answer(self):
        real = teamgit.Remote.push

        def push(*a):
            real(*a)
            raise teamgit.TeamError("git took longer than 60 s")
        with mock.patch.object(teamgit.Remote, "push", push):
            self.sync(error="60 s")

    def test_purged_after_a_push_whose_answer_was_lost(self):
        self.teach("Kept fact")
        self.sync()
        self.teach("Purged fact")
        self.lost_answer()
        self.assertIn("Purged fact", self.there())
        self.teach("New fact")
        self.push_files({"memory.md": b"- Kept fact\n"}, keep=False)
        self.sync(held=1, pushed=1)
        self.assertEqual(self.there(), "- Kept fact\n- New fact")
        self.assertNotIn("Purged", self.everything())
        self.assertEqual(self.facts(), ["Kept fact", "New fact"])
        self.assertEqual(wiki.memory_entries(self.own), ["Purged fact"])
        self.assertEqual([(h["text"], h["why"]) for h in self.state("held.json")], [("Purged fact", "review")])
        self.sync(held=0, pushed=0)

    def test_a_push_whose_answer_was_lost(self):
        self.teach("Fact one")
        self.sync("a")
        self.teach("Deploys run on box-a")
        self.lost_answer()
        self.drop("Deploys run on box-a")
        self.sync()
        self.assertEqual(self.facts(), ["Fact one"])  # what I removed since does not come back from my own push
        self.assertEqual(self.there(), "- Fact one")

    def race(self, between, stop=False):
        """b syncs, and `between` runs before its push, which is so rejected; with `stop` the process ends right there."""
        real, seen = teamgit.Remote.push, []

        def push(*a):
            if not seen:
                seen.append(1)
                between()
                self.use("b")
                if stop:
                    with self.assertRaises(teamgit.Rejected):
                        real(*a)
                    raise Stop()
            return real(*a)
        with mock.patch.object(teamgit.Remote, "push", push):
            if not stop:
                return self.sync("b", held=0)
            self.use("b")
            with self.assertRaises(Stop):
                team.sync("shop")

    def test_two_first_syncs_at_the_same_time_lose_nothing(self):
        self.use("a")
        self.teach("Kim's fact")
        self.teach("when: x\n- Kim's step", page="x.md")
        self.use("b")
        self.teach("Lee's fact")
        self.teach("when: x\n- Lee's step", page="x.md")
        got = self.race(lambda: self.sync("a", pushed=2))
        self.assertEqual((got["pushed"], got["pulled"]), (2, 2))
        for who in "ab":
            self.sync(who, held=0, pushed=0)
            self.assertEqual((self.facts(), self.page("x.md")),
                             (["Kim's fact", "Lee's fact"], "when: x\n- Kim's step\n- Lee's step\n"))

    def test_a_stop_right_after_a_rejected_push_loses_nothing(self):
        self.use("a")
        self.teach("Kim's fact")
        self.use("b")
        self.teach("Lee's fact")
        self.race(lambda: self.sync("a", pushed=1), stop=True)
        self.sync()  # what git answered is not on disk: the user is asked
        self.assertEqual((self.facts(), wiki.memory_entries(self.own)), (["Kim's fact"], ["Lee's fact"]))
        self.assertEqual([h["why"] for h in self.state("held.json")], ["review"])

    def test_a_first_push_the_server_refused(self):
        self.use("b")
        self.teach("Lee's fact")
        self.server_hook("pre-receive", "exit 1\n")
        self.sync(error="refused")
        self.assertNotIn("pending", self.state("base.json"))
        os.remove(self.path("srv.git/hooks/pre-receive"))
        self.use("a")
        self.teach("Kim's fact")
        self.sync("a", pushed=1)
        self.sync("b", pushed=1, held=0)
        self.assertEqual(self.there(), "- Kim's fact\n- Lee's fact")

    def test_a_rejected_push_on_a_branch_made_anew(self):
        self.received_and_gone()
        self.sync("b", pushed=1)
        self.teach("New fact")
        left = {"memory.md": b"- Kept fact\n- Lee's fact\n", "pages/x.md": b"when: x\n- Kept line\n"}
        self.assertEqual(self.race(lambda: self.push_files(left, keep=False))["pushed"], 1)
        for who in "bab":
            self.sync(who, held=0, pushed=0)
            self.assertEqual((self.facts(), wiki.pages(self.wiki)), (["Kept fact", "Lee's fact", "New fact"], ["x.md"]))
            self.assertEqual(self.page("x.md"), "when: x\n- Kept line\n")
        self.assertNotIn("Purged", self.everything())

    def test_a_push_that_did_not_arrive_goes_again(self):
        self.teach("Fact one")
        self.sync()
        self.teach("Fact two")
        with mock.patch.object(teamgit.Remote, "push", side_effect=teamgit.TeamError("no connection")):
            self.sync(error="no connection")
        self.push_files({"memory.md": b"- Fact one\n- Lee's fact\n"})
        self.sync(held=0, pushed=1)
        self.assertEqual(self.there(), "- Fact one\n- Lee's fact\n- Fact two")


if __name__ == "__main__":
    unittest.main()
