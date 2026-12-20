"""Team identities: syncs that stop half way, by an end of the process or an error."""
import io
import os
import shutil
import unittest
from unittest import mock

from test_team_sync import TwoHomes
import core
import learn
import team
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
        self.stop_after(team, "_write_wiki")
        self.assertIn("Purged fact", self.facts())
        self.push_files(dict((k, v) for k, v in self.LEFT.items() if v), keep=False)
        self.settles()
        self.assertNotIn("Purged", self.everything())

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
        real = team.Remote.push

        def push(*a):
            real(*a)
            raise team.TeamError("git took longer than 60 s")
        with mock.patch.object(team.Remote, "push", push):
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
        real, seen = team.Remote.push, []

        def push(*a):
            if not seen:
                seen.append(1)
                between()
                self.use("b")
                if stop:
                    with self.assertRaises(team.Rejected):
                        real(*a)
                    raise Stop()
            return real(*a)
        with mock.patch.object(team.Remote, "push", push):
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
        with mock.patch.object(team.Remote, "push", side_effect=team.TeamError("no connection")):
            self.sync(error="no connection")
        self.push_files({"memory.md": b"- Fact one\n- Lee's fact\n"})
        self.sync(held=0, pushed=1)
        self.assertEqual(self.there(), "- Fact one\n- Lee's fact\n- Fact two")


class TestInterrupted(TwoHomes):
    """Whatever step a sync stops after, the next one ends where an uninterrupted one would. One sync runs, and the home is
    copied after each of its steps: what a process that ends there leaves on disk. The remote needs no copy: the commit its
    branch is at says what it has."""

    # every function of a sync that writes or pushes; wiki._write: the files of the team's wiki one by one
    STEPS = [(team.Remote, "fetch"), (team, "_log_received"), (learn, "forget_links"), (team, "_to_own"), (team, "hold"),
             (wiki, "_write"), (team, "_write_wiki"), (team, "_write_base"), (team, "_apply_default"), (team.Remote, "commit"),
             (team.Remote, "push"), (team, "_write_level")]

    def test_a_stop_after_any_step(self):
        fact = "Old fact"
        self.teach(fact, "Kept fact")
        self.teach("when: x\n- one\n- two", page="x.md")
        self.sync("a")
        self.sync("b")
        tag = learn.fact_tag("memory.md", fact)
        self.teach("Lee's fact", "the staging PIN is 4821")
        self.reword("x.md", "two", "Lee's step")
        with core.locked():
            learn.write_journal(self.id("shop"), {"session": "s9", "journal": ["Used it [f:%s]" % tag, "Other work"]})
        self.use("a")
        self.assertEqual(self.cli("forget", fact, "--identity", "shop"), 0, self.err)
        self.teach("Kim's fact")
        self.reword("x.md", "two", "Kim's step")
        self.sync("a", pushed=3)
        # what the branch is after a purge of what a just shared
        other = self.remote_at("hand", author="Hand")
        other.push(other.commit({"memory.md": b"- Kept fact\n", "pages/x.md": b"when: x\n- one\n"}, None, False, "purge"), "spare")
        purged = self.bare("rev-parse", "spare")
        self.use("b")
        before = self.head()
        stops, ran = self.run_with_copies()
        self.assertEqual(ran, {n for _, n in self.STEPS})
        self.settled("no stop")
        self.sync(pushed=0, pulled=0, held=0)
        for n, (name, home, head) in enumerate(stops):
            where, sent = (n, name), head != before
            self.start(self.copy(home, home + "-same"), head)
            self.sync()
            self.settled(where)
            self.start(home, purged)
            self.sync()
            self.assertEqual(self.page("x.md"), "when: x\n- one\n", where)
            facts, own = self.facts(), wiki.memory_entries(self.own)
            there = self.there().splitlines()
            self.assertEqual(there, ["- " + e for e in facts], where)
            self.assertEqual([e for e in facts if e != "Lee's fact"], ["Kept fact"], where)
            self.assertIn("the staging PIN is 4821", own, where)
            if sent:
                self.assertNotIn("Lee's fact", facts, where)
            else:  # it may have been: either it goes again, or the user is asked
                self.assertEqual(("Lee's fact" in facts) + ("Lee's fact" in own), 1, where)
            self.assertNotIn("Kim's fact", [r["text"] for r in learn.live_learned(self.learned())], where)

    def run_with_copies(self):
        """Run a sync; ([(step, copy of the home, commit of the remote's branch)], one for each state that differs, the names
        of the steps that ran)."""
        stops, seen, ran = [], set(), set()

        def after(owner, name):
            real = getattr(owner, name)

            def call(*a, **kw):
                got = real(*a, **kw)
                if owner is wiki and not os.path.abspath(a[0]).startswith(os.path.abspath(self.wiki)):
                    return got
                ran.add(name)
                state = self.digest()
                if state not in seen:
                    seen.add(state)
                    stops.append((name, self.copy(self.home, self.path("stop%d" % len(stops))), self.head()))
                return got
            return mock.patch.object(owner, name, call)
        patches = [after(*step) for step in self.STEPS]
        for p in patches:
            p.start()
        try:
            self.sync()
        finally:
            for p in patches:
                p.stop()
        return stops, ran

    def head(self):
        return wiki.read_text(self.path("srv.git/refs/heads/claudentity")).strip()

    def digest(self):
        out = [self.head()]
        for root, folders, names in os.walk(self.home):
            if "locks" in folders:
                folders.remove("locks")
            for n in names:
                with io.open(os.path.join(root, n), "rb") as h:
                    out.append((os.path.join(root, n), h.read()))
        return hash(tuple(out))

    def copy(self, home, dest):
        def one(src, to):  # git never changes an object it has written
            return os.link(src, to) if "objects" in src.replace("\\", "/").split("/") else shutil.copy2(src, to)
        return shutil.copytree(home, dest, ignore=shutil.ignore_patterns("locks"), copy_function=one)

    def start(self, home, head):
        self.home = self.homes["b"] = home
        self.use("b")
        self.write("srv.git/refs/heads/claudentity", head + "\n")

    def settled(self, where):
        self.assertEqual(self.facts(), ["Kept fact", "Kim's fact", "Lee's fact"], where)
        self.assertEqual(self.there(), "- Kept fact\n- Kim's fact\n- Lee's fact", where)
        self.assertEqual(self.page("x.md"), "when: x\n- one\n- Kim's step\n", where)
        self.assertEqual(self.page("x.md", self.own), "when: x\n- Lee's step\n", where)
        self.assertEqual(wiki.memory_entries(self.own), ["the staging PIN is 4821"], where)
        self.assertEqual(sorted(h["why"] for h in self.state("held.json")), ["conflict", "word"], where)
        self.assertEqual(len(self.received()), 6, where)  # the first sync's three, and these:
        self.assertEqual(sorted(self.received()[-3:]), ["Kim's fact", "page x.md: Kim's step (+1 lines)", "removed: Old fact"], where)
        journal = "".join(wiki.read_text(p) for p in learn.journal_files(self.id("shop")))
        self.assertNotIn("Used it", journal, where)
        self.assertIn("Other work", journal, where)


if __name__ == "__main__":
    unittest.main()
