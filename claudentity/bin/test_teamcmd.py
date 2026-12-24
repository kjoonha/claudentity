"""The team commands: making a team; status and held. Join and leave: test_teamcmd_join, share and restore:
test_teamcmd_share, rules: test_teamcmd_rules."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from testutil import HERE, read_text
from test_team_sync import GITHUB, TwoHomes
import core
import curator
import team
import teamgit
import teamstate
import teamnotes
import wiki

LINT, WORD, LUNCH = "Run make lint before a push", "The deploy token is in $DEPLOY_TOKEN", "My lunch is at noon"
RELEASE = "when: before a release\n- Tag the commit with the version\n- Tell the team\n"
SHOP, OTHER = "https://example.com/acme/shop.git", "https://example.com/acme/team.git"


class Commands(TwoHomes):
    """Two computers without a team. Each has a checkout of the project, whose remote is the bare repository (by the name
    SHOP), and a `gh` where nobody is logged in."""

    def setUp(self):
        TwoHomes.setUp(self)
        os.makedirs(self.path("bin"))
        self.write("bin/gh.cmd", '@"%s" "%s" %%*\n' % (sys.executable, os.path.join(HERE, "fake", "gh.py")))
        os.chmod(self.write("bin/gh", '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, os.path.join(HERE, "fake", "gh.py"))), 0o755)
        os.environ["PATH"] = self.path("bin") + os.pathsep + os.environ["PATH"]
        os.environ["FAKE_GH_DIR"] = self.path("bin")
        self.more_config = ""
        for who, name in (("b", "Lee"), ("a", "Kim")):
            self.name_remote(SHOP, self.url)
            self.use(who)
            os.remove(os.path.join(self.own, ".team"))
            # a repository as `git init` makes it, without starting two git for each
            for folder in ("objects", "refs/heads"):
                os.makedirs(self.path("code-%s/.git/%s" % (who, folder)))
            self.write("code-%s/.git/HEAD" % who, "ref: refs/heads/main\n")
            self.write("code-%s/.git/config" % who, "[core]\n\trepositoryformatversion = 0\n[remote \"origin\"]\n\turl = %s\n" % SHOP)
        self.code = self.path("code-a")

    def name_remote(self, url, target):
        """Both computers reach the repository `target` as `url`."""
        self.more_config += '[url "%s"]\n\tinsteadOf = %s\n' % (target, url)
        for who, name in (("b", "Lee"), ("a", "Kim")):
            self.write("git-" + who, "[user]\n\tname = %s\n%s" % (name, self.more_config))

    def bare_repo(self, name, url):
        """An empty repository, reached as `url`."""
        self.run_git(None, "init", "-q", "--bare", "--template=", self.path(name))
        self.run_git(self.path(name), "symbolic-ref", "HEAD", "refs/heads/main")
        self.name_remote(url, self.file_url(self.path(name)))
        return self.path(name)

    def use(self, who):
        TwoHomes.use(self, who)
        self.code = self.path("code-" + who)

    def gh(self, **scenario):
        self.write("bin/scenario.json", json.dumps(scenario))

    def gh_calls(self):
        path = self.path("bin/calls.log")
        return [json.loads(l) for l in read_text(path).splitlines()] if os.path.exists(path) else []

    def ask(self, *args, **kw):
        """The JSON of `claudentity <args>`, which is its whole output, one line."""
        self.assertEqual(self.cli(*args), kw.get("code", 0), self.err + self.out)
        self.assertEqual(self.out.count("\n"), 1, self.out)
        got = json.loads(self.out)
        self.assertEqual("error" in got, bool(kw.get("code")), got)
        return got

    def know(self, *lines, **pages):
        """Own notes of identity shop."""
        with core.locked():
            curator.tracked(self.own, {"source": "extract", "evidence": "user"}, lambda: [
                wiki.memory_add(self.own, "memory", l, "test", dup_ok=True) for l in lines])
            for name, text in pages.items():
                wiki._write(wiki.page_path(self.own, name + ".md"), text)

    @staticmethod
    def tag(line, rel="memory.md"):
        return teamnotes.tag_of(rel, line)

    def page_tags(self, name="release", text=RELEASE):
        rel = "pages/%s.md" % name
        return [self.tag(l, rel) for l in text.splitlines() + [name + ".md"] if l.strip()]

    def create(self, *tags, **kw):
        return self.ask("team", "create", "shop", "--cwd", self.code, kw.pop("flag", "--private"), *(
            kw.pop("more", []) + ["--tags"] + list(tags) + ["--rules"] + kw.pop("rules", [])), **kw)

    def merge(self, branch, srv=None):
        """The pull request of `branch` is merged."""
        self.run_git(srv or self.srv, "update-ref", "refs/heads/main", "refs/heads/" + branch)

    def pull(self, who, srv=None):
        """The checkout of `who` gets the pointer file of the default branch."""
        self.write("code-%s/.claudentity/team.json" % who, self.run_git(srv or self.srv, "show", "main:.claudentity/team.json"))

    def founded(self, *lines, **kw):
        """Kim made a team with `lines`, and its pull request is merged. Returns create's JSON."""
        self.use("a")
        self.know(*lines)
        got = self.create(*[self.tag(l) for l in lines], **kw)
        self.merge(got["proposed"]["branch"])
        self.pull("a")
        self.pull("b")
        return got

    def joined(self, *lines):
        """... and Lee joined it with his identity shop."""
        got = self.founded(*lines)
        self.use("b")
        self.ask("team", "join", "--cwd", self.code, "--into", "shop")
        self.use("a")
        return got

    def own_facts(self):
        return wiki.memory_entries(self.own)

    def tree(self):
        """{path: content} of this home, but for locks and logs."""
        out = {}
        for root, folders, names in os.walk(self.home):
            folders[:] = [f for f in folders if f != "locks"]
            for n in names:
                if n != "feedback.jsonl" and "lock" not in n and n != "records":
                    with open(os.path.join(root, n), "rb") as f:
                        out[os.path.relpath(os.path.join(root, n), self.home)] = f.read()
        return out

    def refs(self, srv=None):
        return self.run_git(srv or self.srv, "for-each-ref")


class TestCreate(Commands):
    def test_plan_changes_nothing_and_says_why_a_line_stays(self):
        self.know(LINT, WORD, release=RELEASE)
        wiki._write(wiki.page_path(self.own, "keys.md"), "when: x\n- It is %s\n" % GITHUB)
        wiki.memory_add(self.own, "rules", "Never push to main", "test")
        self.ask("team", "status")  # what any command writes of itself is there
        before, refs = self.tree(), self.refs()
        self.gh(visibility="PRIVATE")
        got = self.ask("team", "create", "shop", "--plan", "--cwd", self.code)
        self.assertEqual((self.tree(), self.refs()), (before, refs))
        self.assertEqual((got["url"], got["public"]), (SHOP, False))
        self.assertIn({"tag": self.tag(LINT), "rel": "memory.md", "text": LINT}, got["share"])
        self.assertIn({"tag": self.tag("release.md", "pages/release.md"), "rel": "pages/release.md", "text": "release.md", "name": True},
                      got["share"])
        kept = dict((k["tag"], k) for k in got["keep"])
        self.assertEqual((kept[self.tag(WORD)]["why"], kept[self.tag(WORD)]["text"]), ("word", WORD))
        self.assertTrue(kept[self.tag(WORD)]["what"])
        self.assertEqual([(k["why"], k["text"]) for k in got["keep"] if k["rel"] == "pages/keys.md"], [("secret", None)])
        self.assertNotIn(GITHUB, self.out)
        self.assertEqual([r["text"] for r in got["rules"]], ["Never push to main"])
        self.assertEqual(got["soul"]["text"], "the shop code")
        os.remove(self.path("bin/scenario.json"))
        self.assertIsNone(self.ask("team", "create", "shop", "--plan", "--cwd", self.code)["public"])

    def test_create_shares_only_the_chosen_lines(self):
        self.know(LINT, WORD, LUNCH, release=RELEASE)
        wiki.memory_add(self.own, "rules", "Never push to main", "test")
        wiki.memory_add(self.own, "rules", "Call me Kim", "test")
        got = self.create(self.tag(LINT), self.tag(WORD), *self.page_tags()[:2] + self.page_tags()[3:],
                          rules=[self.tag("Never push to main", "rules.md")])
        self.assertEqual(sorted(self.there().splitlines()), sorted(["- " + LINT, "- " + WORD]))
        self.assertEqual(self.there("pages/release.md"), "when: before a release\n- Tag the commit with the version")
        everything = self.everything()
        for text in (LUNCH, "Tell the team", "Call me Kim"):
            self.assertNotIn(text, everything)
        self.assertEqual(self.own_facts(), [LUNCH])
        self.assertEqual(self.page("release.md", self.own), "when: before a release\n- Tell the team\n")
        self.assertEqual(sorted(self.facts()), sorted([LINT, WORD]))
        link = core.team_link("shop")
        self.assertEqual((link["url"], link["auto"], len(link["roots"])), (SHOP, True, 1))
        self.assertTrue(team.eligible(link, self.code))  # the pointer is not merged yet
        branch = got["proposed"]["branch"]
        self.assertRegex(branch, "^claudentity-rules/[0-9a-f]{8}$")
        self.assertEqual(self.bare("show", branch + ":.claudentity/rules.md"), "- Ask first\n- Never push to main")
        self.assertIn("the shop code", self.bare("show", branch + ":.claudentity/soul.md"))
        pointer = json.loads(self.bare("show", branch + ":.claudentity/team.json"))
        self.assertEqual((pointer["id"], pointer["name"], pointer["url"], pointer["public"]), (link["team"], "shop", SHOP, False))
        self.assertEqual(self.bare("show", branch + ":app.py"), "print(2)")  # the code is as it was
        self.assertNotIn("pointer", got)
        self.assertTrue(any("only a promise" in n for n in got["notes"]))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "creating.json")))
        self.sync(pushed=0, pulled=0, held=0)
        self.assertEqual(self.ask("team", "create", "shop", "--cwd", self.code, "--private", code=1)["error"],
                         "identity shop is linked to a team already (%s)" % SHOP)

    def test_create_asks_for_public_or_private_when_unknown(self):
        self.know(LINT)
        before = self.refs()
        for scenario, public in (({}, None), ({"visibility": "PUBLIC"}, True)):
            self.gh(**scenario)
            got = self.ask("team", "create", "shop", "--cwd", self.code, "--tags", self.tag(LINT), code=1)
            self.assertIs(got["public"], public)
        self.assertIn("is public", self.create(self.tag(LINT), code=1)["error"])  # --private of a public one
        self.assertEqual((self.refs(), self.own_facts(), core.team_link("shop")), (before, [LINT], None))
        self.gh(visibility="PRIVATE")
        self.assertIs(self.ask("team", "create", "shop", "--cwd", self.code, "--tags", self.tag(LINT))["public"], False)

    def test_create_public_turns_auto_off(self):
        self.know(LINT)
        got = self.create(self.tag(LINT), flag="--public")
        self.assertEqual((got["auto"], core.team_link("shop")["auto"]), (False, False))
        self.assertIs(json.loads(self.bare("show", got["proposed"]["branch"] + ":.claudentity/team.json"))["public"], True)

    def test_create_in_an_empty_repository(self):
        srv = self.bare_repo("team.git", OTHER)
        self.run_git(srv, "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.know(LINT, LUNCH)
        wiki.memory_add(self.own, "rules", "Never push to main", "test")
        got = self.create(self.tag(LINT), more=["--repo", OTHER], rules=[self.tag("Never push to main", "rules.md")])
        self.assertIsNone(got["proposed"])
        names = self.run_git(srv, "ls-tree", "-r", "--name-only", "trunk").split()
        self.assertEqual(names, [".claudentity/rules.md", ".claudentity/soul.md", ".claudentity/team.json"])
        self.assertEqual(self.run_git(srv, "show", "claudentity:memory.md"), "- " + LINT)
        self.assertEqual(json.loads(got["pointer"]["text"])["url"], OTHER)
        self.assertEqual(json.loads(got["pointer"]["text"]), json.loads(self.run_git(srv, "show", "trunk:.claudentity/team.json")))
        self.sync(pushed=0)
        # the rule is the team's from the start: the own copy goes, and nothing waits
        self.assertEqual(wiki.memory_entries(self.own, "rules"), [])
        self.assertEqual(self.ask("team", "status")["shop"]["proposals"], [])
        self.assertEqual(core.memory_snapshot("shop").count("Never push to main"), 1)

    def test_a_soul_the_repository_has_is_not_listed_as_proposed(self):
        self.run_git(None, "clone", "-q", self.srv, self.path("seed"))
        self.write("seed/.claudentity/soul.md", "# shop\n\nthe team's own words\n")
        self.run_git(self.path("seed"), "add", ".")
        self.run_git(self.path("seed"), "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-q", "-m", "soul")
        self.run_git(self.path("seed"), "push", "-q", "origin", "HEAD:refs/heads/main")
        self.know(LINT)
        wiki.memory_add(self.own, "rules", "Never push to main", "test")
        got = self.create(self.tag(LINT), rules=[self.tag("Never push to main", "rules.md")])
        self.assertEqual(self.bare("show", got["proposed"]["branch"] + ":.claudentity/soul.md"), "# shop\n\nthe team's own words")
        rows = self.ask("team", "status")["shop"]["proposals"]
        self.assertEqual([(p["kind"], p["text"]) for p in rows], [("add", "Never push to main")])

    def test_create_stopped_after_making_the_default_branch(self):
        srv = self.bare_repo("team.git", OTHER)
        self.know(LINT)
        with mock.patch.object(teamnotes, "push_first", side_effect=teamgit.TeamError("the connection was lost")):
            self.create(self.tag(LINT), more=["--repo", OTHER], code=1)
        self.assertEqual((core.team_link("shop"), self.own_facts()), (None, [LINT]))
        self.assertIn(".claudentity/team.json", self.run_git(srv, "ls-tree", "-r", "--name-only", "main"))
        got = self.create(self.tag(LINT), more=["--repo", OTHER])
        self.assertIsNone(got["proposed"])
        self.assertEqual(json.loads(self.run_git(srv, "show", "main:.claudentity/team.json"))["id"], got["team"])
        self.assertEqual(self.run_git(srv, "show", "claudentity:memory.md"), "- " + LINT)
        self.assertEqual(self.own_facts(), [])

    def test_create_with_repo_leaves_only_the_pointer_for_the_project(self):
        srv = self.bare_repo("team.git", OTHER)
        self.run_git(None, "clone", "-q", self.srv, self.path("seed"))
        self.run_git(self.path("seed"), "push", "-q", srv, "HEAD:refs/heads/main")
        before = self.refs()
        self.know(LINT)
        got = self.create(self.tag(LINT), more=["--repo", "https://kim:%s@example.com/acme/team.git" % GITHUB])
        self.assertEqual(self.refs(), before)  # no claudentity branch in the project
        self.assertNotIn(GITHUB, self.out + self.err + read_text(os.path.join(self.own, ".team")))
        self.assertEqual(sorted(self.run_git(srv, "ls-tree", "-r", "--name-only", got["proposed"]["branch"]).split()),
                         [".claudentity/rules.md", ".claudentity/soul.md", ".claudentity/team.json", "app.py"])
        self.assertEqual(json.loads(got["pointer"]["text"])["url"], OTHER)
        self.assertFalse(os.path.exists(os.path.join(self.code, ".claudentity")))  # the checkout is the user's
        # the project's default branch gets the file: Lee joins by it
        self.merge(got["proposed"]["branch"], srv)
        self.use("b")
        self.write("code-b/.claudentity/team.json", got["pointer"]["text"])
        self.assertEqual(self.ask("team", "join", "--cwd", self.code, "--as", "store")["facts"], 1)

    def test_what_goes_with_a_line_must_be_named(self):
        block = "when: to build\n- Build it\n```sh\ncd app\nmake\n```\n"
        self.know(build=block)
        rel, refs = "pages/build.md", self.refs()
        got = self.create(self.tag("make", rel), code=1)
        self.assertEqual(sorted((a["text"], bool(a["reason"])) for a in got["also"]),
                         sorted((t, True) for t in ("```sh", "cd app", "```", "build.md")))
        self.assertEqual((self.refs(), core.team_link("shop"), os.path.isdir(self.dir)), (refs, None, False))
        self.create(*[self.tag(t, rel) for t in ("make", "```sh", "cd app", "```", "build.md")])
        self.assertEqual(self.there("pages/build.md"), "when: notes on build\n```sh\ncd app\nmake\n```")  # its `when:` was not named
        self.assertNotIn("to build", self.everything())

    def test_a_secret_is_never_shared_even_when_named(self):
        self.know(LINT, keys="when: x\n- It is %s\n" % GITHUB)
        refs = self.refs()
        got = self.create(*self.page_tags("keys", "when: x\n- It is %s\n" % GITHUB), code=1)
        self.assertIn("GitHub", got["error"])
        self.assertNotIn(GITHUB, self.out + self.err)
        self.assertEqual(self.refs(), refs)
        self.assertIn("run it with --plan", self.create("00000000", code=1)["error"])

    def test_a_repository_with_a_team_is_joined(self):
        self.founded(LINT)
        self.use("b")
        self.know(LUNCH)
        self.assertTrue(self.create(self.tag(LUNCH), code=1)["join"])  # the checkout's pointer
        os.remove(os.path.join(self.code, ".claudentity", "team.json"))
        self.assertTrue(self.create(self.tag(LUNCH), code=1)["join"])  # the remote's
        self.bare("update-ref", "refs/heads/main", "main~1")
        self.assertIn("branch claudentity", self.create(self.tag(LUNCH), code=1)["error"])  # not merged
        self.assertEqual((self.own_facts(), os.path.isdir(self.dir)), ([LUNCH], False))

    def test_the_rule_create_proposed_leaves_the_own_rules_when_merged(self):
        self.know(LINT)
        wiki.memory_add(self.own, "rules", "Never push to main", "test")
        got = self.create(self.tag(LINT), rules=[self.tag("Never push to main", "rules.md")])
        branch = got["proposed"]["branch"]
        rows = self.ask("team", "status")["shop"]["proposals"]
        self.assertEqual(sorted((p["kind"], p["text"], p["state"], p["branch"]) for p in rows),
                         [("add", "Never push to main", "sent", branch), ("soul", "the shop code", "sent", branch)])
        self.sync(pushed=0)  # a sent proposal is not sent again
        self.assertEqual(self.bare("for-each-ref", "--format=%(refname)", "refs/heads/claudentity-rules").split(),
                         ["refs/heads/" + branch])
        self.merge(branch)
        self.sync(pushed=0)
        self.assertEqual(wiki.memory_entries(self.own, "rules"), [])
        self.assertEqual(self.ask("team", "status")["shop"]["proposals"], [])
        self.assertEqual(core.memory_snapshot("shop").count("Never push to main"), 1)

    def test_a_stopped_create_is_finished_by_running_it_again(self):
        """Each push fails once, then each step between them stops once."""
        self.know(LINT, LUNCH)
        self.server_hook("pre-receive", "echo no pushes today >&2\nexit 1\n")
        self.assertIn("no pushes today", self.create(self.tag(LINT), code=1)["error"])
        self.assertEqual((self.own_facts(), core.team_link("shop"), self.there()), ([LINT, LUNCH], None, None))
        os.remove(self.path("srv.git/hooks/pre-receive"))
        with mock.patch.object(teamnotes, "settle", side_effect=OSError("the power went")):  # pushed, nothing written here
            self.create(self.tag(LINT), code=1)
        self.assertEqual((self.own_facts(), core.team_link("shop"), self.there()), ([LINT, LUNCH], None, "- " + LINT))
        with mock.patch.object(teamnotes, "take_out", side_effect=OSError("the power went")):  # linked, the notes as they were
            self.create(self.tag(LINT), code=1)
        self.assertEqual(self.own_facts(), [LINT, LUNCH])
        self.assertTrue(self.ask("team", "status")["shop"]["unfinished"])
        self.server_hook("pre-receive", "while read a b ref; do case $ref in *rules*) exit 1;; esac; done\n")
        got = self.create(self.tag(LINT), code=1)
        self.assertIn("Run the same command again", got["error"])
        self.assertEqual((got["shared"], self.own_facts()), (1, [LUNCH]))
        os.remove(self.path("srv.git/hooks/pre-receive"))
        got = self.create(self.tag(LINT))
        self.assertEqual((self.there(), self.own_facts(), self.facts()), ("- " + LINT, [LUNCH], [LINT]))
        self.assertTrue(self.bare("show", got["proposed"]["branch"] + ":.claudentity/team.json"))
        self.assertEqual(self.bare("rev-list", "--count", "claudentity"), "1")
        self.sync(pushed=0)


class TestStatus(Commands):
    def test_without_a_team(self):
        self.assertEqual((self.ask("team", "status"), self.ask("team", "held")), ({}, {}))
        self.assertIn("no identity is linked", self.ask("share", "x", code=1)["error"])
        self.assertIn("not linked", self.ask("rules", "add", "x", "--team", "--identity", "shop", code=1)["error"])

    def test_held_offers_only_lines_that_are_there(self):
        self.founded(LINT)
        self.know(WORD, LUNCH)
        with core.locked():
            teamstate.hold(self.id("shop"), "memory.md", "- " + WORD, "word")
            teamstate.hold(self.id("shop"), "memory.md", "- " + LUNCH, "folder")
            teamstate.hold(self.id("shop"), "memory.md", "- It is gone", "review")
            teamstate.hold(self.id("shop"), "memory.md", "- It is %s" % GITHUB, "secret")
        got = self.ask("team", "held")["shop"]
        self.assertEqual([(h["tag"], h["text"], h["why"]) for h in got["held"]],
                         [(self.tag(WORD), WORD, "word"), (self.tag(LUNCH), LUNCH, "folder")])
        self.assertEqual(got["secret"], 1)
        got = self.ask("team", "status")["shop"]
        self.assertEqual((got["held"], got["auto"], got["error"], got["unfinished"]), (2, True, None, False))

    def test_an_unlinked_user_never_loads_the_team_s_code(self):
        self.know(LINT)
        out = subprocess.run([sys.executable, "-c", "import sys, core\ncore.main(['forget', %r, '--identity', 'shop'])\n"
                              "core.main(['restore', %r, '--identity', 'shop'])\ncore.main(['rules'])\n"
                              "print('team' in sys.modules, file=sys.stderr)" % (LINT, LINT)],
                             cwd=HERE, env=os.environ, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(out.stderr.decode("utf-8").split()[-1], "False", out)
        self.assertEqual(self.own_facts(), [LINT])


if __name__ == "__main__":
    unittest.main()
