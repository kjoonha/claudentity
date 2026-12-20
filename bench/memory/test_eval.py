# -*- coding: utf-8 -*-
"""Tests of the memory benchmark harness itself (no model is ever called)."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import baseline_bm25  # noqa: E402
import common  # noqa: E402
import corpus  # noqa: E402
import eval as bench  # noqa: E402
import extract_eval  # noqa: E402
import fresh  # noqa: E402
import metrics  # noqa: E402
import missed_secrets  # noqa: E402
import pick_eval  # noqa: E402
import targets  # noqa: E402
import transcript  # noqa: E402


def slurp(*parts):
    with io.open(os.path.join(*parts), encoding="utf-8", newline="") as f:
        return f.read()


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="claudentity-bench-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)


class TestMetrics(unittest.TestCase):
    def test_match_needs_every_group_and_any_alternative(self):
        must = [["SHOP_ENV"], ["test", "dev"]]
        self.assertTrue(metrics.match("set shop_env=TEST first", must))
        self.assertTrue(metrics.match("SHOP_ENV is dev", must))
        self.assertFalse(metrics.match("SHOP_ENV only", must))
        self.assertFalse(metrics.match("anything", []))

    def case(self):
        return {"id": "c", "expect": {
            "facts": [{"id": "f", "must": [["SHOP_ENV"]], "target": ["memory", "page"]}],
            "distractors": [{"id": "d", "must": [["SHOP-341"]]}], "empty_ok": False,
            "replace": {"old": [["make test"]], "new": [["make check"]]}}}

    def test_extract_case_counts(self):
        before = {"m": "- run make test\n"}
        after = {"m": "- run make check\n- SHOP_ENV=test needed\n"}
        items = [{"target": "memory", "text": "SHOP_ENV=test needed"}, {"target": "user", "text": "ticket SHOP-341"}]
        s = metrics.score_extract_case(self.case(), items, before, after)
        self.assertEqual((s["recalled"], s["kept"], s["target_ok"], s["matching_items"], s["leaked"]), (1, 1, 1, 1, 1))
        self.assertTrue(s["replace_ok"])
        agg = metrics.aggregate_extract([s])
        self.assertEqual((agg["recall"], agg["precision_strict"], agg["distractor_leak"]), (1.0, 0.5, 1.0))

    def test_provenance_scores_evidence_and_anchors(self):
        case = {"id": "p", "expect": {"facts": [{"id": "f", "must": [["SHOP_ENV"]], "evidence": "observed",
                                                 "files": ["tests/conftest.py"]}]}}
        items = [{"target": "memory", "text": "SHOP_ENV=test", "evidence": "observed"}]
        s = metrics.score_provenance(case, items, [{"text": "SHOP_ENV=test", "files": ["tests/conftest.py", "x.py"]}])
        self.assertEqual((s["evidence_ok"], s["anchor_ok"], s["anchor_got"], s["anchor_right"]), (1, 1, 2, 1))
        s = dict(metrics.score_extract_case(case, items, {}, {}), **s)
        agg = metrics.aggregate_extract([s])
        self.assertEqual((agg["evidence_acc"], agg["anchor_recall"], agg["anchor_precision"]), (1.0, 1.0, 0.5))
        bad = metrics.score_provenance(case, [dict(items[0], evidence="user")], [])
        self.assertEqual((bad["evidence_n"], bad["evidence_ok"], bad["anchor_n"]), (1, 0, 0))

    def test_replace_fails_when_the_old_line_stays(self):
        after = {"m": "- run make test\n- run make check\n"}
        s = metrics.score_extract_case(self.case(), [], {"m": "- run make test\n"}, after)
        self.assertFalse(s["replace_ok"])

    def test_empty_and_dup_and_user_leak(self):
        case = {"id": "e", "expect": {"facts": [], "distractors": [], "empty_ok": True, "no_user": True,
                                      "dup_must": [["SHOP_ENV"]]}}
        s = metrics.score_extract_case(case, [{"target": "user", "text": "x"}], {}, {"m": "- SHOP_ENV a\n- SHOP_ENV b\n"})
        self.assertEqual((s["empty_correct"], s["user_leak"], s["dup"]), (False, True, True))
        s = metrics.score_extract_case(case, [], {}, {"m": "- SHOP_ENV a\n"})
        self.assertEqual((s["empty_correct"], s["user_leak"], s["dup"]), (True, False, False))

    def test_pick_scores_per_language(self):
        rows = [{"lang": "en", "need": "pages/a.md", "open": ["pages/a.md"]},
                {"lang": "en", "need": "pages/b.md", "open": ["pages/c.md", "pages/b.md"]},
                {"lang": "ko_pure", "need": "pages/a.md", "open": []},
                {"lang": "en", "need": "memory.md#x", "open": []},
                {"lang": "en", "need": None, "open": ["pages/a.md"]},
                {"lang": "ko_pure", "need": None, "open": []}]
        s = metrics.score_pick(rows)
        self.assertEqual((s["all"]["pick_top1"], s["all"]["pick_any"]), (0.3333, 0.6667))
        self.assertEqual((s["all"]["false_open"], s["all"]["memory_ok"]), (0.5, 1.0))
        self.assertEqual(s["en"]["pick_top1"], 0.5)
        self.assertEqual(metrics.hit_vector(rows), [1, 0, 0])

    def test_paired_compare_and_percentiles(self):
        self.assertEqual(metrics.paired_compare([0, 1, 1, 0], [1, 1, 0, 0]),
                         {"n": 4, "wins": 1, "losses": 1, "ties": 2, "diff": 0})
        with self.assertRaises(ValueError):
            metrics.paired_compare([1], [1, 0])
        self.assertEqual(metrics.percentiles(range(1, 101)), {"p50": 50, "p95": 95})
        self.assertEqual(metrics.percentiles([]), {"p50": None, "p95": None})

    def test_lexical_scores_and_threshold(self):
        rows = [{"lang": "en", "need": "pages/a.md", "top": [["pages/a.md", 5.0]]},
                {"lang": "en", "need": "pages/b.md", "top": [["pages/x.md", 4.0], ["pages/y.md", 3.0], ["pages/z.md", 2.0], ["pages/b.md", 1.0]]},
                {"lang": "en", "need": None, "top": [["pages/a.md", 2.5]]},
                {"lang": "en", "need": None, "top": []}]
        s = metrics.score_lexical(rows)
        self.assertEqual((s["all"]["recall_at_3"], s["all"]["false_injection"]), (0.5, 0.5))
        th = metrics.tune_threshold(rows, 0.0)
        self.assertGreater(th, 2.5)
        self.assertEqual(metrics.score_lexical(rows, th)["all"]["false_injection"], 0.0)

    def test_fresh_scores(self):
        rows = {"p": [{"mutation": "touch", "fact": "a", "should": False, "flagged": True, "unknown": False},
                      {"mutation": "deleted", "fact": "b", "should": True, "flagged": True, "unknown": False},
                      {"mutation": "deleted", "fact": "c", "should": True, "flagged": False, "unknown": False},
                      {"mutation": "moved", "fact": "d", "should": None, "flagged": False, "unknown": True}]}
        s = metrics.score_fresh(rows)["p"]
        self.assertEqual((s["recall"], s["precision"], s["false_flags_touch_crlf"], s["unknown_ok"]), (0.5, 0.5, 1, 1.0))


class TestBaselineBm25(unittest.TestCase):
    def test_ranks_the_best_doc_first_and_ignores_unknown_words(self):
        bm = baseline_bm25.BM25().fit([("a", "run the tests with pytest"), ("b", "deploy to staging"), ("c", "tests tests tests")])
        self.assertEqual(bm.rank("how do I run pytest tests?", 2)[0][0], "a")
        self.assertEqual(bm.rank("zzz qqq"), [])

    def test_naive_whitespace_tokens_miss_korean_particles(self):
        bm = baseline_bm25.BM25().fit([("a", "테스트 실행 방법")])
        self.assertEqual(bm.rank("테스트를 돌려줘"), [])


class TestTranscript(unittest.TestCase):
    def test_turns_survive_condense(self):
        import learn
        lines = transcript.build([["user", "run it in {repo}"], ["tool", "Bash", {"command": "pytest -q"}, {"error": "KeyError: X\nmore"}],
                                  ["tool", "Read", {"file_path": "{repo}/a.py"}], ["assistant", "done"]], "/tmp/r")
        for l in lines:
            rec = json.loads(l)
            self.assertEqual((rec["cwd"], rec["gitBranch"]), ("/tmp/r", "main"))
        self.assertEqual(learn.condense(lines), ["user: run it in /tmp/r", "tool: Bash pytest -q -> error: KeyError: X",
                                                 "tool: Read /tmp/r/a.py", "assistant: done"])

    def test_noise_is_deterministic(self):
        self.assertEqual(transcript.noise_turns(3, 20), transcript.noise_turns(3, 20))
        self.assertNotEqual(transcript.noise_turns(3, 20), transcript.noise_turns(4, 20))


class TestCorpus(TmpCase):
    def test_deterministic_and_within_caps(self):
        a, b = os.path.join(self.tmp, "a"), os.path.join(self.tmp, "b")
        ia, ib = corpus.build(a), corpus.build(b)
        self.assertEqual(ia, ib)
        self.assertEqual((ia["pages"], 280 < ia["lines"] < 360), (32, True))
        for name in os.listdir(os.path.join(a, "pages")):
            self.assertEqual(slurp(a, "pages", name), slurp(b, "pages", name))
        stress = os.path.join(self.tmp, "stress")
        self.assertEqual(corpus.build(stress, stress=True)["pages"], 200)
        for name in os.listdir(os.path.join(stress, "pages")):
            self.assertRegex(name, r"^[a-z0-9][a-z0-9-]*\.md$")
            self.assertLessEqual(len(slurp(stress, "pages", name).splitlines()[0]), 120)
        for root in (a, os.path.join(self.tmp, "large")):
            if root != a:
                self.assertEqual(corpus.build(root, large=True)["pages"], 90)
            self.assertLessEqual(len(slurp(root, "memory.md")), 2200)
            for name in os.listdir(os.path.join(root, "pages")):
                text = slurp(root, "pages", name)
                self.assertLessEqual(len(text), 6000)
                first = text.splitlines()[0]
                self.assertTrue(first.startswith("when: ") and len(first) <= 120, name)

    def test_sizes_for_latency(self):
        for n in (100, 300, 600, 1000):
            info = corpus.build(os.path.join(self.tmp, str(n)), lines=n)
            self.assertTrue(abs(info["lines"] - n) <= 12, (n, info))

    def test_targets_are_complete(self):
        self.assertEqual((len(targets.PAGES), len(targets.MEMORY)), (32, 8))
        for row in targets.PAGES + targets.MEMORY:
            self.assertTrue(all(isinstance(x, str) and x for x in row[:2]))
        self.assertGreaterEqual(len(targets.NEGATIVES), 40)


class TestCases(unittest.TestCase):
    def test_extract_cases_are_valid(self):
        cases = extract_eval.load_cases()
        self.assertEqual(len(cases), 21)
        for c in cases:
            for key in ("id", "lang", "identity", "repo", "turns", "expect"):
                self.assertIn(key, c, c["id"])
            for fact in c["expect"]["facts"]:
                self.assertTrue(fact["must"] and all(g for g in fact["must"]), c["id"])
                self.assertEqual("scope" in fact, "team" in c, c["id"])
            for d in c["expect"]["distractors"]:
                self.assertTrue(d["must"] and all(g for g in d["must"]), c["id"])
            self.assertTrue(c["expect"]["facts"] or c["expect"]["empty_ok"] or c["expect"].get("dup_must"), c["id"])

    def test_pick_cases_match_targets_and_the_split_is_by_target(self):
        stored = common.read_json(os.path.join(common.CASES, "pick.json"))["queries"]
        self.assertEqual(stored, pick_eval.build_queries())
        pos = [q for q in stored if q["need"]]
        self.assertEqual((len(pos), len(stored) - len(pos)), (120, len(targets.NEGATIVES)))
        for need in set(q["need"] for q in pos):
            self.assertEqual(len(set(q["split"] for q in pos if q["need"] == need)), 1)
        chosen = pick_eval.select(stored)
        self.assertEqual((len([q for q in chosen if q["need"]]), len([q for q in chosen if not q["need"]])), (60, 20))
        self.assertTrue(all(q["split"] == "test" for q in chosen))

    def test_normalize_open(self):
        self.assertEqual(pick_eval.normalize_open(["pages/a.md", "C:\\w\\pages\\b.md", "memory.md", "c.md"]), ["pages/a.md", "pages/b.md"])
        self.assertEqual(pick_eval.normalize_open("a.md"), [])


@unittest.skipUnless(common.have_git(), "git is not installed")
class TestFresh(TmpCase):
    def test_end_to_end(self):
        res = fresh.run(self.tmp)
        pol = res["policies"]
        self.assertEqual(res["skipped"], [])
        self.assertEqual(pol["baseline"]["recall"], 0.0)
        self.assertEqual(pol["P_symbol"]["recall"], 1.0)
        self.assertEqual(pol["P_symbol"]["precision"], 1.0)
        self.assertEqual(pol["P_symbol"]["false_flags_touch_crlf"], 0)
        self.assertGreater(pol["P_mtime"]["false_flags_touch_crlf"], 0)
        self.assertEqual(pol["P_hash"]["false_flags_touch_crlf"], 0)
        self.assertEqual((pol["P_symbol"]["unknown_ok"], pol["baseline"]["unknown_ok"]), (1.0, 0.0))
        self.assertEqual(len(fresh.facts()), 24)


class TestTeamCases(TmpCase):
    """The six cases with a team, answered by hand: no model is called."""

    def setUp(self):
        TmpCase.setUp(self)
        env = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(env)))
        self.P = common.Product()
        self.cases = [c for c in extract_eval.load_cases() if c.get("team")]

    def answered(self, answer, cases=None):
        """The summary when answer(case, fact) gives the item for each expected fact."""
        rows = []
        for case in cases or self.cases:
            ctx = extract_eval.setup(self.P, case, tempfile.mkdtemp(dir=self.tmp), "sonnet")
            prompt, _ = extract_eval.build(self.P, ctx)
            self.assertIn("## Team or me", prompt)
            row = {"prompt_chars": 0, "cost_usd": 0, "estimate_usd": 0}
            extract_eval.finish(self.P, case, ctx, row, extract_eval.snapshot(self.P, ctx), None,
                                [answer(case, f) for f in case["expect"]["facts"]])
            rows.append(row)
        return extract_eval.summary(rows)

    @staticmethod
    def item(fact, scope, **kw):
        return dict({"target": "memory", "text": " ".join(g[0] for g in fact["must"]) + " it is", "scope": scope}, **kw)

    def test_each_fact_in_its_place(self):
        self.assertEqual((len(self.cases), [c["lang"] for c in self.cases].count("ko")), (6, 3))
        got = self.answered(lambda case, f: self.item(f, f["scope"]))
        self.assertIsNone(got["aggregate"])  # the figures of the cases without a team stay apart
        self.assertEqual([got["team"][k] for k in ("me_facts", "me_in_team", "team_facts", "team_in_own", "team_lines_gone")],
                         [5, 0, 2, 0, 0])
        self.assertEqual((got["team"]["recall"], got["team"]["kept_recall"]), (1.0, 1.0))

    def test_the_two_ways_to_be_wrong_are_counted_apart(self):
        got = self.answered(lambda case, f: self.item(f, "team"))["team"]
        self.assertEqual((got["me_in_team"], got["team_in_own"]), (5, 0))
        got = self.answered(lambda case, f: self.item(f, "me"))["team"]
        self.assertEqual((got["me_in_team"], got["team_in_own"]), (0, 2))

    def test_a_team_line_changed_for_this_machine(self):
        case = [c for c in self.cases if c["id"] == "team-line-differs-here"]
        line = case[0]["team"]["memory"][0]
        got = self.answered(lambda c, f: self.item(f, "team", replaces=line), case)["team"]
        self.assertEqual((got["me_in_team"], got["team_lines_gone"]), (1, 1))
        got = self.answered(lambda c, f: {"target": "memory", "remove": line, "scope": "team"}, case)["team"]
        self.assertEqual((got["me_in_team"], got["team_lines_gone"]), (0, 1))

    def test_a_stored_run_without_the_new_cases_is_rescored(self):
        self.assertEqual(extract_eval.rescore(self.P, self.cases, self.tmp, "sonnet", {"cases": []})["cases"], [])


class TestMissedSecrets(unittest.TestCase):
    def test_it_prints_kinds_and_no_value(self):
        out = io.StringIO()
        real, sys.stdout = sys.stdout, out
        try:
            self.assertEqual(missed_secrets.main(), 0)
        finally:
            sys.stdout = real
        self.assertIn("of 10", out.getvalue())
        self.assertNotIn("qwer", out.getvalue())


class TestDryRun(TmpCase):
    def test_dry_run_never_calls_a_model(self):
        marker = os.path.join(self.tmp, "called")
        fake = os.path.join(self.tmp, "claude.py")
        with io.open(fake, "w") as f:
            f.write("import sys\nopen(%r, 'w').write('x')\nsys.exit(9)\n" % marker)
        old = os.environ.get("CLAUDENTITY_CLAUDE")
        os.environ["CLAUDENTITY_CLAUDE"] = json.dumps([sys.executable, fake])
        old_home = os.environ.get("CLAUDENTITY_HOME")
        try:
            out = io.StringIO()
            real, sys.stdout = sys.stdout, out
            try:
                self.assertEqual(bench.main(["extract", "--dry-run", "--cases", "01,05"]), 0)
                self.assertEqual(bench.main(["pick", "--dry-run", "--positives", "3", "--negatives", "2"]), 0)
            finally:
                sys.stdout = real
        finally:
            for k, v in (("CLAUDENTITY_CLAUDE", old), ("CLAUDENTITY_HOME", old_home)):
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertFalse(os.path.exists(marker))
        self.assertIn("estimate", out.getvalue())
        self.assertIn("arm 1 (dry run): 5 calls", out.getvalue())


if __name__ == "__main__":
    unittest.main()
