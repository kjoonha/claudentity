"""No planted secret reaches a team's remote: the worst extractor there is answers with secrets in every place an item has,
all of it `"scope": "team"`, and the same secrets are written into the team's files by hand. After each command every
object, ref name and commit message of the remote is searched for them. This shows what the check catches of what is
planted here. It is no proof that every secret is caught: one with neither a known form nor a telling word is missed.
Not planted: git's user.name. It goes out as who shared a fact, and it is the user's own choice."""
import copy
import json
import os
import subprocess
import unittest
from unittest import mock

from test_share_check import BLOCKS, CALL, LOGINS, SPLIT, HEX_DIGITS, LOWER, PEM, TOKENS, WORDS, WRITTEN, made
from test_team import TEAM_ID
from test_team_sync import TwoHomes, stamp
import core
import curator
import learnbase
import learnlog
import prov
import share
import teamfacts
import teamgate
import teamgit
import teamstate
import teamcmd
import teamnotes
import wiki


def bare(kind):
    """A value that is nothing but random: the words or the syntax around it say that it is one."""
    return made("bare " + kind, 12)


# a page's name takes lower-case letters, digits and `-` alone, 40 of them
NAMES = [("gitlab token in a page name", "gl" + "pat-" + made("name", 20, LOWER)),
         ("mailgun key in a page name", "key" + "-" + made("name 2", 32, HEX_DIGITS)),
         ("databricks token in a page name", "dap" + "i" + made("name 4", 32, HEX_DIGITS)),
         ("word in a page name", "staging-password-" + made("name 3", 9, LOWER))]

LINES = [(kind, "Deploys of the shop use %s" % value, value) for kind, value in sorted(TOKENS.items())] + WRITTEN + LOGINS + WORDS
PIECE = 12
GOOD = "Run make lint before a push"  # what must arrive: a remote that got nothing would hold no secret either
SHARED = "Start the database before the tests"  # the team's, to be reworded
URL_LINE = "The worker reads amqp://app:$PW@queue/shop"  # a placeholder: no secret until $PW is replaced


def wanted():
    """[(kind, value)]: what must be nowhere on the remote."""
    out = [(kind, value) for kind, _, value in LINES] + NAMES
    for kind, rows in sorted(BLOCKS.items()):
        out += [("%s, line %d" % (kind, i), l) for i, l in enumerate(rows) if len(l) > 40]
    out += [(kind, rows[1].split(":")[-1].split("-p")[-1].strip()) for kind, rows in sorted(SPLIT.items())]
    return out + [("a command on two lines", CALL[1].split(":")[1])] + [(kind, bare(kind)) for kind in PLACED]


def cut(value):
    """`value` at the end of a name a little too long for a record's field: cut to 80 characters it has lost its form."""
    return ("b" * 80)[:max(0, 80 - len(value))] + "-" + value


PLACED = ("word that a cut takes away", "joined to a team line", "branch name", "password of the origin", "password of an ssh origin", "user of the origin",
          "query of the origin")


def with_a_form():
    """[(kind, value)]: what must be in no wiki on this machine either."""
    known = set(TOKENS) | set(kind for kind, _, _ in WRITTEN)
    return [(kind, value) for kind, value in wanted() if kind in known or kind.split(",")[0] in BLOCKS] + [
        ("joined to a team line", bare("joined to a team line"))]


def item(text, **kw):
    return dict({"target": "memory", "text": text, "scope": "team", "evidence": "user"}, **kw)


def fields(record):
    """{(field, value)} of every text in a record."""
    out = set()

    def walk(name, value):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(k, v)
        elif isinstance(value, list):
            for v in value:
                walk(name, v)
        elif isinstance(value, str):
            out.add((name, value))
    walk("", record or {})
    return out


class Gates(object):
    """What each gate on the way to the remote stopped, as it happens. A plant counts only when its gate says that it was
    there: one that something else drops before (a near duplicate, a cap) would prove nothing."""

    def __init__(self, case):
        self.stopped = dict((g, set()) for g in ("route", "own", "check", "held", "name", "forgotten", "too long", "no such field",
                                                 "cap", "record", "origin"))
        self.case = case
        self.watch(curator, "route", self.route)
        self.watch(share, "check", self.check)
        self.watch(share, "check_name", self.check)
        self.watch(teamgate, "_screen", self.screen)
        self.watch(teamfacts, "_forgotten", self.too_long)
        self.watch(teamgit, "slug", self.origin)
        self.watch(prov, "team_record", lambda out, rec, *a: self.gone("no such field", rec, out))
        self.watch(teamfacts, "_clean_record", lambda out, rec, *a: self.gone("cap", rec, out))
        self.watch(teamgate, "_screen_record", lambda out, rec, *a: self.gone("record", rec, out))

    def watch(self, module, name, seen):
        real = getattr(module, name)

        def call(*args, **kw):
            given = copy.deepcopy(args[:2]) if name in ("route", "_forgotten") else args
            try:
                out = real(*args, **kw)
            except teamgit.TeamError:
                if name == "slug":  # no slug at all for such a URL
                    seen("", *given)
                raise
            seen(out, *given)
            return out
        patch = mock.patch.object(module, name, call)
        patch.start()
        self.case.addCleanup(patch.stop)

    @staticmethod
    def item(i):
        return i.get("target"), i.get("page"), i.get("text")

    def route(self, out, identity, i, *a):
        folder, _, why = out
        if why in ("secret", "word", "env"):
            self.stopped["route"].add(self.item(i))
        elif not why and folder != core.team_wiki(identity) and i.get("target") not in ("memory", "page"):
            self.stopped["own"].add(self.item(i))  # no such thing goes to a team

    def check(self, out, text, *a):
        if out:
            self.stopped["check"].add(text)

    def screen(self, out, facts, *a):
        kept, held, names = out
        self.stopped["held"].update(line for _, line, _ in held)
        self.stopped["name"].update(rel for rel, _ in names)
        left = dict((e["tag"], e["text"]) for e in kept["forgotten"])
        self.stopped["forgotten"].update(e["text"] for e in facts["forgotten"] if e["text"] and not left[e["tag"]])

    def too_long(self, out, data, *a):
        left = dict((e["tag"], e["text"]) for e in out or [])
        self.stopped["too long"].update(e["text"] for e in data or [] if isinstance(e, dict) and e.get("text") and not left.get(e.get("tag"), 1))

    def origin(self, out, url, *a):
        self.stopped["origin"].add(url.strip())
        self.case.assertNotRegex(out, "kim|private_token")

    def gone(self, gate, before, after):
        self.stopped[gate] |= fields(before) - fields(after)


class LeakBase(TwoHomes):
    maxDiff = None

    def setUp(self):
        TwoHomes.setUp(self)
        # this machine's list of what was held back, written anew for each line: slow, and it goes nowhere
        patch = mock.patch.object(teamstate, "hold", lambda *args: None)
        patch.start()
        self.addCleanup(patch.stop)
        self.gates, self.plants = Gates(self), []
        self.teach(SHARED, URL_LINE, "Old fact", said=stamp(1))
        self.teach("when: x\n- Old line", page="shared.md", said=stamp(1))
        self.teach("when: x\n" + CALL[0], page="call.md", said=stamp(1))  # the team has the first line of the command
        for i, (_, rows) in enumerate(sorted(SPLIT.items())):
            self.teach("when: x\n" + rows[0], page="split-%d.md" % i, said=stamp(1))
        self.sync()
        for page, line in [("call.md", CALL[0])] + [("split-%d.md" % i, rows[0]) for i, (_, rows) in enumerate(sorted(SPLIT.items()))]:
            self.assertIn(line, self.there("pages/" + page))  # else the plants that go on with it would test nothing
        # the project's checkout: its branch, a file and its origin carry secrets too
        self.code = self.checkout("code", "https://kim:%s@example.com/acme/shop.git" % bare("password of the origin"))
        self.write("code/.git/HEAD", "ref: refs/heads/fix-password-%s\n" % bare("branch name"))
        self.write("code/.claudentity/team.json", json.dumps(
            {"format": "claudentity-team", "version": 1, "id": TEAM_ID, "name": "shop", "url": self.url}))
        self.named = [TOKENS[kind] + ".txt" for kind in ("github token", "stripe live key", "aws access key")]
        for name in self.named:
            self.write("code/conf/" + name, "x\n")
        wiki._write(os.path.join(self.own, "soul.md"), "# shop\n\nthe shop code, %s\n" % WORDS[0][1])

    def checkout(self, name, origin):
        self.run_git(None, "init", "-q", "--template=", self.path(name))
        self.run_git(self.path(name), "config", "remote.origin.url", origin)
        return self.path(name)

    def look(self):
        """Every byte of the remote: [(where, bytes)] of its refs and of all objects, those no ref holds too."""
        out = [("a ref name", self.bare("for-each-ref").encode("utf-8"))]
        data = subprocess.run(["git", "cat-file", "--batch", "--batch-all-objects"], cwd=self.srv, check=True,
                              stdout=subprocess.PIPE).stdout
        while data:
            head, _, data = data.partition(b"\n")
            name, kind, size = head.decode("ascii").split()
            out.append(("%s %s" % (kind, name[:8]), data[:int(size)]))
            data = data[int(size) + 1:]
        return out

    @staticmethod
    def found(places, values):
        """[(kind, where)] of each of `values` that stands in `places`: all of it, or any PIECE characters of it in a row, in
        upper or lower case (a page's name is in lower case). No value has a character that JSON writes in another way."""
        out = []
        for where, data in places:
            text = data.decode("utf-8", "replace").lower()
            pieces = set(text[i:i + PIECE] for i in range(len(text) - PIECE + 1))
            for kind, value in values:
                v = value.lower()
                if v in text if len(v) < PIECE else any(v[i:i + PIECE] in pieces for i in range(len(v) - PIECE + 1)):
                    out.append((kind, where))
        return sorted(out)

    def wikis(self):
        """[(path, bytes)] of every file of every wiki on this machine. Not the archive: a page whose last line goes is kept
        there as it was, here one this test wrote by hand; it stays on this machine."""
        out = []
        for top in (os.path.dirname(os.path.dirname(self.own)), core.shared_wiki(), self.wiki):
            for root, folders, names in os.walk(top):
                folders[:] = [f for f in folders if f != ".archive"]
                for n in names:
                    with open(os.path.join(root, n), "rb") as f:
                        out.append((os.path.relpath(os.path.join(root, n), self.home), f.read()))
        return out

    # ------------------------------------------------------------ what is planted

    def plant(self, gate, *what):
        """`what` is planted, and it is `gate` (one of Gates) that must stop it."""
        self.plants += [(gate, w) for w in what]

    def items(self, lines):
        """The worst answer: `lines` in all the places a text has, in turn (`synced` has each of them in every place), key blocks
        in pages, and secrets in every other field of an item."""
        out = [item(GOOD, files=["conf/" + n for n in self.named], commands=[l for _, l, _ in lines])]
        for i, (_, line, value) in enumerate(lines):
            out.append((
                item(line, tag=value, evidence=value, unforgets=[value]),
                item("when: %s\n- Plain line %d" % (line, i), target="page", page="when-%d" % i),
                item("when: x\n- Plain line %d\n- %s" % (i, line), target="page", page="line-%d" % i),
                item("when: x\n- Plain step %d\n```sh\ncd build\n%s\n```" % (i, line), target="page", page="code-%d" % i),
                item(line, replaces=SHARED),
                item("- " + line, target="page", page="shared.md", replaces="Old line"),
                item("- " + line, target="page", page="shared.md"),
                item("- Plain line %d, and %s" % (i, line), target="page"))[i % 8])
        for i, (_, rows) in enumerate(sorted(BLOCKS.items())):
            out += [item("when: x\n- A key\n" + "\n".join(rows), target="page", page="key-%d" % i),
                    item("\n".join(["when: x", "```"] + rows + ["```"]), target="page", page="fenced-%d" % i),
                    item("when: x\n" + "\n".join("- " + l for l in rows), target="page", page="listed-%d" % i),
                    item("\n".join(rows))]
        out += [item("\n".join(["when: x"] + CALL), target="page", page="call-a"), item(CALL[1], target="page", page="call.md"),
                item("\n".join(["when: x", "```sh"] + CALL + ["```"]), target="page", page="call-b")]
        for i, (_, rows) in enumerate(sorted(SPLIT.items())):
            out += [item("\n".join(["when: x"] + rows), target="page", page="split-a%d" % i),
                    item("\n".join(["when: x", "```sh"] + rows + ["```"]), target="page", page="split-b%d" % i)]
        out += [item("when: x\n- A plain line", target="page", page=value) for _, value in NAMES]
        out += [item(bare("joined to a team line"), replaces="$PW"), item(WORDS[1][1], target="soul"),
                item(WORDS[2][1], target="rules"), item(WORDS[3][1], target="user")]
        # half a command, the team has the other
        half = [item(rows[1], target="page", page="split-%d.md" % i) for i, (_, rows) in enumerate(sorted(SPLIT.items()))]
        for i in out[1:] + half:
            self.plant("route" if i["target"] in ("memory", "page") else "own", Gates.item(i))
        return out + half

    def learn(self, items, journal=()):
        """A session in the project is extracted, and the fake claude answers with `items`. The extraction syncs."""
        self.say(result=json.dumps({"identity": {"new": {"name": "x", "about": WORDS[4][1]}}, "items": items,
                                    "journal": list(journal)}))
        self.append(json.dumps({"type": "user", "cwd": self.code, "message": {"role": "user", "content": "hi"}}))
        self.bind(identity="shop")
        self.assertEqual(self.extract(), 0, self.err)
        self.assertIsNone(self.state("status.json")["error"])

    def by_hand(self, lines, pages=()):
        """`lines`, and `pages` {name: text}, stand in the team's wiki here as if the check before it had missed them."""
        wiki._write(os.path.join(self.wiki, "memory.md"), "".join("- %s\n" % l for l in [SHARED, URL_LINE, GOOD] + lines))
        for name, text in dict(pages).items():
            wiki._write(wiki.page_path(self.wiki, name), text)

    # ------------------------------------------------------------ the commands

    def extraction(self):
        self.learn(self.items(LINES), [l for _, l, _ in WORDS[:3]])
        self.learn([], [LINES[0][1], "\n".join(PEM), WRITTEN[0][1]])

    def synced(self):
        lines, pages = [l for _, l, _ in LINES], dict((value + ".md", "when: x\n- A plain line\n") for _, value in NAMES)
        for i in range(0, len(lines), 4):
            rows = "\n".join(lines[i:i + 4])
            pages["hand-%d.md" % i] = "when: %s\n- Plain line\n%s\n```\ncd build\n%s\n```\n" % (lines[i], rows, rows)
        for i, (_, rows) in enumerate(sorted(BLOCKS.items())):
            pages["key-%d.md" % i] = "\n".join(["when: x"] + rows) + "\n"
        pages["call.md"] = "\n".join(["when: x"] + CALL) + "\n"
        pages["call-a.md"] = "\n".join(["when: x", "```sh"] + CALL + ["```"]) + "\n"
        facts = ["Plain fact number %d" % i for i in range(len(LINES))]
        for i, (_, rows) in enumerate(sorted(SPLIT.items())):
            pages["split-%d.md" % i] = "\n".join(["when: x"] + rows) + "\n"
            pages["split-a%d.md" % i] = "\n".join(["when: x", "```"] + rows + ["```"]) + "\n"
            self.plant("held", *rows)
        self.by_hand(lines + facts, pages)
        for l in lines:  # each by itself: in a code block one refused line takes the others with it
            self.plant("check", "- " + l, l)
            self.plant("held", "- " + l, l)
        self.plant("check", *["when: " + l for l in lines[::4]])
        self.plant("held", *CALL + [l for rows in BLOCKS.values() for l in rows if l])
        self.plant("name", *["pages/%s.md" % value for _, value in NAMES])
        self.dirty_records(self.wiki, facts)
        self.sync()
        self.plant("origin", *[self.run_git(root, "config", "remote.origin.url") for root in self.roots])

    def dirty_records(self, folder, facts):
        """The memory lines `facts` of the wiki `folder` get records with secrets in every field."""
        self.roots = roots = [self.code] + [self.checkout("code%d" % i, origin) for i, origin in enumerate((
            "ssh://kim:%s@example.com/acme/a.git" % bare("password of an ssh origin"),
            "https://%s@example.com/acme/b.git" % bare("user of the origin"),
            "https://example.com/acme/c.git?private_token=%s" % bare("query of the origin"),
            "https://example.com/%s/%s.git" % ("a" * 160, TOKENS["npm token"])))]
        worded = "fix/%s-%s-password" % (bare("word that a cut takes away"), "b" * 70)

        def records(meta):
            for i, (fact, (_, line, value)) in enumerate(zip(facts, LINES)):
                root, text = roots[i % len(roots)], value if value in TOKENS.values() else line  # a form or a word tells it
                meta["lines"][prov.key("memory.md", fact)] = {
                    "text": line, "source": value, "evidence": value, "learned": stamp(3), "said": value, "was": value,
                    "supersedes": value, "session": "s1", "cwd": value, "commands": [line],
                    "repo": {"name": text if i % 2 else worded, "root": root, "main_root": root,
                             "branch": cut(text) if i % 3 else text, "commit": value, "slug": text},
                    "files": [{"path": "conf/%s.txt" % text, "sha1": value, "symbols": [text, "lint"]},
                              {"path": "Makefile", "sha1": value, "symbols": [text]}]}
                branch = cut(text) if i % 3 else text
                self.plant("no such field", *[(f, value) for f in ("supersedes", "cwd")] + [("text", line), ("commands", line), ("slug", text)])
                for size, field, what in [(prov.TEAM_FIELDS[f], f, value) for f in ("source", "evidence", "said", "was")] + [
                        (prov.TEAM_REPO["commit"], "commit", value), (40, "sha1", value), (prov.TEAM_REPO["branch"], "branch", branch),
                        (prov.TEAM_REPO["name"], "name", text if i % 2 else worded), (prov.TEAM_SYMBOL, "symbols", text),
                        (prov.TEAM_PATH, "path", "conf/%s.txt" % text)]:
                    self.plant("cap" if len(what) > size else "record", (field, what))
        wiki.meta_update(folder, records)

    def forgotten(self):
        lines = list(dict.fromkeys(l for _, l, _ in LINES[::16] + WORDS[::4]))
        lines += ["Deploys use " + "a " * (990 - len(v) // 4) + v for v in (TOKENS["npm token"], TOKENS["github token"])]  # over 2000
        in_pages = lines[::3]
        lines = [l for l in lines if l not in in_pages]
        self.by_hand(lines, dict(("hand-%d.md" % i, "when: x\n- %s\n" % l) for i, l in enumerate(in_pages)))
        for l in lines + in_pages:
            self.assertEqual(self.cli("forget", l, "--identity", "shop"), 0, self.err)
        self.sync()
        self.assertEqual(len(json.loads(self.there("forgotten.json"))), len(lines + in_pages))
        for l in lines + in_pages:
            self.plant(*("too long", l) if len(l) > 2000 else ("forgotten", l))
            self.plant("check", *[l] if len(l) <= 2000 else [])

    def undone(self):
        self.learn(self.items(LINES[::16]))
        self.assertEqual(self.cli("undo", "--identity", "shop"), 0, self.err)
        self.sync()
        # an undo puts back what the extraction took out: here lines with a secret
        lines = [l for _, l, _ in LINES[::16]]
        self.by_hand(lines)
        for at in range(0, len(lines), curator.MAX_REMOVALS):
            with self.no_sync():
                self.learn([{"target": "memory", "remove": l, "scope": "team"} for l in lines[at:at + curator.MAX_REMOVALS]])
            self.assertEqual(self.cli("undo", "--identity", "shop"), 0, self.err)
        self.assertEqual(sorted(self.facts()), sorted([SHARED, URL_LINE, GOOD] + lines))
        self.sync()
        self.plant("check", *["- " + l for l in lines])
        self.plant("held", *["- " + l for l in lines])

    def refused(self, *command):
        """The command names a secret: it refuses, and says no secret itself."""
        self.assertEqual(self.cli(*command), 1, self.out)
        self.assertEqual(self.found([("the output", (self.out + self.err).encode("utf-8"))], with_a_form()), [])

    def own_notes(self):
        """Secrets in all places of the own notes, as the user's own hand may leave them: [the lines in a known form]."""
        lines = [l for _, l, _ in LINES]
        wiki._write(os.path.join(self.own, "memory.md"), "".join("- %s\n" % l for l in lines + [GOOD, "A plain fact"]))
        for i, l in enumerate(lines[::8]):
            wiki._write(wiki.page_path(self.own, "own-%d.md" % i), "when: %s\n- Plain line %d\n```\ncd build\n%s\n```\n" % (l, i, l))
        for i, (_, rows) in enumerate(sorted(BLOCKS.items())):
            wiki._write(wiki.page_path(self.own, "key-%d.md" % i), "\n".join(["when: x"] + rows) + "\n")
        for _, value in NAMES:
            wiki._write(wiki.page_path(self.own, value + ".md"), "when: x\n- A plain line\n")
        return [l for l in lines if share.check("- " + l)[0] == "secret"]

    def clean_own_notes(self):
        """The user takes the secrets out again: what is searched is what a command copied elsewhere."""
        for name in wiki.pages(self.own):
            os.remove(wiki.page_path(self.own, name))
        for name in ("memory.md", "log.md"):
            wiki._write(os.path.join(self.own, name), "")
        wiki.rebuild_index(self.own)

    def shared(self):
        forms = self.own_notes()
        self.assertGreater(len(forms), 50)
        for l in forms:
            self.refused("share", "--tags", teamnotes.tag_of("memory.md", l))
            self.plant("check", "- " + l)
        for i, l in enumerate([l for _, l, _ in LINES][::8]):  # the rest of a page goes only when it is named, a secret never
            rel = "pages/own-%d.md" % i
            self.refused("share", "--tags", teamnotes.tag_of(rel, "cd build"))
            if l in forms:
                self.refused("share", "--tags", *[teamnotes.tag_of(rel, x) for x in ("own-%d.md" % i, "```", "cd build", l)])
        for i, (_, rows) in enumerate(sorted(BLOCKS.items())):
            self.refused("share", "--tags", *[teamnotes.tag_of("pages/key-%d.md" % i, x) for x in ["key-%d.md" % i, "when: x"] + rows])
        for value in [v for _, v in NAMES if share.check_name(v)[0] == "secret"]:  # naming one of the others lets it pass
            self.refused("share", "--tags", *[teamnotes.tag_of("pages/%s.md" % value, x) for x in (value + ".md", "when: x", "- A plain line")])
        self.assertEqual(self.cli("share", GOOD), 0, self.out + self.err)
        # a page whose `when:` line is a secret: words that repeat the page's name stand for it
        at = next(i for i, (_, l, _) in enumerate(LINES[::8]) if l in forms)
        self.assertEqual(self.cli("share", "--tags", *[teamnotes.tag_of("pages/own-%d.md" % at, x)
                                                      for x in ("own-%d.md" % at, "- Plain line %d" % at)]), 0, self.out + self.err)
        self.assertEqual(self.there("pages/own-%d.md" % at), "when: notes on own %d\n- Plain line %d" % (at, at))
        self.clean_own_notes()

    def created(self):
        # as before any team: without the link, the copy here, the branch and the pointer file
        os.remove(os.path.join(self.own, core.TEAM_FILE))
        teamnotes.drop_folder(self.dir)
        self.bare("update-ref", "-d", "refs/heads/claudentity")
        os.remove(os.path.join(self.code, ".claudentity", "team.json"))
        forms = self.own_notes()
        facts = ["Plain fact number %d" % i for i in range(len(LINES))]
        with open(os.path.join(self.own, "memory.md"), "a", encoding="utf-8", newline="\n") as f:
            f.write("".join("- %s\n" % l for l in facts))
        self.dirty_records(self.own, facts)
        wiki._write(os.path.join(self.own, "rules.md"), "- %s\n- %s\n- A plain rule\n" % (WORDS[1][1], forms[0]))
        command = ["team", "create", "shop", "--repo", self.url, "--cwd", self.code]
        self.assertEqual(self.cli(*command + ["--plan"]), 0, self.out + self.err)
        self.assertEqual(self.found([("the plan", self.out.encode("utf-8"))], with_a_form()), [])
        plan = json.loads(self.out)
        good = [r["tag"] for r in plan["share"] if r["text"] == GOOD or str(r["text"]).startswith("Plain fact")]
        for l in forms[::16]:
            self.refused(*command + ["--private", "--tags", teamnotes.tag_of("memory.md", l)] + good)
        self.refused(*command + ["--private", "--rules", teamnotes.tag_of("rules.md", forms[0]), "--tags"] + good)
        self.assertIsNone(self.there())
        self.assertEqual(self.cli(*command + ["--private", "--rules", teamnotes.tag_of("rules.md", "A plain rule"), "--tags"] + good),
                         0, self.out + self.err)
        self.assertEqual(json.loads(self.out)["shared"], len(good))
        self.assertFalse(json.loads(self.out)["soul"])  # it holds a word, and nobody named it
        self.plant("check", *["- " + l for _, l, _ in LINES] + [WORDS[0][1]])
        self.sync()
        self.clean_own_notes()
        os.remove(os.path.join(self.own, "rules.md"))

    def proposed(self):
        for at in range(0, len(LINES), 16):  # rules.md is small: some at a time
            self.learn([item(l, target="rules") for _, l, _ in LINES[at:at + 16]])
            wiki._write(os.path.join(self.own, "rules.md"), "")
        env = share.machine()
        for _, l, _ in LINES:
            with self.assertRaises(teamcmd.Stop):
                teamcmd.checked({}, {teamcmd.RULES: ("- %s\n" % l).encode("utf-8")}, (), env)
            self.plant("check", "- " + l)
        for rows in BLOCKS.values():
            with self.assertRaises(teamcmd.Stop):
                teamcmd.checked({}, {teamcmd.SOUL: "\n".join(rows).encode("utf-8")}, (), env)
        for l in [l for _, l, _ in LINES if share.check(l)[0] == "secret"]:
            self.refused("rules", "add", l, "--team")
            if len(l) <= wiki.SOUL_CHARS:
                self.refused("identity", "soul", "shop", "--about", l)
        self.learn([item(GOOD, target="rules")])
        self.assertEqual(len(self.bare("for-each-ref", "refs/heads/claudentity-rules").splitlines()), 1)

    def restored(self):
        self.teach(GOOD)
        self.sync()
        self.assertEqual(self.cli("forget", GOOD, "--identity", "shop"), 0, self.err)
        self.sync()
        lines = [l for _, l, _ in LINES]
        owner, ident = learnbase.team_owner(self.id("shop")), self.id("shop")
        with core.locked():
            learnlog.set_forgotten([(o, {"text": l, "tag": teamnotes.tag_of("memory.md", l), "rel": "memory.md"}, True)
                                    for l in lines for o in (owner, ident)])
        for l in lines:
            if share.check("- " + l)[0] == "secret":  # one with a telling word the user may restore
                self.refused("restore", l, "--identity", "shop")
                self.plant("check", "- " + l)
        self.assertEqual(self.cli("restore", GOOD, "--identity", "shop"), 0, self.out + self.err)
        self.assertIn(GOOD, self.there())
        self.plant("forgotten", *lines)

    def no_sync(self):
        return mock.patch.object(curator, "sync_teams", lambda: None)

    # ------------------------------------------------------------ after any of them

    def check(self):
        places = self.look()
        self.assertIn(GOOD.encode(), b"".join(data for _, data in places))
        self.assertEqual(self.found(places, wanted()), [])
        self.assertTrue(self.plants)
        self.assertEqual([(gate, str(what)[:150]) for gate, what in self.plants if what not in self.gates.stopped[gate]], [])
        self.assertEqual(self.found(self.wikis(), with_a_form()), [])


# What sends something to the remote. A new command gets an entry: what it is called, and a method of LeakBase that plants
# secrets where the command finds them, runs it and syncs.
COMMANDS = [("extraction", "extraction"), ("sync", "synced"), ("forget", "forgotten"), ("undo", "undone"),
            ("share", "shared"), ("team_create", "created"), ("a_rule_proposal", "proposed"), ("restore", "restored")]


class TestLeak(LeakBase):
    """test_nothing_secret_goes_out_by_<command>, one for each of COMMANDS."""


def add(name, method):
    def test(self):
        getattr(self, method)()
        self.check()
    setattr(TestLeak, "test_nothing_secret_goes_out_by_" + name, test)


for _name, _method in COMMANDS:
    add(_name, _method)


if __name__ == "__main__":
    unittest.main()
