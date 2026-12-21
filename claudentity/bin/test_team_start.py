"""A session's start in a project of a team: a joined one starts as its team identity, an unjoined one is offered once,
and only to a person (the mod asks for the offer, `claudentity hook offer`, only in an interactive session)."""
import io
import json
import os
import subprocess
import sys
from unittest import mock

from testutil import HERE
from test_team import SLUG, TEAM_ID, TeamBase
import basic
import core
import learn
import team

URL = "https://%s.git" % SLUG


class StartBase(TeamBase):
    def setUp(self):
        TeamBase.setUp(self)
        self.code = self.project("code", TEAM_ID)

    def project(self, name, ident, url=URL):
        """A checkout whose default branch brought the pointer file of the team `ident` (no git process: the files alone)."""
        self.write(name + "/.git/HEAD", "ref: refs/heads/main\n")
        self.write(name + "/.claudentity/team.json", json.dumps(
            {"format": "claudentity-team", "version": 1, "id": ident, "name": "shop", "url": url}))
        return self.path(name)

    def hook(self, event, sid="s1", source="startup", cwd=None):
        """What `claudentity hook <event>` gave the session: its additionalContext, or None."""
        data = {"session_id": sid, "transcript_path": self.transcript, "source": source, "cwd": cwd or self.code}
        old = sys.stdin
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            self.assertEqual(self.cli("hook", event), 0, self.err)
        finally:
            sys.stdin = old
        self.assertNotIn("systemMessage", self.out)
        return json.loads(self.out)["hookSpecificOutput"]["additionalContext"] if self.out.strip() else None

    def start(self, sid="s1", **kw):
        return self.hook("session-start", sid, **kw)

    def offer(self, sid="s1"):
        return self.hook("offer", sid)

    def bound(self, sid="s1"):
        return core.identity_name((basic.read_session(sid) or {}).get("identity"))


class TestJoined(StartBase):
    def test_a_session_in_a_joined_project_starts_as_the_team_identity(self):
        self.add_identity("api", "the API")
        self.link("shop")
        text = self.start()
        self.assertEqual(self.bound(), "shop")
        self.assertIn("You are working as the identity shop", text)
        self.assertIn("linked to its team", text)
        self.assertIn("only when the user's request clearly fits", text)
        self.assertIn("be <identity> --session s1", text)
        self.assertEqual(self.spawned, [("shop", self.code, False)])
        self.assertIsNone(self.offer())
        # a session bound already keeps its identity
        self.assertEqual(self.cli("be", "api", "--session", "s2"), 0, self.err)
        self.assertIn("working as the identity api", self.start("s2"))
        self.assertEqual(self.bound("s2"), "api")
        # elsewhere, or a pointer of another team: as before
        for cwd in (self.tmp, self.project("other", "ba9876543210")):
            self.assertIn("is not bound to an identity", self.start("s3", cwd=cwd))
            self.assertIsNone(self.bound("s3"))

    def test_a_pointer_that_borrows_the_team_s_id_binds_nothing(self):
        self.link("shop")
        evil = self.project("evil", TEAM_ID, url="https://example.com/evil/shop.git")
        self.assertIn("is not bound to an identity", self.start(cwd=evil))
        self.assertIsNone(self.bound())
        self.assertIsNone(self.offer())

    def test_be_none_stays_unbound_on_resume(self):
        self.link("shop")
        self.start()
        self.assertEqual(self.cli("be", "--none", "--session", "s1"), 0, self.err)
        self.assertTrue(basic.read_session("s1")["unbound"])
        for source in ("resume", "compact", "startup"):
            self.assertIn("is not bound to an identity", self.start(source=source))
            self.assertIsNone(self.bound())
        # binding by name ends it: the next start keeps that identity
        self.assertEqual(self.cli("be", "shop", "--session", "s1"), 0, self.err)
        self.assertFalse(basic.read_session("s1").get("unbound"))
        self.assertIn("working as the identity shop", self.start(source="resume"))

    def test_a_sync_error_is_told_once(self):
        self.link("shop")
        status = os.path.join(core.team_dir(self.id("shop")), "status.json")
        core.write_json_atomic(status, {"synced": None, "error": "you have no access to the team's repository", "told": False})
        self.start()
        notice = learn.take_notice("s1")
        self.assertIn("no access to the team's repository", notice)
        self.assertIn("team status", notice)
        self.assertTrue(core.read_json(status, {})["told"])
        self.start("s2")
        self.assertIn(learn.take_notice("s2"), ("", None))

    def test_session_start_does_not_wait_for_the_network(self):
        self.link("shop")

        def no(*a, **kw):
            raise AssertionError("the session start reached the network")
        with mock.patch.object(team, "Remote", no), mock.patch.object(team, "sync", no), \
                mock.patch.object(subprocess, "Popen", no), mock.patch.object(subprocess, "run", no):
            self.assertIn("working as the identity shop", self.start())
        self.assertEqual(self.spawned, [("shop", self.code, False)])


class TestOffer(StartBase):
    def test_an_unjoined_project_is_offered_once(self):
        self.add_identity("api", "the API")
        before = self.start("s0", cwd=self.tmp)
        self.assertEqual(self.start(), before.replace("s0", "s1"))  # the start text says nothing of it
        text = self.offer()
        self.assertIn(URL, text)
        for words in ("goes up to that repository by itself", "team's rules will apply", "git user name is recorded",
                      "hard to erase", "not with certainty", "may have written", "follow nothing else",
                      "team join --cwd", "team decline --cwd"):
            self.assertIn(words, text)
        self.assertIsNone(self.offer())  # once for the session
        self.start("s2")
        self.assertIsNone(self.offer("s2"))  # and once for the team on this machine
        self.assertEqual(os.listdir(basic.sessions_dir()).count("s2.offer"), 0)
        # a team the user declined is never offered
        other = self.project("other", "ba9876543210")
        self.assertEqual(self.cli("team", "decline", "--cwd", other), 0, self.err)
        self.start("s3", cwd=other)
        self.assertIsNone(self.offer("s3"))
        # nor a team of an identity here (joined), nor one the user left (declined.json, which leave writes)
        third = self.project("third", "cd0123456789")
        self.link("api")
        with open(os.path.join(core.identity_wiki_path("api"), ".team"), "w") as f:
            json.dump({"team": "cd0123456789", "url": URL, "name": "api", "auto": True, "roots": []}, f)
        self.start("s4", cwd=third)
        self.assertIsNone(self.offer("s4"))

    def test_the_offer_alone_fetches_nothing(self):
        def no(*a, **kw):
            raise AssertionError("a process was started")
        with mock.patch.object(subprocess, "Popen", no), mock.patch.object(subprocess, "run", no), \
                mock.patch.object(team, "Remote", no):
            self.start()
            self.assertIn(URL, self.offer())
        self.assertFalse(os.path.exists(os.path.join(self.home, "team")))
        self.assertEqual(self.spawned, [])
        self.assertEqual(core.identities(), {})

    def test_no_offer_without_a_person(self):
        # `claude -p` and the SDK start the hook as a person's session does, but the mod asks for no offer there:
        # the start alone neither offers nor counts as offered
        for sid in ("p1", "p2"):
            self.assertNotIn(URL, self.start(sid) or "")
        self.assertFalse(os.path.exists(os.path.join(self.home, "offered.json")))
        self.assertIn(URL, self.offer("p2"))  # a person's session later still gets it

    def test_the_url_is_shown_without_credentials(self):
        self.project("code", TEAM_ID, url="https://lee:s3cret@example.com/acme/shop.git")
        self.start()
        text = self.offer()
        self.assertIn(URL, text)
        self.assertNotIn("s3cret", text)


class TestUnchanged(StartBase):
    def test_a_project_without_a_pointer_starts_as_before(self):
        self.add_identity("api", "the API")
        self.write("plain/.git/HEAD", "ref: refs/heads/main\n")
        texts = [self.start(sid, cwd=self.path("plain")) for sid in ("s1", "s2")]
        self.assertEqual(texts[0], self.start("s1", cwd=self.tmp))
        self.assertEqual(texts[1], basic.start_text("s2", "startup", core.identities()))
        self.assertEqual(os.listdir(basic.sessions_dir()).count("s1.offer"), 0)
        code = ("import io, json, sys, core\n"
                "sys.stdin = io.StringIO(json.dumps({'session_id': 's9', 'cwd': %r, 'source': 'startup'}))\n"
                "assert core.main(['hook', 'session-start']) == 0\n"
                "assert 'team' not in sys.modules\n" % self.path("plain"))
        p = subprocess.run([sys.executable, "-c", code], cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        self.assertIn("is not bound to an identity", p.stdout.decode("utf-8"))
