"""Identity ids: an identity is a folder under identities/ holding its id in `.id`; everything else is keyed by the id,
so a rename or a remove is one folder move."""
import io
import json
import os
import shutil
import sys
import threading
import time
from unittest import mock

import basic
import core
import identity
import learnbase
from test_learn import LearnBase, line


class IdBase(LearnBase):
    def id_of(self, name):
        return core.identities()[name]

    def learn_into(self, sid, *items, **extra):
        """Queue one extraction of session `sid` (its journal in `extra`) and run the curator."""
        os.makedirs(learnbase.queue_dir(), exist_ok=True)
        name = "%s-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), sid)
        with io.open(os.path.join(learnbase.queue_dir(), name), "w", encoding="utf-8") as f:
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
        self.assertEqual(len(os.listdir(learnbase.queue_dir())), 1)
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
        with mock.patch.object(learnbase, "pick_identity", return_value="backend"):  # named before the rename
            for args in (["forget", "x"], ["undo"], ["rules", "add", "No force push"]):
                self.assertEqual(self.cli(*args), 1, args)
                self.assertIn("no identity backend", self.err)
        self.assertFalse(os.path.exists(core.identity_wiki_path("backend")))

    def test_a_queued_extraction_names_its_identity_by_id_after_the_session_is_unbound(self):
        self.add_identity("backend", "the API")
        self.bind("s1")  # unbound since it was read
        os.makedirs(learnbase.queue_dir(), exist_ok=True)
        with io.open(os.path.join(learnbase.queue_dir(), "20261216T000000-s1.json"), "w", encoding="utf-8") as f:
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
        os.makedirs(learnbase.queue_dir(), exist_ok=True)
        with io.open(os.path.join(learnbase.queue_dir(), "20261216T000000-s1.json"), "w", encoding="utf-8") as f:
            json.dump({"session": "s1", "identity": gone, "items": [{"target": "memory", "text": "Deploys go through staging"}]}, f)
        self.assertEqual(self.cli("learn", "apply"), 0, self.err)
        self.assertNotIn("Deploys", self.memory("design"))

    def test_the_shared_wiki_is_known_by_any_spelling_of_its_path(self):
        self.assertEqual(learnbase.wiki_owner("x", core.shared_wiki() + os.sep), learnbase.SHARED)
        self.assertEqual(learnbase.wiki_owner("x", os.path.join(core.shared_wiki(), "pages", "..")), learnbase.SHARED)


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
