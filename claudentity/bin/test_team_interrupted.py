"""Team identities: a sync that ends after any of its steps, and the one after it."""
import io
import os
import shutil
import unittest
from unittest import mock

from test_team_sync import TwoHomes
import core
import journals
import learnlog
import prov
import team
import teamgit
import teamstate
import wiki


class TestInterrupted(TwoHomes):
    """Whatever step a sync stops after, the next one ends where an uninterrupted one would. One sync runs, and the home is
    copied after each of its steps: what a process that ends there leaves on disk. The remote needs no copy: the commit its
    branch is at says what it has."""

    # every function of a sync that writes or pushes; wiki._write: the files of the team's wiki one by one
    STEPS = [(teamgit.Remote, "fetch"), (team, "_log_received"), (learnlog, "forget_links"), (teamstate, "_to_own"), (teamstate, "hold"),
             (wiki, "_write"), (teamstate, "_write_wiki"), (teamstate, "_write_base"), (team, "_apply_default"), (teamgit.Remote, "commit"),
             (teamgit.Remote, "push"), (team, "_write_level")]

    def test_a_stop_after_any_step(self):
        fact = "Old fact"
        self.teach(fact, "Kept fact")
        self.teach("when: x\n- one\n- two", page="x.md")
        self.sync("a")
        self.sync("b")
        tag = prov.fact_tag("memory.md", fact)
        self.teach("Lee's fact", "the staging PIN is 4821")
        self.reword("x.md", "two", "Lee's step")
        with core.locked():
            journals.write_journal(self.id("shop"), {"session": "s9", "journal": ["Used it [f:%s]" % tag, "Other work"]})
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
            self.assertNotIn("Kim's fact", [r["text"] for r in learnlog.live_learned(self.learned())], where)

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
        journal = "".join(wiki.read_text(p) for p in journals.journal_files(self.id("shop")))
        self.assertNotIn("Used it", journal, where)
        self.assertIn("Other work", journal, where)


if __name__ == "__main__":
    unittest.main()
