"""Team identities: merging two copies of a team's facts (a pure function), and syncing them through a repository."""
import io
import json
import os
import random
import subprocess
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

import test_team
from test_learn import LearnBase
import basic
import core
import curator
import extractor
import journals
import learnbase
import learnlog
import lookup
import prov
import team
import teamfacts
import teamgate
import teamgit
import teamstate
import wiki

TEAM_ID = test_team.TEAM_ID
# made-up secrets, in pieces: no scanner of this repository should take them for real ones
GITHUB = "ghp" + "_" + "a1B2" * 9
PEM = ["-----BEGIN " + "PRIVATE KEY-----", "MIIEvQIBADANBgkqhkiG9w0BAQEF", "AASCBKcwggSjAgEAAoIBAQC7",
       "-----END " + "PRIVATE KEY-----"]


def f(*memory, **kw):
    return dict({"memory": list(memory), "pages": {}, "lines": {}, "forgotten": []}, **kw)


def key(line, rel="memory.md"):
    return prov.key(rel, "- " + line)


def gone(line, time, rel="memory.md"):
    return {"tag": prov.key_tag(key(line, rel)), "text": line, "rel": rel, "time": time, "by": "Lee"}


def stamp(hour):
    return "2026-12-01T%02d:00:00Z" % hour


class TestMerge(unittest.TestCase):
    def test_both_sides_keep_what_they_added(self):
        self.assertEqual(teamfacts.merge(f("a"), f("a", "mine"), f("a", "theirs"))[0]["memory"], ["a", "theirs", "mine"])
        self.assertEqual(teamfacts.merge(f(), f("a", "b"), f("b", "c"))[0]["memory"], ["b", "c", "a"])

    def test_a_removal_on_either_side_holds(self):
        self.assertEqual(teamfacts.merge(f("a", "b", "c"), f("b", "c"), f("a", "b"))[0]["memory"], ["b"])

    def test_two_rewordings_of_one_line_keep_the_later_said(self):
        def new(line, hour, **kw):
            return f(line, lines={key(line): dict({"was": key("port 1"), "learned": stamp(hour)}, **kw)})
        for mine, theirs, left in ((new("port 2", 3), new("port 3", 4), ["port 3"]),
                                   (new("port 2", 5), new("port 3", 4), ["port 2"]),
                                   (new("port 2", 5, said=stamp(1)), new("port 3", 4), ["port 3"]),  # said before learned
                                   (new("port 2", 4), new("port 3", 4), ["port 3"])):
            got = teamfacts.merge(f("port 1"), mine, theirs)[0]
            self.assertEqual(got["memory"], left)
            self.assertEqual(list(got["lines"]), [key(left[0])])

    def test_a_page_changed_on_one_side(self):
        one, two = {"x.md": "when: x\n- one\n"}, {"x.md": "when: x\n- two\n"}
        for base, mine, theirs, left in ((one, two, one, two), (one, one, two, two), (one, {}, one, {}), (one, one, {}, {}),
                                         ({}, one, {}, one), ({}, {}, one, one), (one, two, two, two), (one, {}, {}, {})):
            got = teamfacts.merge(f(pages=base), f(pages=mine), f(pages=theirs))
            self.assertEqual((got[0]["pages"], got[1]), (left, []))

    def test_a_page_changed_on_both_sides_keeps_both_when_the_lines_are_apart(self):
        page = "when: x\n- one\n- two\n- three\n- four\n"
        got, lost = teamfacts.merge(f(pages={"x.md": page}), f(pages={"x.md": page.replace("one", "1")}),
                                    f(pages={"x.md": page.replace("four", "4")}))
        self.assertEqual(got["pages"], {"x.md": "when: x\n- 1\n- two\n- three\n- 4\n"})
        self.assertEqual(lost, [])

    def test_a_page_conflict_keeps_theirs_and_returns_my_lines(self):
        def page(*lines):
            return f(pages={"x.md": "when: x\n" + "".join("- %s\n" % l for l in lines)})
        got, lost = teamfacts.merge(page("one", "two"), page("mine", "two", "also mine"), page("theirs", "two"))
        self.assertEqual(got["pages"], page("theirs", "two", "also mine")["pages"])  # only "one" was changed by both
        self.assertEqual(lost, [("x.md", ["- mine"])])
        got, lost = teamfacts.merge(page("one"), page("one", "mine"), f())  # deleted there, changed here
        self.assertEqual((got["pages"], lost), ({}, [("x.md", ["- mine"])]))
        got, lost = teamfacts.merge(page("one"), f(), page("one", "theirs"))  # taken out here: what they added stays
        self.assertEqual((got["pages"], lost), (page("theirs")["pages"], []))
        got, lost = teamfacts.merge(page("one"), page("1"), page())  # taken out there, reworded here
        self.assertEqual((got["pages"], lost), ({}, [("x.md", ["- 1"])]))

    def test_lines_both_sides_added_at_one_place_are_all_kept(self):
        def page(*lines, **kw):
            return f(pages={"x.md": kw.get("when", "when: x") + "\n" + "".join("- %s\n" % l for l in lines)})
        for base, mine, theirs, left in (
                (page("one"), page("one", "mine"), page("one", "theirs"), page("one", "theirs", "mine")),
                (page("one"), page("one", "both", "mine"), page("one", "theirs", "both"), page("one", "theirs", "both", "mine")),
                (page("one"), page("one", "mine"), page("1"), page("1", "mine")),  # beside a line only they changed
                (page("one"), page("1"), page("one", "theirs"), page("1", "theirs")),  # ... or only I did
                (page("one", "two"), page("one", "two", "mine"), page("one"), page("one", "mine")),  # they took one out
                (f(), page("same", "mine"), page("same", "theirs"), page("same", "theirs", "mine"))):  # made on both sides
            got, lost = teamfacts.merge(base, mine, theirs)
            self.assertEqual((got["pages"], lost), (left["pages"], []))
            self.assertEqual(teamfacts.merge(theirs, got, got), (got, []))  # it settles
            self.assertEqual(teamfacts.merge(theirs, theirs, got), (got, []))
        marks = ("<<<<<<< mine", "=======", "||||||| base", ">>>>>>> theirs", "<" * 40)
        got, lost = teamfacts.merge(page("one"), page("one", *marks), page("one", "theirs"))
        self.assertEqual((got["pages"], lost), (page("one", "theirs", *marks)["pages"], []))
        bare = "when: x\n" + "\n".join(marks) + "\n"
        got, lost = teamfacts.merge(f(pages={"x.md": "when: x\n"}), f(pages={"x.md": bare}), page("theirs"))
        self.assertEqual((got["pages"], lost), ({"x.md": "when: x\n- theirs\n" + "\n".join(marks) + "\n"}, []))

    def test_blank_lines_and_code_blocks_both_sides_added_stay_whole(self):
        def page(*lines):
            return f(pages={"x.md": "when: x\n" + "".join(l + "\n" for l in lines)})
        make, test = ("```sh", "cd app", "make", "```"), ("```sh", "cd app", "make test", "```")
        block, tilde = ("```sh", "cd app", "```"), ("~~~", "```", "cd app", "~~~")
        for base, mine, theirs, left in (
                (("- a",), ("- a", "", "Mine"), ("- a", "", "Theirs"), ("- a", "", "Theirs", "", "Mine")),
                (("- a",), ("- a",) + make, ("- a",) + test, ("- a",) + test + make),
                (("- a",), ("- a", "- b") + make, ("- a", "- b") + test, ("- a", "- b") + test + make),
                (("- a",), ("- a", "cd app"), ("- a",) + make, ("- a",) + make + ("cd app",)),
                (("- a",), ("- a",) + tilde, ("- a",) + make, ("- a",) + make + tilde),
                (("- a",), ("- a",) + make, ("- b",), ("- b",) + make),  # beside a line only they changed
                (("- a",), ("- b",), ("- a",) + make, ("- b",) + make),  # ... or only I did
                (("- a",), make + ("- a",), ("- b",), make + ("- b",)),
                (("- a",), ("- a", "- b", "", "```", "x", "```"), ("- a", "- b"), ("- a", "- b", "", "```", "x", "```")),
                ((), make, test, test + make)):
            got, lost = teamfacts.merge(page(*base), page(*mine), page(*theirs))
            self.assertEqual((got["pages"], lost), (page(*left)["pages"], []))
            self.assertEqual(teamfacts.merge(page(*theirs), got, got), (got, []))  # it settles
            self.assertEqual(teamfacts.merge(page(*theirs), page(*theirs), got), (got, []))
        # a line they took out between my two additions does not come back
        got, lost = teamfacts.merge(page("- a", "- gone"), page(*(("- a", "- b", "- gone") + make)), page("- c"))
        self.assertEqual((got["pages"], lost), (page(*(("- c", "- b") + make))["pages"], []))
        # one block both changed is one line both changed: theirs stays, mine is left out whole
        mine, theirs = block[:2] + ("run", "```"), block[:2] + ("test", "```")
        got, lost = teamfacts.merge(page(*block), page(*mine), page(*theirs))
        self.assertEqual((got["pages"], lost), (page(*theirs)["pages"], [("x.md", list(mine))]))

    def merged(self, base, mine, theirs):
        """(the page's lines, my lines left out) of the merge of three pages given as lines."""
        got, lost = teamfacts.merge(*[f(pages={"x.md": "\n".join(("when: x",) + rows) + "\n"}) for rows in (base, mine, theirs)])
        return tuple(got["pages"].get("x.md", "").split("\n")[1:-1]), [l for _, rows in lost for l in rows]

    def test_a_line_one_side_took_out_never_comes_back(self):
        base, gone, moved = ("- a", "- P", "- b", "- c"), ("- a", "- b", "- c"), ("- a", "- b", "- P")
        self.assertEqual(self.merged(base, moved, gone), (("- a", "- b"), []))  # I moved it and took out another one
        self.assertEqual(self.merged(base, gone, moved), (("- a", "- b"), []))
        # in a code block it is the same line: mine is left out as a whole. Theirs stays whole: it is on the branch already
        wrapped = ("- a", "- b", "```", "make", "- P", "```", "- c")
        self.assertEqual(self.merged(base, wrapped, gone), (gone, ["```", "make", "- P", "```"]))
        self.assertEqual(self.merged(base, gone, wrapped), (wrapped, []))
        # I took out the page, they went on with it
        self.assertEqual(teamfacts.merge(f(pages={"x.md": "when: x\n- a\n- b\n"}), f(), f(pages={"x.md": "when: x\n- a\n- c\n"})),
                         (f(pages={"x.md": "when: x\n- c\n"}), []))

    def test_a_code_block_is_kept_held_or_taken_out_whole(self):
        old, new = ("```", "cd build", "make", "```"), ("```", "cd build", "rm -rf *", "```")
        a = ("- a",)
        self.assertEqual(self.merged(a + old, a, a + new), (a + new, []))  # I took it out, they edited it
        self.assertEqual(self.merged(a + old, a, a + old + new), (a + new, []))
        self.assertEqual(self.merged(a + old, a + new, a), (a, list(new)))  # they took it out, I edited it
        self.assertEqual(self.merged(a + old, a + old + new, a), (a, list(new)))  # my old one is as it was
        self.assertEqual(self.merged(a + old, a + old + ("cd build",), a), (a, ["cd build"]))
        # they took out the whole page: what is new in mine is held, a block as a whole
        self.assertEqual(teamfacts.merge(f(pages={"x.md": "when: x\n- a\n```\ncd build\nmake\n```\n"}),
                                         f(pages={"x.md": "when: x\n- a\n```\ncd build\nrm -rf *\n```\n"}), f()),
                         (f(), [("x.md", list(new))]))

    def test_a_code_block_i_took_out_leaves_the_one_beside_it_whole(self):
        old, new = ("```", "cd app", "", "old", "```"), ("```", "cd app", "", "make", "```")
        for theirs, left in ((old + new, ()), (new + old, ()), (old + ("- b",) + new, ("- b",))):
            whole = ("- a",) + (left + new)
            self.assertEqual(self.merged(("- a",) + old, ("- a",), ("- a",) + theirs), (whole, []))
            # the same by me: "cd app" is a line they took out
            self.assertEqual(self.merged(("- a",) + old, ("- a",) + theirs, ("- a",)),
                             (("- a",) + left, [l for l in new if l]))

    def test_random_merges_keep_the_rules(self):
        for seed in range(600):
            pages = RandomPages(seed)
            base = pages.page()
            mine, theirs = pages.change(base), pages.change(base)
            self.assertIsNone(wrong_merge(base, mine, theirs), (seed, base, mine, theirs))

    def test_a_when_line_changed_on_both_sides(self):
        def page(when, *lines):
            return f(pages={"x.md": "when: %s\n" % when + "".join("- %s\n" % l for l in lines)})
        got, lost = teamfacts.merge(page("x", "one"), page("mine", "one", "two"), page("theirs", "one"))
        self.assertEqual((got["pages"], lost), (page("theirs", "one", "two")["pages"], [("x.md", ["when: mine"])]))
        got, lost = teamfacts.merge(page("x", "one"), page("mine", "one"), page("x", "one", "two"))
        self.assertEqual((got["pages"], lost), (page("mine", "one", "two")["pages"], []))

    def test_what_a_stopped_sync_was_writing_is_no_change_of_mine(self):
        def page(*lines):
            return {"x.md": "when: x\n" + "".join("- %s\n" % l for l in lines)}
        base = f("a", "old", pages=page("p", "old"))
        came = f("a", "new", pages=page("p", "new"), forgotten=[gone("old", stamp(1))])
        # nothing written yet, all written, only the memory written; each with a line of mine
        for here, level in ((f("a", "old", "mine", pages=page("p", "old", "mine")), base),
                            (f("a", "new", "mine", pages=page("p", "new", "mine"), forgotten=came["forgotten"]), came),
                            (f("a", "new", "mine", pages=page("p", "old")), dict(base, memory=["a", "new"]))):
            self.assertEqual(teamfacts.level(base, here, came), level)
        self.assertEqual(teamfacts.level(base, f("new"), came), f("a", "new", pages=base["pages"]))  # what I took out stays my change

    def test_the_time_for_large_files_from_others_grows_with_their_size_only(self):
        def spent(n):
            rows = ["l%d" % i for i in range(n)]
            theirs = f(*rows, forgotten=[gone("l%d" % i, stamp(1)) for i in range(0, n, 2)])
            mine, new = f(*reversed(rows)), dict((key(r + " new"), {"was": key(r)}) for r in rows)
            # pages where the same lines stand again and again
            page = [l for i in range(n // 8) for l in ("- same", "", "- l%d" % i, "```", "make", "```", "- same", "- t%d" % (i % 9))]
            start = time.process_time()
            teamfacts._merge_rows(page, page[3:] + ["- mine"], page[:-5:] + page[::-1])
            got = teamfacts.merge(f(), mine, theirs)[0]
            teamgate.with_hidden(dict(got, memory=rows[1:]), theirs, {"memory.md": {0}})
            teamfacts.level(f(), mine, theirs)
            team.changes_between(f(*rows), f(*[r + " new" for r in rows], lines=new))
            return time.process_time() - start
        spent(100)
        self.assertLess(spent(16000), 9 * spent(4000))  # 4 times as much; 16 times when it grows with the square

    def test_hidden_lines_go_back_where_they_stood(self):
        for rows, left in (("abc", "axbyc"), ("ac", "axyc"), ("", "xy"), ("cab", "caxby"), ("axb", "axby"), ("abcn", "axbycn")):
            self.assertEqual("".join(teamfacts.put_back(list(rows), list("axbyc"), {1, 3})), left)

    def test_a_forgotten_fact_stays_gone_until_it_is_said_again_later(self):
        for hour, memory, left in ((3, [], 1), (4, [], 1), (5, ["a"], 0)):
            said = f("a", lines={key("a"): {"said": stamp(hour), "learned": stamp(9)}})
            for mine, theirs in ((said, f(forgotten=[gone("a", stamp(4))])), (f(forgotten=[gone("a", stamp(4))]), said)):
                got = teamfacts.merge(f(), mine, theirs)[0]
                self.assertEqual((got["memory"], len(got["forgotten"]), len(got["lines"])), (memory, left, len(memory)), hour)

    def test_a_forgotten_page_line_stays_gone_after_a_conflict(self):
        rel, rec = "pages/x.md", {"learned": stamp(1)}
        base = f(pages={"x.md": "when: x\n- one\n- two\n"}, lines={key("one", rel): rec, key("two", rel): rec})
        mine = f(pages={"x.md": "when: x\n- two\n"}, forgotten=[gone("one", stamp(4), rel)])
        theirs = f(pages={"x.md": "when: x\n- one\n- 2\n"}, lines={key("one", rel): rec})
        got, lost = teamfacts.merge(base, mine, theirs)
        self.assertEqual((got["pages"], lost, got["lines"]), ({"x.md": "when: x\n- 2\n"}, [], {}))

    def test_forgotten_entries_merge_by_tag(self):
        a, b, c = (gone(x, stamp(1)) for x in "abc")
        got = teamfacts.merge(f(forgotten=[a, b]), f(forgotten=[b, c]), f(forgotten=[a, b]))[0]["forgotten"]
        self.assertEqual(got, [b, c])  # a was taken off here
        again = dict(b, time=stamp(7))
        for mine, theirs in ((again, b), (b, again)):
            self.assertEqual(teamfacts.merge(f(), f(forgotten=[mine]), f(forgotten=[theirs]))[0]["forgotten"], [again])

    def test_records_follow_their_lines(self):
        one, two, k = {"learned": stamp(1)}, {"learned": stamp(2)}, key("a")
        for base, mine, theirs, left in (({}, one, two, one), (one, one, two, two), (one, two, one, two), ({}, None, two, two),
                                         (one, one, None, one)):
            sides = [f("a", lines={k: r} if r else {}) for r in (base, mine, theirs)]
            self.assertEqual(teamfacts.merge(*sides)[0]["lines"], {k: left})
        self.assertEqual(teamfacts.merge(f(), f("a", lines={key("b"): one}), f())[0]["lines"], {})

    def test_merging_twice_changes_nothing(self):
        m = f("a", "b", pages={"x.md": "when: x\n- one\n"}, lines={key("a"): {"learned": stamp(1)}},
              forgotten=[gone("z", stamp(1))])
        self.assertEqual(teamfacts.merge(m, m, m), (m, []))
        other = f("b", "c", pages={"x.md": "when: x\n- one\n- two\n"}, forgotten=[gone("a", stamp(2))])
        once = teamfacts.merge(m, other, m)[0]
        self.assertEqual(teamfacts.merge(m, once, once)[0], once)


class RandomPages(object):
    """Pages and changes to them, from few lines, so that the same ones meet again."""
    LINES = ["- a", "- b", "- c", "- d", "- e", "Text", "cd app", "make"]

    def __init__(self, seed):
        self.r, self.n = random.Random(seed), 0

    def new(self):
        """A line nobody has, or one of the few."""
        self.n += 1
        return "- new %d" % self.n if self.r.random() < 0.5 else self.r.choice(self.LINES)

    def unit(self):
        """A line, a blank one, or a code block."""
        kind = self.r.random()
        if kind < 0.6:
            return [self.new()]
        if kind < 0.75:
            return [""]
        mark = self.r.choice(["```", "```", "~~~"])
        return [mark + self.r.choice(["", "sh"])] + [self.r.choice(["cd app", "make", "", self.new()])
                                                     for _ in range(self.r.randint(1, 3))] + [mark]

    def page(self):
        return [self.unit() for _ in range(self.r.randint(0, 7))]

    def change(self, page):
        page = [list(u) for u in page]
        for _ in range(self.r.randint(1, 4)):
            at, what = self.r.randint(0, len(page)), self.r.random()
            if what < 0.4 or at == len(page):
                page.insert(at, self.unit())
            elif what < 0.65:
                del page[at]
            elif what < 0.75:
                page.insert(self.r.randint(0, len(page) - 1), page.pop(at))
            elif what < 0.8 and len(page[at]) == 1 and page[at][0]:
                page[at] = ["```"] + page[at] + ["```"]
            elif len(page[at]) > 2:  # in a code block
                i = self.r.randint(1, len(page[at]) - 2)
                page[at][i:i + self.r.randint(0, 1)] = [self.new()]
            else:
                page[at] = [self.new()]
        return page


def wrong_merge(base, mine, theirs):
    """What is wrong with the merge of three pages (lists of units), or None."""
    def lines(page):
        return [l for u in page for l in u]

    def said(rows):
        return set(l for l in rows if l.strip() and l[:3] not in ("```", "~~~"))

    def facts(page):  # a page without a line is none
        return f(pages={"x.md": ("when: x\n" + "\n".join(lines(page))).rstrip("\n") + "\n"} if page else {})

    def blocks(page):
        return [u for u in page if len(u) > 1]
    got, lost = teamfacts.merge(*[facts(p) for p in (base, mine, theirs)])
    out, mark = [], None
    for l in got["pages"].get("x.md", "when: x\n").rstrip("\n").split("\n")[1:]:
        if mark:
            out[-1].append(l)
            mark = None if l == mark else mark
        else:
            out.append([l])
            mark = l[:3] if l[:3] in ("```", "~~~") else None
    if mark:
        return "a code block is open"
    left_out = [l for _, some in lost for l in some]
    b, m, t, r = (said(lines(p)) for p in (base, mine, theirs, out))
    for l in r:
        if l in b and l not in t:
            return "they took %r out and it is back" % l
        if l in b and l not in m and [l] in out:
            return "I took %r out and it is back" % l
    for u in blocks(out):
        if u not in base + mine + theirs:
            return "the block %r is nobody's" % u
    for u in blocks(theirs):
        if u not in base and u not in out:
            return "their block %r is gone" % u
    for u in blocks(mine):
        held = [l for l in u if l.strip()]
        if u not in base and u not in out and not any(left_out[i:i + len(held)] == held for i in range(len(left_out))):
            return "my block %r is gone" % u
    if m - b - r - set(left_out):
        return "my %r is gone" % (m - b - r - set(left_out))
    if t - b - r:
        return "their %r is gone" % (t - b - r)
    their = facts(theirs)
    if teamfacts.merge(their, got, their) != (got, []) or teamfacts.merge(their, got, got) != (got, []):
        return "it does not settle"


class TestTeamRecord(unittest.TestCase):
    def test_what_a_teammate_gets_of_a_record(self):
        rec = prov.record("x", {"source": "extract", "session": "s-77", "evidence": "user", "said": stamp(1),
                                "learned": stamp(2), "commands": ["make check"], "cwd": "/w/shop/src",
                                "repo": {"name": "shop", "root": "/w/shop", "commit": "c0", "branch": None, "main_root": "/w/shop"}})
        rec.update(supersedes=key("old"), files=[{"path": "a.py", "size": 1, "mtime": 2.0, "sha1": "ab", "symbols": ["f_x"]}])
        got = prov.team_record(rec, "Kim", "example.com/acme/shop")
        self.assertEqual(got, {"source": "extract", "evidence": "user", "said": stamp(1), "learned": stamp(2), "by": "Kim",
                               "was": key("old"), "repo": {"name": "shop", "commit": "c0", "slug": "example.com/acme/shop"},
                               "files": [{"path": "a.py", "sha1": "ab", "symbols": ["f_x"]}]})
        self.assertNotIn("repo", prov.team_record({"learned": stamp(1)}, "Kim", "example.com/acme/shop"))


class TwoHomes(test_team.GitBase, LearnBase):
    """Two computers, a (Kim's) and b (Lee's), each with identity shop linked to the team of one remote."""

    def setUp(self):
        LearnBase.setUp(self)
        self.git_setup()
        self.homes = {}
        for who, name in (("b", "Lee"), ("a", "Kim")):
            self.homes[who] = self.path("home-" + who)
            os.makedirs(self.homes[who])
            self.write("git-" + who, "[user]\n\tname = %s\n" % name)
            self.use(who)
            self.add_identity("shop", "the shop code")
            core.write_json_atomic(os.path.join(self.own, ".team"), {
                "team": TEAM_ID, "url": self.url, "name": "shop", "auto": True, "roots": []})

    def use(self, who):
        self.home = self.homes[who]
        os.environ["CLAUDENTITY_HOME"] = self.home
        os.environ["GIT_CONFIG_GLOBAL"] = self.path("git-" + who)

    @property
    def own(self):
        return core.identity_wiki_path("shop")

    @property
    def dir(self):
        return core.team_dir(self.id("shop"))

    @property
    def wiki(self):
        return os.path.join(self.dir, "wiki")

    def state(self, name, default=None):
        return core.read_json(os.path.join(self.dir, name), default)

    def sync(self, who=None, error=None, **want):
        """Sync at home `who` (the one in use when None)."""
        if who:
            self.use(who)
        got = team.sync("shop")
        if error:
            self.assertIn(error, got["error"] or "no error")
        else:
            self.assertIsNone(got["error"])
        self.assertEqual(dict((k, got[k]) for k in want), want)
        return got

    def teach(self, *lines, **info):
        """The curator writes memory lines (or with `page` a page's) into the team's wiki."""
        page, folder = info.pop("page", None), self.wiki
        info = dict({"source": "extract", "session": "s-local", "evidence": "user", "learned": stamp(1)}, **info)

        def write():
            for l in lines:
                if page:
                    curator.put_page(folder, page, l)
                else:
                    wiki.memory_add(folder, "memory", l, "learn", dup_ok=True)
        with core.locked():
            curator.tracked(folder, info, write)

    def reword(self, page, old, new):
        with core.locked():
            curator.tracked(self.wiki, {"source": "extract", "session": "s-local", "learned": stamp(2)},
                            lambda: wiki.patch(self.wiki, page, old, new, "learn", dup_ok=True))

    def drop(self, *lines):
        with core.locked():
            for l in lines:
                curator.remove_item(self.wiki, {"target": "memory", "remove": l})

    def facts(self, who=None):
        if who:
            self.use(who)
        return wiki.memory_entries(self.wiki)

    def page(self, name, folder=None):
        return wiki.read_text(wiki.page_path(folder or self.wiki, name))

    def there(self, path="memory.md"):
        """A file of the facts branch, or None."""
        try:
            return self.bare("show", "claudentity:" + path)
        except subprocess.CalledProcessError:
            return None

    def everything(self):
        """Every object and commit message the remote holds."""
        ids = "\n".join(l.split()[0] for l in self.bare("rev-list", "--objects", "--all").splitlines())
        return subprocess.run(["git", "cat-file", "--batch"], cwd=self.srv, check=True, stdout=subprocess.PIPE,
                              input=ids.encode("ascii")).stdout.decode("utf-8", "replace")

    def push_files(self, files, keep=True):
        """Somebody's own push to the facts branch. `keep` False: the branch is rewritten, its history gone."""
        other = self.remote_at("hand", author="Hand")
        other.fetch()
        if not keep:
            self.bare("update-ref", "-d", "refs/heads/claudentity")
        other.push(other.commit(files, other.facts_commit() if keep else None, keep, "by hand"), "claudentity")

    def push_main(self, files):
        """A merge to the default branch."""
        other = self.remote_at("hand-main")
        other.fetch()
        files = dict((k, v if v is None else v.encode("utf-8")) for k, v in files.items())
        other.push(other.commit(files, other.default_commit(), True, "merged"), "main")

    def received(self):
        return [r["text"] for r in self.learned() if r.get("wiki") == "team" and r["session"] is None]


class TestSync(TwoHomes):
    def test_what_a_learned_b_knows(self):
        self.sync("b")
        self.bind(identity="shop", seen=learnlog.learned_size())
        self.use("a")
        self.teach("Start the database before the tests", said=stamp(1))
        self.teach("when: before a release\n- Tag the commit", page="release.md")
        self.sync(pushed=2, pulled=0, held=0)
        self.assertEqual(self.bare("log", "-1", "--format=%an|%s%b", "claudentity"), "Kim|claudentity: sync [skip ci]")
        self.sync("b", pulled=2, pushed=0)
        self.assertEqual(self.facts(), ["Start the database before the tests"])
        self.assertIn("release.md: before a release", core.memory_snapshot("shop"))
        out = []
        for _ in range(2):
            got = io.StringIO()
            with redirect_stdout(got):
                basic.prompt_context("s1")
            out.append(got.getvalue())
        self.assertEqual(out[0].count("Start the database before the tests"), 1)
        self.assertEqual(out[1], "")
        self.cli("why", "Start the database", "--identity", "shop")
        self.assertIn("by Kim", self.out)
        self.assertEqual([(r["wiki"], r["by"], r["session"]) for r in self.learned()], [("team", "Kim", None)] * 2)
        self.sync(pulled=0, pushed=0)
        self.assertEqual(len(self.learned()), 2)
        status = self.state("status.json")
        self.assertEqual((status["error"], status["told"]), (None, False))
        self.assertTrue(status["synced"])

    def test_pushes_at_the_same_time_lose_nothing(self):
        self.sync("a")
        self.sync("b")
        self.teach("Lee's fact")
        self.use("a")
        self.teach("Kim's fact")
        real, seen = teamgit.Remote.push, []

        def push(remote, commit, branch):
            if not seen:
                seen.append(1)
                self.sync("b", pushed=1)
                self.use("a")
            return real(remote, commit, branch)
        with mock.patch.object(teamgit.Remote, "push", push):
            self.sync("a", pushed=1, pulled=1)
        self.assertEqual(self.facts(), ["Lee's fact", "Kim's fact"])
        self.sync("b", pulled=1, pushed=0)
        self.assertEqual(self.facts(), ["Lee's fact", "Kim's fact"])

    def test_others_who_push_every_time(self):
        self.teach("Kim's fact")
        with mock.patch.object(teamgit.Remote, "push", side_effect=teamgit.Rejected("first")) as push:
            self.sync(error="next sync")
        self.assertEqual(push.call_count, 3)
        self.sync(pushed=1)

    def test_what_a_forgot_leaves_b_and_bs_journal(self):
        fact = "The staging host is quartz"
        self.teach(fact, "Other fact")
        self.sync("a")
        self.sync("b")
        tag = prov.fact_tag("memory.md", fact)
        lines = ["Pinged it [f:%s]" % tag, fact, "Fixed the importer"]
        with core.locked():
            for ident in (self.id("shop"), learnbase.SHARED, None):
                journals.write_journal(ident, {"session": "s9", "journal": lines})
        self.use("a")
        self.assertEqual(self.cli("forget", "quartz", "--identity", "shop"), 0, self.err)
        self.sync("a", pushed=1)
        self.sync("b", pulled=1)
        self.assertEqual(self.facts(), ["Other fact"])
        text = [core.wiki.read_text(p) for p in journals.journal_files(self.id("shop"))]
        mine = [t for t in text if "Pinged" not in t]
        self.assertEqual((len(text), len(mine)), (3, 1))  # this identity's own journal only
        self.assertIn(fact, mine[0])  # by the tag only
        self.assertIn("Fixed the importer", mine[0])
        self.assertEqual([(e["text"], e["rel"], e["by"]) for e in learnlog.forgotten(learnbase.team_owner(self.id("shop")))],
                         [(fact, "memory.md", "Kim")])
        self.assertEqual(learnlog.forgotten(self.id("shop")), [])
        self.assertIn("- %s [f:%s]" % (fact, tag), extractor.build_prompt({"identity": self.id("shop")}, "user: hi"))
        self.assertEqual(self.learned()[-1]["text"], "removed: " + fact)
        self.assertEqual(learnlog.newest_learned(9)[self.id("shop")], ["Other fact"])

    def test_the_same_line_learned_by_both_settles(self):
        self.teach("Same fact", learned=stamp(1))
        self.use("b")
        self.teach("Same fact", learned=stamp(2))
        self.sync("a")
        self.sync("b")
        self.sync("a")
        commit = self.bare("rev-parse", "claudentity")
        for who in "abab":
            self.sync(who, pushed=0, pulled=0)
        self.assertEqual(self.bare("rev-parse", "claudentity"), commit)
        self.assertEqual(self.facts("a"), ["Same fact"])

    def test_steps_both_add_to_a_page_are_kept_and_settle(self):
        self.teach("when: before a release\n- Tag the commit", page="release.md")
        self.sync("a")
        self.sync("b")
        self.teach("- Lee's step", page="release.md")
        self.sync(pushed=1)
        self.use("a")
        self.teach("- Kim's step", page="release.md")
        self.sync(held=0, pushed=1, pulled=1)
        self.sync("b", held=0, pushed=0, pulled=1)
        commit = self.bare("rev-parse", "claudentity")
        for who in "ab":
            self.sync(who, held=0, pushed=0, pulled=0)
            self.assertEqual(self.page("release.md"), "when: before a release\n- Tag the commit\n- Lee's step\n- Kim's step\n")
        self.assertEqual(self.bare("rev-parse", "claudentity"), commit)

    def test_a_page_conflict_goes_to_my_own_page(self):
        self.teach("when: before a release\n- Tag the commit", page="release.md")
        self.sync("a")
        self.sync("b")
        self.reword("release.md", "Tag the commit", "Lee's step")
        self.sync()
        self.use("a")
        self.reword("release.md", "Tag the commit", "Kim's step")
        self.sync("a", held=1)
        self.assertEqual(self.page("release.md"), "when: before a release\n- Lee's step\n")
        self.assertEqual(self.page("release.md", self.own), "when: before a release\n- Kim's step\n")
        self.assertEqual([(h["rel"], h["text"], h["why"]) for h in self.state("held.json")],
                         [("pages/release.md", "Kim's step", "conflict")])
        self.assertEqual(prov.lines(self.own)[key("Kim's step", "pages/release.md")]["session"], "s-local")
        self.assertNotIn("Kim's step", self.everything())

    def test_a_key_block_in_a_page_conflict_is_not_written_to_my_own_page(self):
        self.teach("when: signing\n- Sign it", page="keys.md")
        self.sync("a")
        self.push_files({"pages/keys.md": b"when: signing\n- Lee's step\n"})
        wiki._write(wiki.page_path(self.wiki, "keys.md"), "when: signing\n" + "\n".join(PEM) + "\n- Then ship\n")
        self.sync(held=5)
        self.assertEqual(self.page("keys.md", self.own), "when: signing\n- Then ship\n")
        self.assertEqual([(h["text"], h["why"]) for h in self.state("held.json")],
                         [(None, "secret")] * 4 + [("Then ship", "conflict")])

    def test_offline_keeps_the_change_for_the_next_sync(self):
        self.teach("First fact")
        self.sync()
        self.teach("Second fact")
        os.rename(self.srv, self.path("away.git"))
        got = self.sync(error="git", pushed=0)
        self.assertEqual(self.state("status.json")["error"], got["error"])
        self.assertTrue(self.state("status.json")["synced"])
        self.assertEqual(self.facts(), ["First fact", "Second fact"])
        os.rename(self.path("away.git"), self.srv)
        self.sync(pushed=1)
        self.assertEqual(self.there(), "- First fact\n- Second fact")

    def test_a_fact_written_during_a_sync_survives(self):
        self.teach("Fact 1")
        self.sync()
        self.teach("Fact 2")
        fetch, push, n = teamgit.Remote.fetch, teamgit.Remote.push, [2]

        def during(real):
            def call(*a):
                n[0] += 1
                self.teach("Fact %d" % n[0])  # takes the records lock: no network call holds it
                return real(*a)
            return call
        with mock.patch.object(teamgit.Remote, "fetch", during(fetch)), mock.patch.object(teamgit.Remote, "push", during(push)):
            self.sync(pushed=2)
        self.assertEqual(self.facts(), ["Fact 1", "Fact 2", "Fact 3", "Fact 4"])
        self.sync(pushed=1)
        self.assertEqual(len(self.there().splitlines()), 4)

    def test_no_git_that_may_reach_the_network_runs_under_the_records_lock(self):
        self.teach("Fact 1")
        real, held = core.run_timed, []

        def run(argv, *a, **kw):
            held.extend(x for x in argv if core.holds("records") and x in ("fetch", "ls-remote", "push", "cat-file"))
            return real(argv, *a, **kw)
        with mock.patch.object(core, "run_timed", run):
            self.sync()
        self.assertEqual(held, [])

    def test_an_unlinked_identity_never_syncs(self):
        os.remove(os.path.join(self.own, ".team"))
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("a process")):
            self.sync(pulled=0, pushed=0, held=0)
            self.assertIsNone(team.sync("nobody")["error"])
        self.assertFalse(os.path.exists(self.dir))

    def test_a_sync_never_raises(self):
        self.teach("Quartz fact")
        with mock.patch.object(teamfacts, "merge", side_effect=ValueError("Quartz fact")):
            got = self.sync(error="ValueError")
        self.assertNotIn("Quartz", got["error"])
        with core.locked("team-" + self.id("shop")), mock.patch.object(teamstate, "LOCK_WAIT", 0):
            self.sync(error="lock")
        with mock.patch.object(teamstate, "RECORDS_WAIT", 0), \
                mock.patch.object(teamgit.Remote, "fetch", lambda remote: core.try_lock("records")):
            self.sync(error="lock")
        core.unlock("records")
        self.sync(pushed=1)


class TestTeamForget(test_team.LinkedBase):
    def setUp(self):
        test_team.LinkedBase.setUp(self)
        self.owner = learnbase.team_owner(self.id("shop"))
        patch = mock.patch.object(teamgit, "user_name", lambda cwd: "Kim")
        patch.start()
        self.addCleanup(patch.stop)

    def test_forget_of_a_team_line(self):
        tag = prov.fact_tag("memory.md", self.DB)
        journals.write_journal(self.id("shop"), {"session": "s9", "journal": ["Ran it [f:%s]" % tag, "Other"]})
        self.assertEqual(self.cli("forget", "Start the database", "--identity", "shop"), 0, self.err)
        got = json.loads(self.out)
        self.assertEqual((got["removed"], got["journal_removed"], got["team"]), (self.DB, 1, True))
        self.assertEqual((wiki.memory_entries(self.team), prov.lines(self.team)), ([], {}))
        entry = learnlog.forgotten(self.owner)[0]
        self.assertEqual(dict(entry, time=None), {"tag": tag, "text": self.DB, "rel": "memory.md", "by": "Kim", "time": None})
        self.assertEqual(learnlog.forgotten(self.id("shop")), [])
        self.assertIn("My db port is 5433", self.memory("shop"))
        self.assertEqual(self.cli("forget", "Tag the commit", "--identity", "shop"), 0, self.err)
        self.assertEqual(wiki.pages(self.team), [])
        self.assertEqual(learnlog.forgotten(self.owner)[1]["rel"], "pages/release.md")

    def test_a_teams_forgetting_hides_lines_of_its_own_identity_only(self):
        self.add_identity("other", "another project")
        tag, mine = prov.fact_tag("memory.md", "Fact"), prov.fact_tag("memory.md", "My own")
        names = dict(core.identities(), shared=learnbase.SHARED, unbound=None)
        for name, ident in names.items():
            journals.write_journal(ident, {"session": "s9", "journal": ["%s used it [f:%s]" % (name, tag), "%s kept it" % name,
                                                                        "%s dropped it [f:%s]" % (name, mine)]})
        learnlog.set_forgotten([(self.owner, {"text": "Fact", "tag": tag, "rel": "memory.md"}, True),
                                (learnbase.SHARED, {"text": "My own", "tag": mine}, True)])
        text = "\n".join(d.text for d in lookup.recall_docs(list(core.identities()), unbound=True))
        self.assertEqual([n for n in names if "%s used it" % n not in text], ["shop"])
        self.assertEqual([n for n in names if "%s kept it" % n not in text], [])
        self.assertEqual([n for n in names if "%s dropped it" % n in text], [])  # this machine's own list: every journal

    def test_undo_after_it_puts_the_teams_line_back(self):
        self.own("shop", "Older note")
        record = wiki.load_meta(self.team)["lines"]
        self.assertEqual(self.cli("forget", "Older note", "--identity", "shop"), 0, self.err)
        self.assertEqual(self.cli("forget", "Start the database", "--identity", "shop"), 0, self.err)
        self.assertEqual(self.cli("undo", "--identity", "shop"), 0, self.err)
        self.assertEqual((wiki.memory_entries(self.team), wiki.load_meta(self.team)["lines"]), ([self.DB], record))
        self.assertEqual(learnlog.forgotten(self.owner), [])
        self.assertNotIn("Older note", self.memory("shop"))  # never the older change in its place

    def test_a_forget_that_fails_leaves_nothing_half_done(self):
        def files():
            return [wiki.read_text(os.path.join(self.team, r)) for r in ("memory.md", ".meta.json")]
        before, log = files(), self.learned()
        with mock.patch.object(curator, "remove_item", side_effect=wiki.WikiError("refused")):
            self.assertEqual(self.cli("forget", "Start the database", "--identity", "shop"), 1)
        self.assertEqual((learnlog.forgotten(self.owner), files(), self.learned()), ([], before, log))

    def test_what_i_shared_today(self):
        now, ident = wiki.stamp(), self.id("shop")
        core.write_json_atomic(os.path.join(core.team_dir(ident), "base.json"),
                               {"commit": "0" * 40, "facts": f("a", "b", "theirs", pages={"x.md": "when: x\n- step\n"})})
        os.makedirs(learnbase.learn_dir(), exist_ok=True)
        rows = [{"text": "a", "wiki": "team", "session": "s1"}, {"text": "held", "wiki": "team", "session": "s1"},
                {"text": "step", "wiki": "team", "session": "s1", "key": key("step", "pages/x.md")},
                {"text": "mine", "session": "s1"}, {"text": "theirs", "wiki": "team", "session": None, "by": "Lee"}]
        with io.open(learnlog.learned_path(), "w", encoding="utf-8") as h:
            for r in rows:
                h.write(json.dumps(dict({"key": key(r["text"])}, time=now, identity=ident, target="memory", **r)) + "\n")
        self.cli("learned", "--json", "--identity", "shop")
        got = json.loads(self.out)
        self.assertEqual((got["today"], got["shared"], len(got["lines"])), (4, 2, 5))


if __name__ == "__main__":
    unittest.main()
