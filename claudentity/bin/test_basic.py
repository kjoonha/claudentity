"""`claudentity be`, the session records, and the SessionStart hook."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from testutil import Base
import basic
import core


class BasicBase(Base):
    def setUp(self):
        Base.setUp(self)
        os.environ.pop("CLAUDENTITY_LEARNER", None)

    def add_identity(self, name, about):
        self.assertEqual(self.cli("identity", "add", name, "--about", about), 0, self.err)

    def id(self, name):
        return core.identities()[name]

    def two_identities(self):
        self.add_identity("backend", "the API and its database")
        self.add_identity("design", "the web UI")


class TestBasic(BasicBase):
    def test_identity_list_shows_memory_and_learned(self):
        self.add_identity("backend", "the API")
        with io.open(os.path.join(core.identity_wiki_path("backend"), "memory.md"), "w", encoding="utf-8") as f:
            f.write(u"- one\n- two\n")
        with io.open(os.path.join(self.home, "learn", "learned.log"), "a", encoding="utf-8") if os.path.isdir(
                os.path.join(self.home, "learn")) else self.learned_log() as f:
            for t in "abcd":
                f.write(json.dumps({"identity": self.id("backend"), "text": t}) + "\n")
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        row = json.loads(self.out)[0]
        self.assertEqual((row["name"], row["about"], row["memory_lines"]), ("backend", "the API", 2))
        self.assertEqual(row["learned"], ["b", "c", "d"])
        self.assertTrue(row["knows"])

    def test_two_writers_of_a_session_record_lose_neither_field(self):
        # the extractor writes `offset` while a hook or `be` writes another field of the same record
        basic.touch_session("s1", transcript="t.jsonl")
        real, went = basic.read_session, threading.Event()

        def slow(session):
            rec = real(session)
            if threading.current_thread() is not threading.main_thread():
                went.set()
                time.sleep(0.3)  # the other writer comes in between this read and its write
            return rec
        with mock.patch.object(basic, "read_session", slow):
            t = threading.Thread(target=basic.touch_session, args=("s1",), kwargs={"identity": "backend"})
            t.start()
            went.wait(5)
            basic.touch_session("s1", offset=42)
            t.join()
        rec = basic.read_session("s1")
        self.assertEqual((rec["identity"], rec["offset"]), ("backend", 42))

    def learned_log(self):
        import learnbase
        import learnlog
        os.makedirs(learnbase.learn_dir())
        return io.open(learnlog.learned_path(), "a", encoding="utf-8")

    def test_rename_moves_the_wiki_and_bound_sessions_keep_the_identity(self):
        self.add_identity("backend", "the API")
        ident = self.id("backend")
        with io.open(os.path.join(core.identity_wiki_path("backend"), "memory.md"), "w", encoding="utf-8") as f:
            f.write(u"- one\n")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        self.assertEqual(self.cli("be", "--none", "--session", "s2"), 0, self.err)
        self.assertEqual(self.cli("identity", "rename", "backend", "api"), 0, self.err)
        self.assertEqual(self.id("api"), ident)
        self.assertEqual(self.session("s1")["identity"], ident)  # the session record is not touched
        self.assertIn("working as the identity api", self.hook("s1"))
        self.assertIsNone(self.session("s2")["identity"])
        self.assertFalse(os.path.exists(core.identity_wiki_path("backend")))
        with io.open(os.path.join(core.identity_wiki_path("api"), "memory.md"), encoding="utf-8") as f:
            self.assertEqual(f.read(), u"- one\n")

    def session(self, sid):
        with io.open(os.path.join(self.home, "sessions", sid + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def hook(self, sid="s1", source="startup", **extra):
        data = dict({"session_id": sid, "transcript_path": "/t/%s.jsonl" % sid, "cwd": "/w", "source": source},
                    **extra)
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            code = self.cli("hook", "session-start")
        finally:
            sys.stdin = old
        self.assertEqual(code, 0, self.err)
        if not self.out.strip():
            return None
        out = json.loads(self.out)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        return out["additionalContext"]

    def test_a_rebind_without_a_transcript_logs_no_failure(self):
        # an old resumed session whose transcript Claude Code's cleanup took: nothing to extract, nothing wrong
        self.two_identities()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        basic.touch_session("s1", transcript=os.path.join(self.home, "gone.jsonl"))
        self.assertEqual(self.cli("be", "design", "--session", "s1"), 0, self.err)
        self.assertEqual(self.session("s1")["identity"], self.id("design"))
        self.assertFalse([e for e in core.read_feedback() if "identity switch" in e.get("text", "")])

    def test_a_hook_lists_the_identities_once(self):
        # every session runs these hooks (the prompt one before every prompt): the identities' folders are read once a run
        self.two_identities()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        reads = []
        real = core.identities
        core.identities = lambda *a, **k: reads.append(1) or real(*a, **k)
        self.addCleanup(setattr, core, "identities", real)
        self.assertIn("backend", self.hook())
        self.assertEqual(len(reads), 1)
        del reads[:]
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": "s1", "cwd": "/w"}))
        try:
            self.assertEqual(self.cli("hook", "prompt"), 0, self.err)
        finally:
            sys.stdin = old
        self.assertEqual(len(reads), 1)

    # ---- claudentity be

    def test_be_binds_and_prints_the_snapshot(self):
        self.two_identities()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        out = json.loads(self.out)
        self.assertEqual(out["identity"], "backend")
        self.assertIn("the API and its database", out["snapshot"])
        self.assertIn("do not edit the wiki files", out["note"])
        self.assertIn("be <identity> --subagent", out["note"])
        rec = self.session("s1")
        self.assertEqual(rec["identity"], self.id("backend"))
        for key in ("transcript", "offset", "started"):
            self.assertIn(key, rec)

    def test_be_rebinds_and_unbinds(self):
        self.two_identities()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        self.assertEqual(self.cli("be", "design", "--session", "s1"), 0)
        self.assertEqual(self.session("s1")["identity"], self.id("design"))
        self.assertEqual(self.cli("be", "--none", "--session", "s1"), 0, self.err)
        self.assertIsNone(self.session("s1")["identity"])

    def test_be_keeps_the_rest_of_the_record(self):
        self.two_identities()
        self.hook("s1")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        self.assertEqual(self.session("s1")["transcript"], "/t/s1.jsonl")

    def test_be_refuses_an_unknown_identity_with_the_roster(self):
        self.two_identities()
        self.assertEqual(self.cli("be", "nobody", "--session", "s1"), 1)
        self.assertIn("backend", self.err)
        self.assertIn("design", self.err)
        self.assertFalse(os.path.exists(os.path.join(self.home, "sessions", "s1.json")))

    def test_be_subagent_prints_the_preamble_and_binds_nothing(self):
        self.two_identities()
        self.assertEqual(self.cli("be", "design", "--subagent"), 0, self.err)
        out = json.loads(self.out)
        self.assertIn("the web UI", out["preamble"])
        self.assertIn("design", out["preamble"])
        self.assertIn("do not edit the wiki files", out["preamble"])
        self.assertEqual(basic.PREAMBLE_RE.search(out["preamble"]).group(1), self.id("design"))
        self.assertFalse(os.path.isdir(os.path.join(self.home, "sessions")))

    def test_be_needs_a_session_or_subagent(self):
        self.two_identities()
        self.assertEqual(self.cli("be", "backend"), 1)
        self.assertEqual(self.cli("be", "backend", "--session", "s1", "--subagent"), 1)
        self.assertEqual(self.cli("be", "--none"), 1)

    # ---- the SessionStart hook

    def test_unbound_session_gets_the_roster_and_the_instruction(self):
        self.two_identities()
        for source in ("startup", "resume", "clear", "compact"):
            text = self.hook("s-" + source, source)
            self.assertIn("- backend: the API and its database", text)
            self.assertIn("- design: the web UI", text)
            self.assertIn("be <identity> --session s-%s" % source, text)
            self.assertIn("work as an identity, bind it with", text)
            self.assertIn(os.path.join(core.plugin_root(), "bin").replace("\\", "/") + "/claudentity.py", text)
            self.assertIsNone(self.session("s-" + source)["identity"])
            self.assertEqual(self.session("s-" + source)["transcript"], "/t/s-%s.jsonl" % source)

    def test_bound_session_gets_the_snapshot_on_every_source(self):
        self.two_identities()
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        for source in ("startup", "resume", "clear", "compact"):
            text = self.hook("s1", source)
            self.assertIn("the API and its database", text)
            self.assertIn("- design: the web UI", text)  # the roster, for naming another identity
            self.assertIn("session id s1", text)
            self.assertIn("be <identity> --subagent", text)
            self.assertIn(os.path.join(core.plugin_root(), "bin").replace("\\", "/") + "/claudentity.py", text)
            self.assertNotIn("--session", text)
        self.assertEqual(self.session("s1")["identity"], self.id("backend"))

    def test_bound_session_sees_other_identities_page_indexes_to_read(self):
        self.two_identities()
        with io.open(os.path.join(core.identity_wiki_path("design"), "index.md"), "w", encoding="utf-8") as f:
            f.write(u"".join(u"- p%d.md: when %d\n" % (n, n) for n in range(15)))
        with io.open(os.path.join(core.identity_wiki_path("backend"), "index.md"), "w", encoding="utf-8") as f:
            f.write(u"- own.md: the bound identity's own page\n")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        text = self.hook("s1", "startup")
        self.assertIn("identity design: the web UI", text)
        self.assertIn("- p0.md: when 0", text)
        self.assertNotIn("- p14.md", text)  # capped
        self.assertIn("3 more: read", text)
        self.assertNotIn("identity backend: the API", text)  # its own wiki is in its snapshot
        self.assertIn("wiki read <page> --wiki <identity>", text)
        self.assertIn("which identity's page you read", text)

    def test_the_only_identity_has_no_other_wikis_to_read(self):
        self.add_identity("backend", "the API")
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0)
        self.assertNotIn("wiki read <page>", self.hook("s1", "startup"))

    def test_zero_identities_gets_the_session_id_and_what_to_do_with_remember_this(self):
        self.assertEqual(self.hook("s9"), "claudentity session id: s9\n\n" + basic.REMEMBER_NOTE)

    def test_remember_this_is_no_reason_to_write_a_file(self):
        # measured: with no word of it, 40 of 45 sessions asked to remember something wrote it into the project's CLAUDE.md
        self.assertIn("CLAUDE.md", basic.REMEMBER_NOTE)
        self.two_identities()
        self.assertEqual(self.hook("s1").count(basic.REMEMBER_NOTE), 1)  # not bound
        self.assertEqual(self.cli("be", "backend", "--session", "s2"), 0)
        self.assertEqual(self.hook("s2").count(basic.REMEMBER_NOTE), 1)  # bound
        for learn in ({"enabled": False}, {"exclude": ["/w"]}):  # nothing is learned: claudentity promises nothing
            self.config(**learn)
            for sid in ("s1", "s2"):
                self.assertNotIn(basic.REMEMBER_NOTE, self.hook(sid), learn)

    # ---- the user's habits, in a session with no identity

    HABIT, RULE = "Prefers no docstrings on small helpers", "Never push to main"

    def habits(self):
        shared = core.shared_wiki()
        with io.open(os.path.join(shared, "user.md"), "w", encoding="utf-8") as f:
            f.write(u"- %s\n" % self.HABIT)
        with io.open(os.path.join(shared, "rules.md"), "w", encoding="utf-8") as f:
            f.write(u"- %s\n" % self.RULE)
        with io.open(os.path.join(shared, "memory.md"), "w", encoding="utf-8") as f:
            f.write(u"- The build machine is slow\n")

    def config(self, **learn):
        core.write_json_atomic(os.path.join(self.home, "config.json"), {"learn": learn})

    def test_a_session_without_an_identity_gets_the_users_habits(self):
        # seen live: a correction kept in the shared user.md reached no session until an identity was made by hand
        self.habits()
        for identities in (0, 2):
            if identities:
                self.two_identities()
            for source in ("startup", "resume", "clear", "compact"):
                sid = "s%d%s" % (identities, source)
                text = self.hook(sid, source)
                self.assertIn(sid, text)
                self.assertEqual((text.count(self.HABIT), text.count(self.RULE)), (1, 1), text)
                self.assertNotIn("build machine", text)  # a fact is no habit: search finds it

    def test_habits_written_by_hand_without_a_bullet_are_shown_too(self):
        with io.open(os.path.join(core.shared_wiki(), "user.md"), "w", encoding="utf-8") as f:
            f.write(u"Answer in Korean\n\n")
        self.assertIn("Answer in Korean", self.hook("s1"))

    def test_no_habits_while_paused_or_in_an_excluded_folder(self):
        self.habits()
        for learn in ({"enabled": False}, {"exclude": ["/w"]}):
            self.config(**learn)
            self.assertEqual(self.hook("s1"), "claudentity session id: s1", learn)
        self.config(exclude=["/elsewhere"])
        self.assertIn(self.HABIT, self.hook("s1"))

    def test_a_habit_is_not_shown_twice_when_the_session_binds(self):
        self.habits()
        self.two_identities()
        self.hook("s1")
        with io.open(os.path.join(core.shared_wiki(), "user.md"), "a", encoding="utf-8") as f:
            f.write(u"- Wants short commit messages\n")  # learned after the start: new to the session
        self.assertEqual(self.cli("be", "backend", "--session", "s1"), 0, self.err)
        snap = json.loads(self.out)["snapshot"]
        self.assertNotIn(self.HABIT, snap)
        self.assertNotIn(self.RULE, snap)
        self.assertIn("Wants short commit messages", snap)
        self.assertIn("still hold", snap)
        self.assertIn("the API and its database", snap)
        self.assertEqual(self.cli("be", "design", "--session", "s1"), 0, self.err)  # and once more
        snap = json.loads(self.out)["snapshot"]
        self.assertNotIn("Wants short commit messages", snap)
        # a compaction takes the old context away: the start text has all of them again
        text = self.hook("s1", "compact")
        for habit in (self.HABIT, self.RULE, "Wants short commit messages"):
            self.assertEqual(text.count(habit), 1, habit)

    def test_binding_shows_the_habits_that_the_start_did_not(self):
        self.habits()
        self.two_identities()
        self.hook("s1")
        self.config(enabled=False)
        self.assertNotIn(self.HABIT, self.hook("s1", "compact"))
        for sid in ("s1", "never-started"):
            self.assertEqual(self.cli("be", "backend", "--session", sid), 0, self.err)
            snap = json.loads(self.out)["snapshot"]
            self.assertEqual((snap.count(self.HABIT), snap.count(self.RULE)), (1, 1), sid)
        self.assertEqual(self.cli("be", "backend", "--subagent"), 0, self.err)  # a context of its own
        self.assertIn(self.HABIT, json.loads(self.out)["preamble"])

    def test_the_learners_own_session_is_skipped(self):
        self.two_identities()
        os.environ["CLAUDENTITY_LEARNER"] = "1"
        self.assertIsNone(self.hook("s1"))
        del os.environ["CLAUDENTITY_LEARNER"]
        self.assertFalse(os.path.exists(os.path.join(self.home, "sessions", "s1.json")))

    def test_a_hook_never_breaks_a_session(self):
        self.two_identities()
        for raw in ("", "not json", "[]", '{"session_id": 5}'):
            old = sys.stdin
            sys.stdin = io.StringIO(raw)
            try:
                self.assertEqual(self.cli("hook", "session-start"), 0)
            finally:
                sys.stdin = old
            self.assertEqual(self.out.strip(), "")

    def test_a_home_claudentity_cannot_use_is_told_at_session_start(self):
        # seen live: CLAUDENTITY_HOME naming a file left every session without claudentity, and nothing said so
        blocker = self.path("not-a-folder")
        with io.open(blocker, "w") as f:
            f.write("x")
        os.environ["CLAUDENTITY_HOME"] = blocker
        with self.assertRaises(KeyError):
            self.hook("s1")
        said = json.loads(self.out)["systemMessage"]
        self.assertIn("claudentity is off in this session", said)
        self.assertIn("not-a-folder", said)


class TestSessionId(BasicBase):
    """A session's id is a name: a command given anything else reads and writes nothing."""
    PATHS = ("../package", "a/b", "/x", "C:x", "C:/x", "//host.invalid/share/x", "\\\\host.invalid\\share\\x", "..", ".x", "", "a b", "a\n",
             u"\ubc30\ud3ec", "co$de", "a:b")
    COMMANDS = (("be", "backend", "--session"), ("be", "--none", "--session"), ("learned", "--json", "--session"),
                ("learn", "extract", "--session"), ("learn", "catch-up", "--session"))

    def test_every_command_refuses_an_id_that_is_no_name_before_it_touches_a_file(self):
        self.two_identities()
        beside = os.path.join(self.home, "package.json")
        with io.open(beside, "w", encoding="utf-8") as f:
            f.write(u'{"name": "shop"}')
        for sid in self.PATHS + (os.path.join(self.home, "package").replace("\\", "/"),):
            for command in self.COMMANDS:
                with mock.patch.object(basic, "read_session") as read, mock.patch.object(basic, "write_session") as write:
                    self.assertEqual(self.cli(*(command + (sid,))), 1, (command, sid))
                self.assertEqual((read.call_count, write.call_count, self.out), (0, 0, ""), (command, sid))
        self.assertEqual(core.read_text(beside), '{"name": "shop"}')

    def test_what_claude_code_gives_is_one(self):
        self.two_identities()
        for sid in ("0a1b2c3d-4e5f-6789-abcd-ef0123456789", "s1", "_a.b-C", "7"):
            self.assertEqual(self.cli("be", "backend", "--session", sid), 0, self.err)
            self.assertEqual(self.cli("learned", "--session", sid, "--json"), 0, self.err)
            self.assertEqual(json.loads(self.out)["identity"], "backend")

    def test_an_identity_that_is_none_is_no_folder(self):
        self.two_identities()
        for name in ("../backend", "//host.invalid/share", "C:/x", "nobody", self.home):
            for command in (("learned", "--json"), ("why", "x"), ("recall", "x"), ("rules",)):
                with mock.patch.object(core.wiki, "read_text", side_effect=AssertionError("a file is read")):
                    self.assertEqual(self.cli(*(command + ("--identity", name))), 1, (command, name))
                self.assertIn("no identity", self.err)


class TestOwnPython(BasicBase):
    """The mod lets a program with a path run only when it is one that `python3` or `python` say they are: the one a session's
    start text names has to be among them, whatever Python claudentity runs with."""
    def asked(self, env):
        with io.open(os.path.join(core.plugin_root(), "hooks", "register.tsx"), encoding="utf-8") as f:
            say = re.search(r"const say = '(import sys[^']+)'", f.read()).group(1)
        out = []
        for name in ("python3", "python"):
            found = shutil.which(name, path=env["PATH"])
            if found:
                p = subprocess.run([found, "-I", "-c", say], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                out.append(p.stdout.decode("utf-8").strip().replace("\\", "/") if p.returncode == 0 else "")
        return [x for x in out if x]

    def named(self, env):
        sh = shutil.which("sh")
        p = subprocess.run([sh, os.path.join(core.plugin_root(), "bin", "claudentity").replace("\\", "/"), "hook", "session-start"], env=env,
                           input=b'{"session_id": "s1", "source": "startup"}', stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        text = json.loads(p.stdout.decode("utf-8"))["hookSpecificOutput"]["additionalContext"]
        return re.search(r'run `"([^"]+)" "[^"]+/bin/claudentity\.py" be <identity> --session s1`', text).group(1)

    def assert_found(self, env):
        # as the mod compares them (samePath): on Windows the case of a-z does not count, and `which` here says python3.EXE
        key = (lambda p: re.sub("[A-Z]", lambda m: m.group().lower(), p)) if os.name == "nt" else (lambda p: p)
        self.assertIn(key(self.named(env)), [key(p) for p in self.asked(env)])

    @unittest.skipUnless(shutil.which("sh"), "no sh")
    def test_the_python_the_start_text_names_is_one_the_mod_finds(self):
        self.two_identities()
        env = dict(os.environ, CLAUDENTITY_HOME=self.home)
        self.assert_found(env)
        venv = self.path(u"a venv \ud30c\uc774\uc36c")
        subprocess.check_call([sys.executable, "-m", "venv", "--without-pip", venv])
        env["PATH"] = os.path.join(venv, "Scripts" if os.name == "nt" else "bin") + os.pathsep + env["PATH"]
        self.assert_found(env)


if __name__ == "__main__":
    unittest.main()
