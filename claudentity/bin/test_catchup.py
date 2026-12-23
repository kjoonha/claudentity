"""The catch-up: a session start learns what earlier sessions left unread (a closed terminal, a SessionEnd cut off)."""
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

import basic
import core
import learn
from test_learn import LearnBase, line

HOUR = 3600


def iso(at):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(at)) + ".000Z"


class CatchUpBase(LearnBase):
    def setUp(self):
        LearnBase.setUp(self)
        self.now = time.time()
        self.add_identity("shop", "the shop code")
        self.answer(None, {"target": "memory", "text": "Run the shop tests with SHOP_ENV=test"})

    def config(self, **learn_keys):
        with io.open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as f:
            json.dump({"learn": learn_keys}, f)

    def left(self, sid, hours=5, text="run the tests with SHOP_ENV=test", said=None, **fields):
        """Session `sid` that ended `hours` ago and whose transcript nobody read."""
        at = self.now - hours * HOUR
        path = self.write("transcripts/%s.jsonl" % sid, line("user", text, timestamp=iso(at if said is None else said)) + "\n")
        os.utime(path, (at, at))
        fields.setdefault("identity", self.id("shop"))
        basic.touch_session(sid, transcript=path, **fields)
        return path

    def catch_up(self, sid="new"):
        self.assertEqual(self.cli("learn", "catch-up", "--session", sid), 0, self.err)

    def read(self, sid):
        rec = basic.read_session(sid)
        return rec["offset"] == os.path.getsize(rec["transcript"])

    def asked(self):
        """The sessions' texts the model was asked about, in order."""
        return [c["stdin"].split("## Session")[-1] for c in self.calls()]


class TestCatchUp(CatchUpBase):
    def test_the_end_an_earlier_session_left_is_learned(self):
        self.left("old")
        self.catch_up()
        self.assertIn("SHOP_ENV=test", self.memory("shop"))
        self.assertTrue(self.read("old"))
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)  # once

    def test_only_the_part_nobody_read_is_read(self):
        path = self.left("old", text="ALREADY-READ")
        basic.touch_session("old", offset=os.path.getsize(path))
        with io.open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line("user", "THE-LAST-ROUND") + "\n")
        os.utime(path, (self.now - 5 * HOUR,) * 2)
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("THE-LAST-ROUND", self.asked()[0])
        self.assertNotIn("ALREADY-READ", self.asked()[0])

    def test_the_session_that_starts_or_was_resumed_is_left_to_its_own_hooks(self):
        self.left("new")
        self.left("new-agent-a1")
        self.catch_up("new")
        self.assertEqual(self.calls(), [])

    def test_a_session_at_work_is_left_alone(self):
        self.left("open", hours=0.1)
        self.catch_up()
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.read("open"))

    def test_nothing_from_long_before(self):
        self.left("old", hours=24 * 30)
        # its file was touched since (a copy, a restored backup, Claude Code's own title line): what it says is as old
        self.left("copied", hours=5, said=self.now - 30 * 24 * HOUR)
        self.catch_up()
        self.assertEqual(self.calls(), [])

    def test_many_old_sessions_are_no_burst_of_calls(self):
        for i in range(8):
            self.left("s%d" % i, hours=40 - i, text="work number-%d" % i)
        self.catch_up()
        self.catch_up()  # another start right after
        self.assertEqual(len(self.calls()), learn.CATCH_UP_CALLS)
        for i, text in enumerate(self.asked()):  # in the order they were said: the newer corrects the older
            self.assertIn("number-%d" % i, text)
        an_hour_later = [t - learn.CATCH_UP_EVERY for t in core.user_json(learn.catch_up_path())["calls"]]
        core.write_json_atomic(learn.catch_up_path(), {"calls": an_hour_later})
        self.catch_up()
        self.assertEqual(len(self.calls()), 2 * learn.CATCH_UP_CALLS)

    def test_a_tail_worth_nothing_costs_no_call_and_takes_no_ones_place(self):
        self.config(min_chars=150)
        for i in range(5):
            self.left("tiny%d" % i, hours=30, text="bye")
        self.left("real", hours=5, text="run the tests with SHOP_ENV=test " * 10)
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(self.read("real"))
        self.assertTrue(all(self.read("tiny%d" % i) for i in range(5)))

    def test_two_starts_at_once_read_it_once(self):
        self.left("old")
        real, inner = learn.run_model, []

        def model(prompt, session=None):
            fd = core._lock_fds.pop(core.lock_path("learn-catch-up"))  # the other process does not know this one's locks
            try:
                inner.append(self.cli("learn", "catch-up", "--session", "other"))
            finally:
                core._lock_fds[core.lock_path("learn-catch-up")] = fd
            return real(prompt, session)
        with mock.patch.object(learn, "run_model", model):
            self.catch_up()
        self.assertEqual((inner, len(self.calls())), ([0], 1))

    def test_a_session_whose_extraction_runs_is_not_read_twice(self):
        self.left("old")
        self.assertTrue(core.try_lock("learn-old"))
        try:
            self.catch_up()
        finally:
            core.unlock("learn-old")
        self.assertEqual(self.calls(), [])

    def test_a_deleted_transcript_and_a_removed_identity_stop_nothing(self):
        os.remove(self.left("deleted", hours=9))
        self.left("orphan", hours=8, identity="0123456789ab")
        basic.write_session("bare", {"identity": None})
        self.write("home/sessions/broken.json", "{")
        self.left("old", hours=5)
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(self.read("old"))

    def test_a_subagents_end_is_learned_too(self):
        self.left("gone-agent-a1", agent=True)
        self.catch_up()
        self.assertIn("SHOP_ENV=test", self.memory("shop"))

    def test_the_daily_cap_holds_and_the_part_waits(self):
        self.config(daily_usd=1)
        learn.add_cost("x", 2)
        self.left("old")
        self.catch_up()
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.read("old"))
        self.assertFalse(os.path.exists(learn.notice_path("old")))  # nobody reads that session's line any more
        self.config(daily_usd=0)
        self.catch_up()
        self.assertTrue(self.read("old"))

    def test_a_part_that_keeps_failing_is_given_up(self):
        self.left("bad", hours=9)
        self.left("good", hours=5)
        self.say(result="no json")
        with mock.patch.object(learn, "CATCH_UP_EVERY", 0):
            self.catch_up()
            self.assertEqual(len(self.calls()), 1)  # what failed once most likely fails for the next too
            for _ in range(learn.CATCH_UP_TRIES - 1):
                self.catch_up()
            self.answer(None, {"target": "memory", "text": "Run the shop tests with SHOP_ENV=test"})
            self.catch_up()
            self.catch_up()
        self.assertFalse(self.read("bad"))
        self.assertTrue(self.read("good"))
        self.assertEqual(len(self.calls()), learn.CATCH_UP_TRIES + 1)

    def test_a_missing_claude_counts_as_no_try(self):
        self.left("old")
        with mock.patch.object(core, "run_timed", side_effect=FileNotFoundError(2, "gone")):
            for _ in range(5):
                self.catch_up()
        self.catch_up()
        self.assertTrue(self.read("old"))


class TestPaused(CatchUpBase):
    def test_what_was_said_while_learning_was_paused_is_never_read(self):
        self.left("before", hours=9, text="said BEFORE the pause")
        self.assertEqual(self.cli("learn", "pause"), 0, self.err)
        core.wiki._write(learn.paused_path(), iso(self.now - 7 * HOUR)[:19] + "Z")
        self.assertEqual(self.cli("learn", "pause"), 0, self.err)  # again: it began when it began
        self.left("old")
        self.catch_up()
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.cli("learn", "resume"), 0, self.err)
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("BEFORE", self.asked()[0])

    def test_a_folder_no_longer_excluded_does_not_give_up_its_old_sessions(self):
        secret = self.path("client")
        os.makedirs(secret)
        self.assertEqual(self.cli("learn", "exclude", secret), 0, self.err)
        self.left("old", cwd=secret)
        self.left("old-agent-a1", agent=True)
        self.left("other", hours=4, cwd=self.tmp)
        self.assertEqual(self.cli("learn", "exclude", secret, "--remove"), 0, self.err)
        self.assertEqual([self.read(s) for s in ("old", "old-agent-a1", "other")], [True, True, False])

    def test_an_excluded_folders_session_is_not_read(self):
        secret = self.path("client")
        os.makedirs(secret)
        self.left("old", cwd=secret)
        self.assertEqual(self.cli("learn", "exclude", secret), 0, self.err)
        self.catch_up()
        self.assertEqual(self.calls(), [])

    def test_a_turn_while_paused_counts_as_read(self):
        # `enabled` written by hand: no `learn resume` runs that could mark it
        path = self.left("s1")
        self.config(enabled=False)
        self.hook("stop", "s1", path)
        self.config()
        self.assertTrue(self.read("s1"))

    def hook(self, event, sid, path=None, **data):
        data = dict({"session_id": sid, "cwd": self.tmp}, **data)
        if path:
            data["transcript_path"] = path
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(data))), mock.patch.object(basic, "spawn_extract"):
            self.assertEqual(self.cli("hook", event), 0, self.err)

    def test_a_session_start_starts_the_catch_up_apart(self):
        self.hook("session-start", "first", source="startup")
        self.assertEqual(self.caught_up, [])  # no other session is known
        self.left("old")
        self.hook("session-start", "second", source="startup")
        self.assertEqual(self.caught_up, ["second"])
        self.assertEqual(self.calls(), [])  # not in the hook
        self.hook("session-start", "second", source="compact")  # no new session
        self.config(enabled=False)
        self.hook("session-start", "third", source="startup")
        self.assertEqual(self.caught_up, ["second"])


class TestForgotten(CatchUpBase):
    FACT = "Run the shop tests with SHOP_ENV=test"

    def forget(self, text=FACT):
        w = core.wiki
        w.memory_add(core.identity_wiki_path("shop"), "memory", text, "user")
        self.assertEqual(self.cli("forget", text, "--identity", "shop"), 0, self.err)

    def test_what_was_forgotten_since_does_not_come_back(self):
        self.left("old")
        self.forget()
        tag = learn.fact_tag("memory.md", self.FACT)
        self.say(result=json.dumps({"items": [
            {"target": "memory", "text": self.FACT + ".", "tag": "n1"},
            {"target": "page", "page": "tests.md", "text": "when: tests\n- %s\n- Other line" % self.FACT},
            {"target": "memory", "text": "SHOP_ENV must be test for pytest", "unforgets": [tag], "tag": "n2"},
            {"target": "memory", "text": "Deploy with make ship"}],
            "journal": ["Left: the deploy", "Set the env [f:n1]", "Same again [f:n2]"]}))
        self.catch_up()
        self.left("old2", hours=4)
        self.say(result=json.dumps({"items": [], "journal": ["Left: the docs", "It was [f:%s]" % tag, self.FACT]}))
        self.catch_up()
        self.assertIn("make ship", self.memory("shop"))
        self.assertNotIn("SHOP_ENV", self.memory("shop"))
        page = core.read_text(core.wiki.page_path(core.identity_wiki_path("shop"), "tests.md"))
        self.assertNotIn("SHOP_ENV", page)
        journal = "".join(core.read_text(p) for p in learn.journal_files(self.id("shop")))
        self.assertIn("Left: the deploy", journal)
        self.assertIn("Left: the docs", journal)
        for gone in ("Set the env", "Same again", "It was", "SHOP_ENV"):
            self.assertNotIn(gone, journal)
        self.assertEqual([f["tag"] for f in learn.forgotten(self.id("shop"))], [tag])  # still forgotten
        self.assertIn("before the user forgot", self.calls()[0]["stdin"])

    def test_what_is_taught_again_after_the_forget_comes_back(self):
        self.forget()
        at = time.time() + 5
        path = self.write("t2.jsonl", line("user", "remember it again", timestamp=iso(at)) + "\n")
        basic.touch_session("s1", identity=self.id("shop"), transcript=path)
        self.assertEqual(self.extract("s1"), 0, self.err)
        self.assertIn("SHOP_ENV", self.memory("shop"))

    def test_a_rule_taken_out_since_does_not_come_back(self):
        self.left("old")
        self.assertEqual(self.cli("rules", "add", "Never push to main", "--identity", "shop"), 0, self.err)
        self.assertEqual(self.cli("rules", "remove", "push to main", "--identity", "shop"), 0, self.err)
        self.answer(None, {"target": "rules", "text": "Never push to main", "evidence": "user"})
        self.catch_up()
        self.assertEqual(core.wiki.memory_entries(core.identity_wiki_path("shop"), "rules"), [])
        self.assertEqual(self.cli("restore", "push to main", "--identity", "shop"), 0, self.err)
        self.assertEqual(core.wiki.memory_entries(core.identity_wiki_path("shop"), "rules"), ["Never push to main"])
        self.assertEqual(learn.forgotten(self.id("shop")), [])
        self.assertEqual(self.cli("rules", "remove", "push to main", "--identity", "shop"), 0, self.err)
        self.assertEqual(self.cli("rules", "add", "Never push to main", "--identity", "shop"), 0, self.err)
        self.assertEqual(learn.forgotten(self.id("shop")), [])  # the user's own word brings it back

    def test_a_line_a_late_read_session_took_out_is_forgotten_as_of_when_it_was_said(self):
        # said at -5 h that it is wrong, said at -3 h that it holds: the later word wins, though both are read now
        core.wiki.memory_add(core.identity_wiki_path("shop"), "memory", self.FACT, "user")
        self.left("wrong", hours=5)
        self.answer(None, {"target": "memory", "remove": self.FACT})
        self.catch_up()
        self.assertNotIn("SHOP_ENV", self.memory("shop"))
        self.left("holds", hours=3)
        self.answer(None, {"target": "memory", "text": self.FACT})
        self.catch_up()
        self.assertIn("SHOP_ENV", self.memory("shop"))

    def test_the_journal_says_when_it_was_done(self):
        self.left("old", hours=50)
        self.say(result=json.dumps({"items": [], "journal": ["Fixed the importer"]}))
        self.catch_up()
        (_, text, at), = learn.journal_entries(self.id("shop"))
        self.assertIn("importer", text)
        self.assertAlmostEqual(at, self.now - 50 * HOUR, delta=5)


class TestUsageLimit(CatchUpBase):
    """The account's usage limit is no failure of learning: no notice, nothing given up, the next try after the reset."""

    def limit(self, text=u"You've hit your 5-hour limit \u00b7 resets 3pm (Asia/Seoul)", **envelope):
        self.say(result=text, exit=1, envelope=dict({"is_error": True, "api_error": "usage_limit_reached"}, **envelope))

    def test_it_is_no_failure_and_the_part_waits_for_the_reset(self):
        path = self.left("s1")
        self.limit()
        self.extract("s1")
        self.assertEqual(len(self.calls()), 1)
        rec = basic.read_session("s1")
        self.assertEqual((rec["offset"], rec.get("failed_at")), (0, None))
        self.assertIsNone(learn.last_failure())
        self.bind("s2", identity="shop")
        self.assertEqual(self.cli("learned", "--session", "s2", "--json"), 0, self.err)
        self.assertNotIn("notice", json.loads(self.out))
        self.answer(None, {"target": "memory", "text": "Run the shop tests with SHOP_ENV=test"})
        self.assertEqual(self.extract("s1"), 0, self.err)  # before the reset: the model is not asked
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)
        self.assertFalse(self.read("s1"))
        until = core.user_json(learn.limit_path())["until"]
        with mock.patch.object(learn.time, "time", lambda: until + 1):
            self.assertEqual(self.extract("s1"), 0, self.err)
        self.assertEqual(basic.read_session("s1")["offset"], os.path.getsize(path))
        self.assertIn("SHOP_ENV", self.memory("shop"))

    def test_the_catch_up_gives_nothing_up_for_it(self):
        self.left("old")
        self.limit()
        for _ in range(learn.CATCH_UP_TRIES + 2):
            self.catch_up()
            os.remove(learn.limit_path())  # the reset
        self.answer(None, {"target": "memory", "text": "Run the shop tests with SHOP_ENV=test"})
        self.catch_up()
        self.assertTrue(self.read("old"))

    def test_a_limit_told_in_words_alone_or_with_exit_0_is_one_too(self):
        for text, kw in ((u"You've hit your weekly limit \u00b7 resets Dec 27, 9am", {"api_error": None}),
                         ("Claude usage limit reached", {"api_error": None})):
            self.limit(text, **kw)
            with self.assertRaises(learn.LimitReached):
                learn.run_model("hi")
        self.say(result="x", envelope={"is_error": True, "api_error": "usage_limit_reached"})
        with self.assertRaises(learn.LimitReached):
            learn.run_model("hi")
        self.say(result="Not logged in", exit=1, envelope={"is_error": True})
        with self.assertRaises(RuntimeError) as e:
            learn.run_model("hi")
        self.assertNotIsInstance(e.exception, learn.LimitReached)

    def test_when_the_limit_ends(self):
        now = time.mktime((2026, 12, 23, 13, 3, 0, 0, 0, -1))

        def at(*when):
            return time.mktime(when + (0, 0, 0, -1))
        hour = now + learn.LIMIT_AGAIN
        for text, want in (("resets 3pm (Asia/Seoul)", at(2026, 12, 23, 15, 0)), ("resets 3:30pm", at(2026, 12, 23, 15, 30)),
                           ("resets Dec 27, 9am", at(2026, 12, 27, 9, 0)), ("resets Dec 27 at 12am", at(2026, 12, 27, 0, 0)),
                           ("resets Jan 2, 9am", hour),  # farther than any limit
                           ("resets 1pm", hour),  # a moment ago, not tomorrow
                           ("resets 25pm", hour), ("resets Feb 31, 9am", hour), ("no time at all", hour)):
            self.assertEqual(learn.limit_end(text, now), want, text)
        self.assertEqual(learn.limit_end("resets Jan 2, 9am", at(2026, 12, 30, 9, 0)), at(2027, 1, 2, 9, 0))


if __name__ == "__main__":
    unittest.main()
