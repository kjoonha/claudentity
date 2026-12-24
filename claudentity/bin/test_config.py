"""A config.json with a mistake in it: the user is told at once, and nothing is learned until it is fixed, as the folders
the user excluded and the daily cap may be in the part that cannot be read."""
import io
import json
import os
import time
import unittest
from unittest import mock

import basic
import core
import learnbase
from test_catchup import CatchUpBase
from test_learn import line

COMMA = u'{\n  "learn": {\n    "daily_usd": 2\n    "exclude": ["%s"]\n  }\n}\n'


class TestConfigProblem(CatchUpBase):
    def setUp(self):
        CatchUpBase.setUp(self)
        self.config_path = os.path.join(self.home, "config.json")
        self.client = self.path("client").replace("\\", "/")

    def put(self, text):
        with io.open(self.config_path, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def start(self, sid="s1", source="startup", **data):
        self.hook("session-start", sid, source=source, **data)
        return json.loads(self.out) if self.out.strip() else {}

    def line_of(self, sid="s1"):
        self.assertEqual(self.cli("learned", "--session", sid, "--json"), 0, self.err)
        return json.loads(self.out)

    def test_a_typing_error_is_told_at_session_start_and_in_the_line(self):
        self.put(COMMA % self.client)
        for source in ("startup", "resume", "clear"):
            said = self.start(source=source)["systemMessage"]
            for words in (self.config_path.replace("\\", "/"), "not valid JSON", "line 4 column 5", "learns nothing until"):
                self.assertIn(words, said)
        self.assertNotIn("systemMessage", self.start(source="compact"))  # the same session goes on
        self.assertEqual(self.cli("be", "shop", "--session", "s2"), 0, self.err)
        for sid in ("s1", "s1", "s2"):  # without an identity and with one, as long as it is so
            out = self.line_of(sid)
            self.assertIn("config.json", out["problem"])
            self.assertIn("line 4 column 5", out["problem"])
            self.assertIn(self.config_path.replace("\\", "/"), out["problem_detail"])
        self.config(exclude=[self.client])
        self.assertNotIn("systemMessage", self.start("s3"))
        self.assertNotIn("problem", self.line_of("s1"))

    def test_nothing_is_learned_until_it_is_fixed_and_an_excluded_folder_never_is(self):
        self.put(COMMA % self.client)
        for sid, cwd in (("client", self.client), ("other", self.path("other"))):
            path = self.left(sid, cwd=cwd, text="run the %s tests with SHOP_ENV=test" % sid)
            self.start(sid, cwd=cwd)
            for event in ("stop", "pre-compact", "session-end"):
                data = {"session_id": sid, "cwd": cwd, "transcript_path": path}
                with mock.patch("sys.stdin", io.StringIO(json.dumps(data))), mock.patch.object(basic, "spawn_extract") as spawn, \
                        mock.patch.object(basic, "grown_enough", lambda s: True):
                    self.assertEqual(self.cli("hook", event), 0, self.err)
                self.assertEqual(spawn.call_count, 0, event)
            self.assertEqual(self.cli("learn", "extract", "--session", sid), 0, self.err)  # one started before the mistake
        self.catch_up()
        self.assertEqual(self.calls(), [])
        self.assertEqual([self.read(s) for s in ("client", "other")], [False, False])  # not lost either
        self.config(exclude=[self.client])
        self.catch_up()
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("run the other tests", self.asked()[0])
        self.assertTrue(self.read("client"))  # excluded: never read, also not later

    def test_what_waits_in_the_queue_is_not_written(self):
        # its wiki_path is not known either: the default one may be another wiki
        os.makedirs(learnbase.queue_dir())
        entry = os.path.join(learnbase.queue_dir(), "20261224T000000-s1.json")
        core.write_json_atomic(entry, {"session": "s1", "identity": self.id("shop"), "items": [
            {"target": "memory", "text": "Run make lint before a commit"}]})
        self.put("{")
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)
        self.assertTrue(os.path.exists(entry))
        self.config()
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)
        self.assertIn("make lint", self.memory("shop"))

    def test_every_mistake_that_would_drop_a_setting_is_told(self):
        for text, words in (
                ("{", "not valid JSON"), ('{"learn": {},}', "not valid JSON"), ("[" * 100000, "nested too deep"),
                ("[]", "not a JSON object"), ('"x"', "not a JSON object"),
                (u'{"icons": "plain"}'.encode("utf-16"), "not UTF-8"), (b'{"x": "\xff"}', "not UTF-8"),
                ('{"learn": []}', "learn has to be"), ('{"learn": "off"}', "learn has to be"),
                ('{"learn": {"exclude": {"a": 1}}}', "learn.exclude has to be"), ('{"learn": {"exclude": ["/a", 5]}}', "learn.exclude has to be"),
                ('{"learn": {"daily_usd": "2 dollars"}}', "learn.daily_usd has to be"), ('{"learn": {"daily_usd": [2]}}', "learn.daily_usd has to be"),
                ('{"learn": {"daily_usd": NaN}}', "learn.daily_usd has to be"), ('{"learn": {"enabled": "false"}}', "learn.enabled has to be"),
                ('{"learn": {"min_chars": "many"}}', "learn.min_chars has to be"), ('{"learn": {"model": 5}}', "learn.model has to be"),
                ('{"learn": {"model": null}}', "learn.model has to be"), ('{"learn": {"exclude": false}}', "learn.exclude has to be"),
                # not taken for 0 or none: it would read, or pay for, what the user may have wanted to stop
                ('{"learn": {"enabled": 0}}', "learn.enabled has to be"), ('{"learn": {"enabled": ""}}', "learn.enabled has to be"),
                ('{"learn": false}', "learn has to be"), ('{"learn": {"every_kb": -1}}', "learn.every_kb has to be"),
                ('{"learn": {"every_kb": false}}', "learn.every_kb has to be"), ('{"learn": {"every_kb": ""}}', "learn.every_kb has to be"),
                ('{"learn": {"daily_usd": "-"}}', "learn.daily_usd has to be"), ('{"learn": {"daily_usd": true}}', "learn.daily_usd has to be"),
                ('{"learn": {"daily_usd": -2}}', "learn.daily_usd has to be"), ('{"wiki_path": 5}', "wiki_path has to be"),
                ('{"wiki_path": " "}', "wiki_path has to be")):
            self.put(text)
            out = self.start()
            self.assertIn(words, out.get("systemMessage") or "nothing", text[:60])
            self.assertIn("hookSpecificOutput", out)  # the session has claudentity all the same
            self.assertIn("config.json", learnbase.learning_off(self.tmp) or "", text[:60])

    def test_what_is_right_is_told_nothing_of(self):
        for text in (None, "{}", '{"learn": {}}', '{"learn": null}', '{"learn": {"exclude": "/a", "daily_usd": "2", "every_kb": 100.5}}',
                     '{"learn": {"exclude": null, "daily_usd": null, "enabled": null, "min_chars": null}}', u'\ufeff{"icons": "plain"}',
                     '{"learn": {"exclude": ["/a"], "daily_usd": 0.5, "enabled": true, "min_chars": 0, "model": "haiku"}, "new": 1}'):
            if text is None:
                self.assertFalse(os.path.exists(self.config_path))
            else:
                self.put(text)
            self.assertNotIn("systemMessage", self.start(), text)
            self.assertIsNone(learnbase.learning_off(self.tmp), text)
        self.assertEqual(learnbase.settings()["model"], "haiku")

    def aged(self, seconds):
        at = time.time() - seconds
        os.utime(self.config_path, (at, at))

    def test_a_file_blank_since_a_moment_is_waited_for_and_nothing_is_said(self):
        cwd, start = self.client, "SHOP_ENV=test"
        path = self.left("client", cwd=cwd, text="run the client tests with %s" % start)
        for text in ("", " \n", u"\ufeff"):
            for age in (0, 30, -30):  # -30: the clock of a home on another machine
                self.put(text)
                self.aged(age)
                self.assertNotIn("systemMessage", self.start("client", cwd=cwd), (text, age))
                self.assertNotIn("problem", self.line_of("client"))
                self.assertFalse(os.path.exists(os.path.join(self.home, "learn", "config-problem")))
                self.assertIn("blank", learnbase.learning_off(self.path("any")) or "", (text, age))
                self.assertFalse(learnbase.settings()["enabled"])
                for event in ("stop", "pre-compact", "session-end"):
                    data = {"session_id": "client", "cwd": cwd, "transcript_path": path}
                    with mock.patch("sys.stdin", io.StringIO(json.dumps(data))), mock.patch.object(basic, "spawn_extract") as spawn:
                        self.assertEqual(self.cli("hook", event), 0, self.err)
                    spawn.assert_not_called()
                    self.assertEqual(self.out.strip(), "")
        self.assertFalse(basic.read_session("client").get("offset"))  # nothing counts as read
        for action in (("pause",), ("exclude", self.client), ("status",)):  # what is being saved is not written over
            self.assertEqual(self.cli("learn", *action), 1)
            self.assertIn("try again in a minute", self.err)
        with io.open(self.config_path, "rb") as f:
            self.assertEqual(f.read(), u"\ufeff".encode("utf-8"))
        self.config(exclude=[self.client])
        self.assertIn("exclude", learnbase.learning_off(cwd))

    def test_a_blank_file_leaves_a_mistakes_mark_to_the_next_look(self):
        self.put("{")
        self.start()
        mark = os.path.join(self.home, "learn", "config-problem")
        self.assertTrue(os.path.exists(mark))
        self.put("")
        self.start()
        self.assertTrue(os.path.exists(mark))
        self.aged(120)
        self.start()
        self.assertFalse(os.path.exists(mark))

    def test_a_file_blank_for_longer_is_no_file(self):
        for text in ("", " \n\t\r\n", u"\ufeff", u"\ufeff\n"):
            self.put(text)
            self.aged(120)
            self.assertNotIn("systemMessage", self.start(), repr(text))
            self.assertIsNone(learnbase.learning_off(self.tmp), repr(text))
        self.assertEqual(self.cli("learn", "exclude", self.client), 0, self.err)
        self.assertTrue(learnbase.excluded(self.client))

    def test_the_ways_to_write_none_are_0_where_0_is_none(self):
        for value in ("null", "false", '""', '" "', "-1", "-1.0", '"-1"'):
            names = ("daily_usd", "first_kb", "min_chars", "journal_days")
            self.put('{"learn": {%s}}' % ", ".join('"%s": %s' % (n, value) for n in names))
            self.assertNotIn("systemMessage", self.start(), value)
            got = learnbase.settings()
            self.assertEqual([got[n] or 0 for n in names], [0, 0, 0, 0], value)
            self.assertIsNone(learnbase.over_budget())
            self.assertEqual(self.cli("learn", "status"), 0, self.err)

    def test_an_entry_of_exclude_that_is_empty_is_skipped_and_the_others_hold(self):
        self.put('{"learn": {"exclude": [null, "", "%s"]}}' % self.client)
        self.assertNotIn("systemMessage", self.start())
        self.assertIsNone(learnbase.learning_off(self.path("other")))
        self.assertTrue(learnbase.learning_off(self.client))

    def test_a_file_that_is_being_saved_is_looked_at_once_more(self):
        whole = '{"learn": {"exclude": ["%s"]}}' % self.client
        for half in ("", whole[:20]):
            self.put(half)
            core._looked_twice.clear()
            with mock.patch.object(core.time, "sleep", side_effect=lambda s: self.put(whole)) as slept:
                self.assertNotIn("systemMessage", self.start(cwd=self.client), half)
                self.assertTrue(learnbase.learning_off(self.client))
            self.assertEqual(slept.call_count, 1)
            self.assertLessEqual(slept.call_args[0][0], 0.1)

    def test_a_mistake_that_stays_is_waited_for_once(self):
        for text in ("{", ""):
            self.put(text)
            core._looked_twice.clear()
            with mock.patch.object(core.time, "sleep") as slept:
                self.start()
                self.line_of()
            self.assertEqual(slept.call_count, 1, repr(text))

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "needs a file its owner cannot read")
    def test_a_file_that_may_not_be_read_is_a_problem(self):
        self.config(exclude=[self.client])
        os.chmod(self.config_path, 0)
        self.assertIn("cannot be read", self.start()["systemMessage"])

    def test_a_link_to_nowhere_or_a_folder_is_no_missing_file(self):
        os.makedirs(self.config_path)
        self.assertIn("cannot be read", self.start()["systemMessage"])
        os.rmdir(self.config_path)
        try:
            os.symlink(self.path("gone"), self.config_path)
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        self.assertIn("cannot be read", self.start()["systemMessage"])

    def test_the_commands_name_it_and_change_nothing(self):
        for text, code in (("{", 1), ('{"learn": {"exclude": {"a": 1}}}', 0)):
            self.put(text)
            self.assertEqual(self.cli("learn", "status"), code)
            self.assertIn("config.json", self.err if code else json.loads(self.out)["config_error"])
            if not code:
                self.assertFalse(json.loads(self.out)["enabled"])
            for action in (("pause",), ("resume",), ("exclude", self.client)):
                self.assertEqual(self.cli("learn", *action), 1, action)
                self.assertIn("fix it by hand first", self.err)
            self.assertEqual(core.read_text(self.config_path), text)

    def test_a_session_without_an_identity_finds_the_mark_while_it_is_so(self):
        # the mod reads this file, so that such a session starts no Python when all is well
        mark = os.path.join(self.home, "learn", "config-problem")
        self.start()
        self.assertFalse(os.path.exists(mark))
        self.put("{")
        path = self.left("s1", identity=None)
        self.hook("stop", "s1", path)  # broken while the session runs
        self.assertTrue(os.path.exists(mark))
        self.config()
        self.line_of()  # the first to look after it is fixed takes it away
        self.assertFalse(os.path.exists(mark))
        self.put("{")
        self.start()
        self.assertTrue(os.path.exists(mark))
        self.config()
        self.start()
        self.assertFalse(os.path.exists(mark))


if __name__ == "__main__":
    unittest.main()
