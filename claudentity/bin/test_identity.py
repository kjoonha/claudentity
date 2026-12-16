"""Identity ids: an identity is a folder under identities/ holding its id in `.id`; everything else is keyed by the id,
so a rename or a remove is one folder move. The migration from a home of state.json and names."""
import hashlib
import io
import json
import os
import re
import shutil
import sys
import threading
import time
from unittest import mock

import basic
import core
import identity
import learn
from test_learn import LearnBase, line


class IdBase(LearnBase):
    def id_of(self, name):
        return core.identities()[name]

    def learn_into(self, sid, *items, **extra):
        """Queue one extraction of session `sid` (its journal in `extra`) and run the curator."""
        os.makedirs(learn.queue_dir(), exist_ok=True)
        name = "%s-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), sid)
        with io.open(os.path.join(learn.queue_dir(), name), "w", encoding="utf-8") as f:
            json.dump(dict({"session": sid, "identity": None, "items": list(items)}, **extra), f)
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)

    def learned_texts(self, name):
        self.assertEqual(self.cli("learned", "--identity", name, "--json"), 0, self.err)
        return [r["text"] for r in json.loads(self.out)["lines"] if r.get("action") != "remove"]

    def recalled(self, *words, **kw):
        args = ["recall"] + list(words) + (["--identity", kw["identity"]] if kw.get("identity") else [])
        self.assertEqual(self.cli(*args), 0, self.err)
        return self.out

    def start_text(self, sid):
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps({"session_id": sid, "transcript_path": self.transcript, "source": "startup"}))
        try:
            self.assertEqual(self.cli("hook", "session-start"), 0, self.err)
        finally:
            sys.stdin = old
        return json.loads(self.out)["hookSpecificOutput"]["additionalContext"]


class TestIds(IdBase):
    def test_an_identity_keeps_its_id_in_its_folder_and_no_state_file(self):
        self.add_identity("backend", "the API")
        with io.open(os.path.join(core.identity_wiki_path("backend"), ".id"), encoding="utf-8") as f:
            ident = f.read().strip()
        self.assertRegex(ident, r"^[0-9a-f]{12}$")
        self.assertEqual(core.identities(), {"backend": ident})
        self.assertFalse(os.path.exists(os.path.join(self.home, "state.json")))
        self.bind("s1", identity=ident)
        self.assertEqual(self.cli("be", "backend", "--session", "s2"), 0, self.err)
        self.assertEqual(basic.read_session("s2")["identity"], ident)

    def test_a_folder_without_an_id_is_an_identity_and_gets_one(self):
        folder = core.identity_wiki_path("web")
        os.makedirs(folder)
        core.wiki.write_soul(folder, "web", "the web UI")
        os.makedirs(core.identity_wiki_path("Not_A_Name"))  # not an identity name: not an identity
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        self.assertEqual([(r["name"], r["about"]) for r in json.loads(self.out)], [("web", "the web UI")])
        self.assertTrue(os.path.isfile(os.path.join(folder, ".id")))
        self.assertEqual(self.id_of("web"), self.id_of("web"))  # written once

    def test_a_copied_folder_with_the_same_id_is_reported(self):
        self.add_identity("backend", "the API")
        shutil.copytree(core.identity_wiki_path("backend"), core.identity_wiki_path("backend-copy"))
        self.assertEqual(self.cli("identity", "list"), 1)
        self.assertIn("backend", self.err)
        self.assertIn("backend-copy", self.err)
        self.assertIn(".id", self.err)

    def test_learned_shows_the_name_and_a_removed_identity_as_removed(self):
        self.add_identity("backend", "the API")
        self.bind("s1", identity=self.id_of("backend"))
        self.learn_into("s1", {"target": "memory", "text": "Deploys go through staging"})
        self.assertEqual(self.cli("learned", "--session", "s1", "--json"), 0, self.err)
        self.assertEqual(json.loads(self.out)["identity"], "backend")
        self.assertEqual(self.cli("learned"), 0, self.err)
        self.assertIn("backend: Deploys go through staging", self.out)
        self.assertEqual(self.cli("identity", "remove", "backend"), 0, self.err)
        self.assertEqual(self.cli("learned"), 0, self.err)
        self.assertIn("(removed): Deploys go through staging", self.out)
        self.assertEqual(self.cli("learned", "--session", "s1", "--json"), 0, self.err)
        self.assertIsNone(json.loads(self.out)["identity"])  # bound to a removed identity: unbound


class TestIdsHold(IdBase):
    def test_a_duplicated_id_stops_identity_commands_and_holds_the_curator_while_sessions_go_on(self):
        self.add_identity("backend", "the API")
        self.add_identity("design", "the web UI")
        shutil.copytree(core.identity_wiki_path("backend"), core.identity_wiki_path("backend-copy"))
        self.assertEqual(self.cli("identity", "list"), 1)
        self.assertIn("backend-copy", self.err)
        self.assertEqual(sorted(core.identities()), ["design"])  # the rest keeps working
        self.bind("s1", identity="design")
        text = self.start_text("s1")
        self.assertIn("working as the identity design", text)
        said = [l for l in text.splitlines() if "backend-copy" in l]
        self.assertEqual(len(said), 1)
        self.assertIn("backend", said[0])
        self.learn_into("s1", {"target": "memory", "text": "Buttons are 44px high"})
        self.assertNotIn("Buttons are 44px high", self.memory("design"))  # held, not dropped
        self.assertEqual(len(os.listdir(learn.queue_dir())), 1)
        os.remove(os.path.join(core.identity_wiki_path("backend-copy"), ".id"))
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)
        self.assertIn("Buttons are 44px high", self.memory("design"))

    def test_recall_and_learned_say_when_two_folders_share_an_id(self):
        self.add_identity("backend", "the API")
        shutil.copytree(core.identity_wiki_path("backend"), core.identity_wiki_path("backend-copy"))
        for args in (["recall", "anything"], ["learned"]):
            self.cli(*args)
            said = [l for l in self.err.splitlines() if "backend-copy" in l]
            self.assertEqual(len(said), 1, (args, self.err))

    def test_two_processes_reading_a_new_folder_agree_on_its_id(self):
        folder = core.identity_wiki_path("web")
        os.makedirs(folder)
        got, errors = [], []

        def read():
            try:
                got.append(core.folder_id(folder))
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        threads = [threading.Thread(target=read) for _ in range(16)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(set(got)), 1)

    def test_a_new_id_is_random_even_while_state_json_is_there(self):
        os.makedirs(core.identity_wiki_path("web"))
        core.write_json_atomic(core.state_path(), {"identities": {"web": {}}})
        self.assertNotEqual(core.folder_id(core.identity_wiki_path("web")), hashlib.sha1(b"web").hexdigest()[:12])

    def test_an_id_file_still_being_written_is_waited_for(self):
        folder = core.identity_wiki_path("web")
        os.makedirs(folder)
        io.open(os.path.join(folder, ".id"), "w").close()  # made, not yet written

        def write():
            time.sleep(0.2)
            with io.open(os.path.join(folder, ".id"), "w") as f:
                f.write(u"0123456789ab\n")
        th = threading.Thread(target=write)
        th.start()
        self.assertEqual(core.folder_id(folder), "0123456789ab")
        th.join()

    def test_forget_undo_and_rules_fail_cleanly_when_the_identity_was_renamed_meanwhile(self):
        self.add_identity("backend", "the API")
        self.assertEqual(self.cli("identity", "rename", "backend", "api"), 0, self.err)
        with mock.patch.object(learn, "pick_identity", return_value="backend"):  # named before the rename
            for args in (["forget", "x"], ["undo"], ["rules", "add", "No force push"]):
                self.assertEqual(self.cli(*args), 1, args)
                self.assertIn("no identity backend", self.err)
        self.assertFalse(os.path.exists(core.identity_wiki_path("backend")))

    def test_a_queued_extraction_names_its_identity_by_id_after_the_session_is_unbound(self):
        self.add_identity("backend", "the API")
        self.bind("s1")  # unbound since it was read
        os.makedirs(learn.queue_dir(), exist_ok=True)
        with io.open(os.path.join(learn.queue_dir(), "20261216T000000-s1.json"), "w", encoding="utf-8") as f:
            json.dump({"session": "s1", "identity": self.id_of("backend"),
                       "items": [{"target": "memory", "text": "Deploys go through staging"}]}, f)
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)
        self.assertIn("Deploys go through staging", self.memory("backend"))
        self.assertIsNone(basic.read_session("s1")["identity"])  # the user's unbind stands

    def test_a_queued_extraction_of_a_removed_identity_goes_nowhere_else(self):
        self.add_identity("backend", "the API")
        self.add_identity("design", "the web UI")
        gone = self.id_of("backend")
        self.assertEqual(self.cli("identity", "remove", "backend"), 0, self.err)
        self.bind("s1", identity="design")  # rebound since it was read
        os.makedirs(learn.queue_dir(), exist_ok=True)
        with io.open(os.path.join(learn.queue_dir(), "20261216T000000-s1.json"), "w", encoding="utf-8") as f:
            json.dump({"session": "s1", "identity": gone, "items": [{"target": "memory", "text": "Deploys go through staging"}]}, f)
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)
        self.assertNotIn("Deploys", self.memory("design"))

    def test_the_shared_wiki_is_known_by_any_spelling_of_its_path(self):
        self.assertEqual(learn.wiki_owner("x", core.shared_wiki() + os.sep), learn.SHARED)
        self.assertEqual(learn.wiki_owner("x", os.path.join(core.shared_wiki(), "pages", "..")), learn.SHARED)


class TestRename(IdBase):
    def test_rename_then_undo_learned_recall_and_forget_work_under_the_new_name(self):
        self.add_identity("backend", "the API")
        self.bind("s1", identity=self.id_of("backend"))
        self.learn_into("s1", {"target": "memory", "text": "Deploys go through staging"},
                        journal=["Moved the importer to celery"])
        self.learn_into("s1", {"target": "memory", "text": "Lint with ruff"})
        self.assertEqual(self.cli("identity", "rename", "backend", "api"), 0, self.err)
        self.assertFalse(os.path.exists(core.identity_wiki_path("backend")))
        self.assertEqual(self.learned_texts("api"), ["Deploys go through staging", "Lint with ruff"])
        self.assertIn("api journal", self.recalled("importer", "celery", identity="api"))
        self.assertIn("Deploys go through staging", self.recalled("deploys", "staging"))
        self.assertEqual(self.cli("undo", "--identity", "api"), 0, self.err)
        self.assertNotIn("Lint with ruff", self.memory("api"))
        self.assertEqual(self.cli("forget", "Deploys go through staging", "--identity", "api"), 0, self.err)
        self.assertNotIn("Deploys", self.memory("api"))
        self.assertEqual(self.learned_texts("api"), [])
        # the session bound before the rename learns into it still, and starts as it
        self.learn_into("s1", {"target": "memory", "text": "The API answers in UTC"})
        self.assertIn("The API answers in UTC", self.memory("api"))
        self.assertIn("working as the identity api", self.start_text("s1"))

    def test_a_folder_that_cannot_be_moved_leaves_everything_as_it_was(self):
        self.add_identity("backend", "the API")
        ident = self.id_of("backend")
        self.bind("s1", identity=ident)
        self.learn_into("s1", {"target": "memory", "text": "Deploys go through staging"})
        with mock.patch.object(identity, "rename_when_free", side_effect=PermissionError("held by another process")):
            self.assertEqual(self.cli("identity", "rename", "backend", "api"), 1)
            self.assertIn("nothing changed", self.err)
            self.assertEqual(self.cli("identity", "remove", "backend"), 1)
        self.assertEqual(core.identities(), {"backend": ident})
        self.assertEqual(self.learned_texts("backend"), ["Deploys go through staging"])
        self.assertIn("working as the identity backend", self.start_text("s1"))

    def test_a_subagent_started_before_a_rename_learns_into_the_renamed_identity(self):
        self.add_identity("backend", "the API")
        ident = self.id_of("backend")
        path = self.path("agent.jsonl")
        with io.open(path, "w", encoding="utf-8") as f:
            f.write(line("user", basic.preamble("backend") + "\n\nCheck the importer.") + "\n")
        self.assertEqual(self.cli("identity", "rename", "backend", "api"), 0, self.err)
        self.assertEqual(basic.subagent_identity(path), ident)
        with mock.patch.object(basic, "spawn_extract") as spawn:
            basic.subagent_stop("s1", {"agent_id": "a1", "agent_transcript_path": path})
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(basic.read_session("s1-agent-a1")["identity"], ident)


class TestRemove(IdBase):
    def test_remove_then_add_starts_empty_and_putting_the_folder_back_restores_everything(self):
        self.add_identity("backend", "the API")
        self.bind("s1", identity=self.id_of("backend"))
        self.learn_into("s1", {"target": "memory", "text": "Deploys go through staging"},
                        journal=["Moved the importer to celery"])
        self.assertEqual(self.cli("identity", "remove", "backend"), 0, self.err)
        kept = json.loads(self.out)["wiki_kept_at"]
        self.add_identity("backend", "the API again")
        self.assertEqual(self.learned_texts("backend"), [])
        self.assertNotIn("journal", self.recalled("importer", "celery", identity="backend"))
        self.assertEqual(self.cli("undo", "--identity", "backend"), 1)
        self.assertIn("nothing to undo", self.err)
        self.assertNotIn("working as the identity", self.start_text("s1"))  # its session is unbound now
        # the new one goes, the old one comes back: its id brings its learned lines, journal and undo with it
        self.assertEqual(self.cli("identity", "remove", "backend"), 0, self.err)
        os.rename(kept, core.identity_wiki_path("backend"))
        self.assertEqual(self.learned_texts("backend"), ["Deploys go through staging"])
        self.assertIn("backend journal", self.recalled("importer", "celery", identity="backend"))
        self.assertIn("working as the identity backend", self.start_text("s1"))
        self.assertEqual(self.cli("undo", "--identity", "backend"), 0, self.err)
        self.assertNotIn("Deploys", self.memory("backend"))


class TestMigration(IdBase):
    def main_era_home(self):
        """A home as claudentity before ids left it: state.json names the identities, and the journal, sessions,
        learned.log and undo records name them too. `gone` was removed under it: no folder."""
        root = os.path.join(self.home, "wiki", "identities")
        backend, shared = os.path.join(root, "backend"), os.path.join(self.home, "wiki", "shared")
        os.makedirs(backend)
        os.makedirs(shared)
        core.wiki.write_soul(backend, "backend", "the API")
        with io.open(os.path.join(backend, "memory.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(u"- Deploys go through staging\n")
        core.write_json_atomic(os.path.join(self.home, "state.json"), {"identities": {"backend": {}, "gone": {}}})
        for name in ("backend", "gone"):
            learn.write_journal(name, {"session": "s0", "journal": ["Moved the %s importer" % name]})
        basic.touch_session("s1", identity="backend", transcript=self.transcript)
        basic.touch_session("s2", identity="gone", transcript=self.transcript)
        os.makedirs(learn.learn_dir(), exist_ok=True)
        rows = [{"time": "2026-12-01T00:00:00Z", "identity": "backend", "text": "Deploys go through staging", "key": "k1"},
                {"time": "2026-12-01T00:00:01Z", "identity": "gone", "text": "Old fact", "key": "k2"},
                {"time": "2026-12-01T00:00:02Z", "identity": "shared", "text": "User likes tabs", "key": "k3"},
                {"time": "2026-12-01T00:00:03Z", "identity": "backend", "action": "remove", "text": "removed: x",
                 "replaces": ["k9"], "wiki": "shared", "undoes": [["backend", "k8"], ["shared", "k7"]]}]
        with io.open(learn.learned_path(), "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(r) + u"\n" for r in rows)
        os.makedirs(learn.undo_dir())
        mem = os.path.join(backend, "memory.md")
        core.write_json_atomic(os.path.join(learn.undo_dir(), "0000000000001-s1.json"), {
            "time": "2026-12-01T00:00:00Z", "identity": "backend", "session": "s1", "facts": ["Deploys go through staging"],
            "files": {mem: {"before": None, "after": u"- Deploys go through staging\n"}},
            "meta": {backend: {"added": [], "removed": {}}}})

    def check_migrated(self):
        ident = self.id_of("backend")
        self.assertEqual(ident, hashlib.sha1(b"backend").hexdigest()[:12])  # another machine of this wiki agrees
        self.assertFalse(os.path.exists(os.path.join(self.home, "state.json")))
        self.assertTrue(os.path.exists(os.path.join(self.home, "state.json.pre-ids")))
        self.assertTrue(os.path.isdir(learn.journal_dir(ident)))
        self.assertFalse(os.path.exists(learn.journal_dir("backend")))
        self.assertTrue(os.path.isdir(learn.journal_dir("gone")))  # no folder: it keeps its name
        self.assertEqual(basic.read_session("s1")["identity"], ident)
        self.assertEqual(basic.read_session("s2")["identity"], "gone")
        rows = self.learned()
        self.assertEqual([r["identity"] for r in rows], [ident, "gone", "shared", ident])
        self.assertEqual(rows[3]["undoes"], [[ident, "k8"], ["shared", "k7"]])
        self.assertEqual(rows[3]["wiki"], "shared")
        rec = core.user_json(os.path.join(learn.undo_dir(), "0000000000001-s1.json"))
        self.assertEqual(rec["identity"], ident)
        self.assertEqual(list(rec["files"]), ["memory.md"])
        self.assertEqual(list(rec["meta"]), ["."])
        self.assertEqual(self.learned_texts("backend"), ["Deploys go through staging"])
        self.assertIn("backend journal", self.recalled("importer", identity="backend"))
        self.assertEqual(self.cli("undo", "--identity", "backend"), 0, self.err)
        self.assertNotIn("Deploys", self.memory("backend"))

    def test_a_main_era_home_is_migrated_on_the_first_command(self):
        self.main_era_home()
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        self.assertEqual([r["name"] for r in json.loads(self.out)], ["backend"])
        self.check_migrated()

    def state_kept(self):
        self.assertTrue(os.path.exists(os.path.join(self.home, "state.json")))
        self.assertFalse(os.path.exists(os.path.join(self.home, "state.json.pre-ids")))

    def a_minute_later(self):
        import migrate
        tried = os.path.join(self.home, migrate.TRIED)
        if os.path.exists(tried):
            os.utime(tried, (time.time() - 61, time.time() - 61))

    def held(self):
        import migrate
        return mock.patch.object(migrate.identity, "rename_when_free", side_effect=PermissionError("held open"))

    def pending(self):
        """A main-era home whose move to ids was left undone (a journal folder held open)."""
        self.main_era_home()
        with self.held():
            self.assertEqual(self.cli("identity", "list"), 1)
        self.assertIn("claudentity is updating its data", self.err)
        self.state_kept()

    def test_a_migration_cut_short_is_reported_and_finished_by_a_later_command(self):
        import migrate
        self.main_era_home()
        with mock.patch.object(migrate, "rewrite_records", side_effect=OSError("cut short")) as rewrite:
            self.assertEqual(self.cli("identity", "list"), 1)
            self.assertIn("cut short", self.err)
            self.state_kept()
            self.assertEqual(self.hook_start("s1"), 0, self.err)  # a hook within the minute: not tried again
            self.assertIn("cut short", json.loads(self.out)["systemMessage"])
            self.assertEqual(rewrite.call_count, 1)
            self.assertEqual(self.cli("learned"), 1)  # a command the user runs tries at once: no harm in the done steps
            self.assertIn("cut short", self.err)
            self.assertEqual(rewrite.call_count, 2)
        ident = self.id_of("backend")
        self.assertTrue(os.path.isdir(learn.journal_dir(ident)))  # steps 1 and 2 were done
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        self.check_migrated()

    def hook(self, event, sid="s1", **extra):
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps(dict({"session_id": sid, "transcript_path": self.transcript,
                                                 "source": "startup"}, **extra)))
        try:
            return self.cli("hook", event)
        finally:
            sys.stdin = old

    def hook_start(self, sid):
        return self.hook("session-start", sid)

    def test_a_held_journal_is_tried_once_by_a_hook_waited_for_by_a_command_and_left_for_later(self):
        self.main_era_home()
        with self.held() as rename:
            self.assertEqual(self.hook_start("s1"), 0, self.err)
            self.assertEqual([c[0][2] for c in rename.call_args_list], [0])  # a hook never waits
            self.a_minute_later()
            self.assertEqual(self.cli("identity", "list"), 1)
            self.assertGreater(rename.call_args_list[-1][0][2], 0)  # a command the user runs waits a little
        self.state_kept()
        self.assertTrue(any("held open" in e.get("text", "") for e in core.read_feedback()))
        self.a_minute_later()
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        self.check_migrated()

    def test_while_the_move_is_pending_claudentity_does_no_normal_work(self):
        self.pending()
        with self.held():
            self.assertEqual(self.hook_start("s1"), 0, self.err)
            said = json.loads(self.out)
            self.assertNotIn("hookSpecificOutput", said)  # no snapshot, no roster
            self.assertIn("claudentity is updating its data", said["systemMessage"])
            self.assertEqual(len(said["systemMessage"].splitlines()), 1)
            for event in ("prompt", "stop", "session-end"):
                with mock.patch.object(basic, "spawn_extract") as spawn:
                    self.assertEqual(self.hook(event, prompt="hi"), 0, self.err)
                self.assertEqual(self.out.strip(), "")
                spawn.assert_not_called()
            for args in (["forget", "x"], ["undo"], ["rules", "add", "No force push"], ["be", "backend", "--session", "s1"],
                         ["learn", "extract", "--session", "s1"], ["recall", "importer"]):
                self.assertEqual(self.cli(*args), 1, args)
                self.assertIn("claudentity is updating its data", self.err)
        self.assertFalse(os.path.exists(learn.queue_dir()))  # nothing was extracted
        self.assertFalse(os.path.exists(learn.journal_dir(self.id_of("backend"))))

    def test_the_curator_keeps_its_queue_while_the_move_is_pending(self):
        self.pending()
        import migrate
        ident = migrate.name_id("backend")
        os.makedirs(learn.queue_dir(), exist_ok=True)
        with io.open(os.path.join(learn.queue_dir(), "20261216T000000-s1.json"), "w", encoding="utf-8") as f:
            json.dump({"session": "s1", "identity": None, "items": [{"target": "memory", "text": "Use uv"}],
                       "journal": ["Pinned the clock"]}, f)
        with self.held():
            self.assertEqual(self.cli("learn", "apply"), 1)
        self.assertEqual(os.listdir(learn.queue_dir()), ["20261216T000000-s1.json"])
        self.assertFalse(os.path.exists(learn.journal_dir(ident)))  # the held journal is not passed by
        self.a_minute_later()
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)  # the move first, then the queue
        self.assertFalse(os.path.exists(core.state_path()))
        self.assertIn("Use uv", self.memory("backend"))
        text = "".join(io.open(os.path.join(learn.journal_dir(ident), n), encoding="utf-8").read()
                       for n in os.listdir(learn.journal_dir(ident)))
        self.assertIn("Moved the backend importer", text)
        self.assertIn("Pinned the clock", text)  # both in the one journal
        self.assertFalse(os.path.exists(learn.journal_dir("backend")))

    def test_remove_and_add_wait_for_the_move(self):
        self.pending()
        with self.held():
            for args in (["identity", "remove", "backend"], ["identity", "add", "backend", "--about", "x"]):
                self.assertEqual(self.cli(*args), 1, args)
        self.assertEqual(os.listdir(os.path.join(self.home, "wiki", "identities")), ["backend"])

    def test_a_journal_under_both_name_and_id_leaves_the_move_unfinished(self):
        import migrate
        self.main_era_home()
        learn.write_journal(migrate.name_id("backend"), {"session": "s7", "journal": ["Written meanwhile"]})
        self.assertEqual(self.cli("identity", "list"), 1)
        self.assertIn(learn.journal_dir("backend"), self.err)
        self.state_kept()
        self.assertTrue(os.path.isdir(learn.journal_dir("backend")))

    def test_a_wiki_that_is_not_there_changes_nothing(self):
        self.main_era_home()
        shutil.rmtree(os.path.join(self.home, "wiki"))  # wiki_path not mounted, or not cloned yet
        self.assertEqual(self.cli("identity", "list"), 1)
        self.assertIn("identities", self.err)
        self.assertIn("state.json", self.err)  # it may be renamed by hand
        self.state_kept()
        self.assertEqual(basic.read_session("s1")["identity"], "backend")
        self.assertTrue(os.path.isdir(learn.journal_dir("backend")))
        self.assertEqual([r["identity"] for r in self.learned()][:2], ["backend", "gone"])

    def test_a_wiki_that_is_not_there_says_what_to_do_first_at_session_start(self):
        self.main_era_home()
        shutil.rmtree(os.path.join(self.home, "wiki"))
        self.assertEqual(self.hook_start("s1"), 0, self.err)
        said = json.loads(self.out)["systemMessage"]
        self.assertTrue(said.startswith("Make "), said)
        self.assertIn(core.state_path(), said)
        self.assertIn("state.json.pre-ids", said)  # whole: the action is never cut

    def test_no_wiki_and_no_records_of_the_listed_identities_finishes_the_move(self):
        core.write_json_atomic(core.state_path(), {"identities": {"draft": {}}})  # listed, never used
        basic.touch_session("s1", identity=None, transcript=self.transcript)
        self.assertFalse(os.path.exists(core.identities_root()))
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        self.assertFalse(os.path.exists(core.state_path()))
        self.assertTrue(os.path.exists(os.path.join(self.home, "state.json.pre-ids")))

    def test_no_wiki_and_an_empty_state_finishes_the_move(self):
        core.write_json_atomic(core.state_path(), {"identities": {}})
        self.assertEqual(self.cli("learned"), 0, self.err)
        self.assertFalse(os.path.exists(core.state_path()))

    def test_an_undo_record_that_does_not_parse_is_left_as_it_is(self):
        self.main_era_home()
        broken = os.path.join(learn.undo_dir(), "0000000000002-s3.json")
        with io.open(broken, "wb") as f:
            f.write(b'{"identity": "backend", "files": {')
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        with io.open(broken, "rb") as f:
            self.assertEqual(f.read(), b'{"identity": "backend", "files": {')

    def test_records_of_names_without_a_folder_stay_and_unbound_undo_records_are_the_shared_wikis(self):
        root, shared = os.path.join(self.home, "wiki", "identities"), os.path.join(self.home, "wiki", "shared")
        os.makedirs(os.path.join(root, "api"))
        os.makedirs(shared)
        core.write_json_atomic(os.path.join(self.home, "state.json"), {"identities": {"api": {}}})
        # renamed backend -> api under main: the session followed, its journal and undo records kept the old name
        basic.touch_session("s1", identity="api", transcript=self.transcript)
        learn.write_journal("backend", {"session": "s1", "journal": ["Moved the importer"]})
        os.makedirs(learn.undo_dir())
        mem = os.path.join(root, "backend", "memory.md")
        user = os.path.join(shared, "user.md")
        core.write_json_atomic(os.path.join(learn.undo_dir(), "0000000000001-s1.json"), {
            "time": "t", "identity": "backend", "session": "s1", "files": {mem: {"before": None, "after": "x"}}})
        core.write_json_atomic(os.path.join(learn.undo_dir(), "0000000000002-s5.json"), {
            "time": "t", "identity": None, "session": "s5", "files": {user: {"before": None, "after": "y"}}})
        self.assertEqual(self.cli("identity", "list"), 0, self.err)
        self.assertEqual(basic.read_session("s1")["identity"], self.id_of("api"))
        self.assertTrue(os.path.isdir(learn.journal_dir("backend")))  # as main left it: never guessed
        rec = core.user_json(os.path.join(learn.undo_dir(), "0000000000001-s1.json"))
        self.assertEqual((rec["identity"], list(rec["files"])), ("backend", [mem]))
        rec = core.user_json(os.path.join(learn.undo_dir(), "0000000000002-s5.json"))
        self.assertEqual((rec["identity"], list(rec["files"])), (learn.SHARED, ["user.md"]))
