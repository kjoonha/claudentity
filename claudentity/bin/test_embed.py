# -*- coding: utf-8 -*-
"""The optional embeddings (embed.py), the hybrid ranking (recall.hybrid) and `claudentity setup embeddings`. No test
needs the real model; one uses it when it is installed (CLAUDENTITY_EMBED_HOME or the claudentity home) and is skipped otherwise."""
import hashlib
import io
import math
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import testutil  # noqa: E402,F401 - no test reaches the real claudentity home
import embed  # noqa: E402
import recall  # noqa: E402
import setup_embed  # noqa: E402

D = recall.Doc

# topics a fake encoder knows: a text gets weight on each topic whose word (English or Korean) it holds
TOPICS = [("deploy", u"배포"), ("test", u"테스트"), ("money", u"금액"), ("log", u"로그"), ("lunch", u"점심")]


def fake_encoder(calls=None):
    def encode(texts, kind):
        if calls is not None:
            calls.append((kind, list(texts)))
        out = []
        for t in texts:
            low = t.lower()
            v = [1.0 if (en in low or ko in t) else 0.0 for en, ko in TOPICS] + [0.1]
            n = math.sqrt(sum(a * a for a in v))
            out.append([a / n for a in v])
        return out
    return encode


DOCS = [D("0", "m", "Run the tests with SHOP_ENV=test pytest -q", ""),
        D("1", "m", "Deploy to staging before prod with make ship", ""),
        D("2", "m", "Money is Decimal, rounded half up", ""),
        D("3", "m", "Logging goes through get_logger, never print", "")]


class TestHybrid(unittest.TestCase):
    def test_without_embeddings_it_is_bm25(self):
        old = os.environ.get("CLAUDENTITY_EMBED")
        os.environ["CLAUDENTITY_EMBED"] = "0"
        embed.reset()
        try:
            self.assertEqual(recall.hybrid(DOCS, "deploy staging", 3),
                             recall.Lexical().fit(DOCS).rank("deploy staging", 3))
            self.assertEqual(recall.hybrid(DOCS, u"배포", 3), [])
        finally:
            embed.reset()
            if old is None:
                os.environ.pop("CLAUDENTITY_EMBED", None)
            else:
                os.environ["CLAUDENTITY_EMBED"] = old

    def test_a_korean_question_finds_the_english_line(self):
        hits = recall.hybrid(DOCS, u"배포는 어떻게 해?", 2, encoder=fake_encoder())
        self.assertEqual(hits[0][0], 1)
        self.assertLessEqual(hits[0][1], 0.5)  # first by meaning alone: half the confidence

    def test_agreement_ranks_first_with_full_confidence(self):
        hits = recall.hybrid(DOCS, u"deploy 배포", 3, encoder=fake_encoder())
        self.assertEqual(hits[0], (1, 1.0))
        self.assertTrue(all(0 <= c <= 1 for _, c in hits))

    def test_a_failing_encoder_falls_back_to_bm25(self):
        def broken(texts, kind):
            raise RuntimeError("boom")
        with mock.patch("core.log_crash") as said:  # never silent
            self.assertEqual(recall.hybrid(DOCS, "deploy", 3, encoder=broken), recall.Lexical().fit(DOCS).rank("deploy", 3))
        self.assertEqual(said.call_count, 1)
        self.assertEqual(recall.hybrid(DOCS, "deploy", 3, encoder=lambda t, k: None),
                         recall.Lexical().fit(DOCS).rank("deploy", 3))

    def test_a_search_made_of_identifiers_ranks_by_words_alone(self):
        def never(texts, kind):
            raise AssertionError("no embedding for an identifier search")
        for q in ("get_logger", "`SHOP_ENV=test`", "--offline"):
            self.assertEqual(recall.hybrid(DOCS, q, 3, encoder=never), recall.Lexical().fit(DOCS).rank(q, 3))
        self.assertFalse(recall.code_query(u"배포는 어떻게 해?"))
        self.assertFalse(recall.code_query("get_logger or print"))  # words beside it: meaning helps

    def test_no_docs(self):
        self.assertEqual(recall.hybrid([], u"배포", 3, encoder=fake_encoder()), [])

    def test_passages_carry_their_page_context(self):
        calls = []
        recall.semantic([D("p", "pages/release.md", "1. make tag", "release.md when: before a release")], u"배포",
                        encoder=fake_encoder(calls))
        self.assertEqual(calls[1], ("passage", ["release.md when: before a release: 1. make tag"]))

    def test_centering_on_and_off_rank_the_same_obvious_case(self):
        for center in (True, False):
            old, recall.CENTER = recall.CENTER, center
            try:
                self.assertEqual(recall.semantic(DOCS, u"금액", encoder=fake_encoder())[0][0], 2)
            finally:
                recall.CENTER = old


class Home(unittest.TestCase):
    """A temp claudentity home, no embeddings home of the user's."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.env = dict((k, os.environ.get(k)) for k in ("CLAUDENTITY_HOME", "CLAUDENTITY_EMBED_HOME", "CLAUDENTITY_INDEX_HOME", "CLAUDENTITY_EMBED"))
        os.environ["CLAUDENTITY_HOME"] = os.path.join(self.tmp, "home")
        for k in ("CLAUDENTITY_EMBED_HOME", "CLAUDENTITY_INDEX_HOME", "CLAUDENTITY_EMBED"):
            os.environ.pop(k, None)
        embed.reset()

    def tearDown(self):
        embed.reset()
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestEmbed(Home):
    def test_not_installed_is_unavailable_and_encode_is_none(self):
        self.assertFalse(embed.installed())
        self.assertFalse(embed.available())
        self.assertIsNone(embed.encode(["x"], "passage"))
        self.assertEqual(embed.encode([], "query"), [])
        with self.assertRaises(ValueError):
            embed.encode(["x"], "other")

    def test_a_venv_of_another_python_does_not_count(self):
        venv = embed.venv_dir()
        os.makedirs(os.path.join(venv, "Lib", "site-packages"))
        with io.open(os.path.join(venv, "pyvenv.cfg"), "w") as f:
            f.write(u"home = x\nversion = 2.7.18\n")
        os.makedirs(embed.model_dir())
        for n in embed.MODEL_FILES:
            io.open(os.path.join(embed.model_dir(), n), "w").close()
        self.assertEqual(embed.venv_version(), (2, 7))
        self.assertFalse(embed.installed())
        with io.open(os.path.join(venv, "pyvenv.cfg"), "w") as f:
            f.write(u"version = %d.%d.0\n" % sys.version_info[:2])
        self.assertTrue(embed.installed())

    def test_off_by_config_or_env(self):
        self.assertTrue(embed.enabled())
        os.environ["CLAUDENTITY_EMBED"] = "0"
        self.assertFalse(embed.enabled())
        os.environ.pop("CLAUDENTITY_EMBED")
        os.makedirs(os.environ["CLAUDENTITY_HOME"], exist_ok=True)
        with io.open(os.path.join(os.environ["CLAUDENTITY_HOME"], "config.json"), "w") as f:
            f.write(u'{"embeddings": {"enabled": false, "model_dir": "~/m"}}')
        self.assertFalse(embed.enabled())
        self.assertEqual(embed.model_dir(), os.path.abspath(os.path.expanduser("~/m")))

    def test_embed_home_and_index_home(self):
        os.environ["CLAUDENTITY_EMBED_HOME"] = os.path.join(self.tmp, "e")
        os.environ["CLAUDENTITY_INDEX_HOME"] = os.path.join(self.tmp, "i")
        self.assertEqual(embed.venv_dir(), os.path.join(self.tmp, "e", "venv"))
        self.assertEqual(embed.cache_path(), os.path.join(self.tmp, "i", "embed.sqlite"))

    def fake_model(self, counter):
        class M(object):
            def encode(self, texts):
                counter.extend(texts)
                return [[float(len(t)), 1.0] for t in texts]
        embed._state.update(available=True, model=M())

    def test_passages_are_cached_in_sqlite_without_wal(self):
        seen = []
        self.fake_model(seen)
        first = embed.encode(["alpha", "beta"], "passage")
        self.assertEqual(seen, ["passage: alpha", "passage: beta"])
        again = embed.encode(["beta", "gamma"], "passage")
        self.assertEqual(seen[2:], ["passage: gamma"])  # beta came from the cache
        self.assertEqual(again[0], first[1])
        self.assertEqual(embed.encode(["q"], "query"), [[8.0, 1.0]])  # queries are never cached
        db = sqlite3.connect(embed.cache_path())
        self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM vec").fetchone()[0], 3)
        key = hashlib.sha256((embed.MODEL_ID + "\0alpha").encode("utf-8")).hexdigest()
        self.assertEqual(db.execute("SELECT dim FROM vec WHERE key=?", (key,)).fetchone()[0], 2)
        db.close()
        self.assertEqual(embed.cache_stats()[0], 3)

    def test_a_broken_cache_still_encodes(self):
        seen = []
        self.fake_model(seen)
        os.environ["CLAUDENTITY_INDEX_HOME"] = os.path.join(self.tmp, "i")
        os.makedirs(os.path.join(self.tmp, "i", "embed.sqlite"))  # a folder where the file should be
        self.assertEqual(embed.encode(["alpha"], "passage"), [[14.0, 1.0]])  # "passage: alpha"

    def test_a_failing_model_answers_none(self):
        class Broken(object):
            def encode(self, texts):
                raise RuntimeError("onnx broke")
        embed._state.update(available=True, model=Broken())
        self.assertIsNone(embed.encode(["x"], "query"))


class TestSetup(Home):
    def test_status_when_nothing_is_installed(self):
        self.assertEqual(setup_embed.main(["--status"]), 1)

    def test_from_refuses_a_folder_that_is_no_bundle(self):
        self.assertEqual(setup_embed.main(["--from", self.tmp]), 1)

    def test_from_refuses_a_bundle_for_another_python(self):
        b = os.path.join(self.tmp, "b")
        os.makedirs(os.path.join(b, "wheels"))
        os.makedirs(os.path.join(b, "model"))
        for n in embed.MODEL_FILES:
            io.open(os.path.join(b, "model", n), "w").close()
        with io.open(os.path.join(b, "bundle.json"), "w") as f:
            f.write(u'{"python": "2.7"}')
        self.assertEqual(setup_embed.main(["--from", b]), 1)
        self.assertFalse(os.path.isdir(embed.venv_dir()))  # refused before making anything

    def test_bundle_refuses_an_unknown_platform(self):
        self.assertEqual(setup_embed.main(["--bundle", os.path.join(self.tmp, "b"), "--platform", "amiga"]), 1)

    def test_remove_deletes_venv_model_and_cache(self):
        for d in (embed.venv_dir(), os.path.join(embed.home(), "models", embed.MODEL_NAME)):
            os.makedirs(d)
        os.makedirs(os.path.dirname(embed.cache_path()))
        io.open(embed.cache_path(), "w").close()
        self.assertEqual(setup_embed.main(["--remove"]), 0)
        self.assertFalse(os.path.exists(embed.venv_dir()))
        self.assertFalse(os.path.exists(embed.cache_path()))


def real_home():
    env = os.environ.get("CLAUDENTITY_EMBED_HOME")
    return env or None


@unittest.skipUnless(real_home(), "set CLAUDENTITY_EMBED_HOME to an installed embeddings home to run the real model")


class TestRealModel(unittest.TestCase):
    def test_korean_finds_english(self):
        embed.reset()
        tmp = tempfile.mkdtemp()
        old = os.environ.get("CLAUDENTITY_INDEX_HOME")
        os.environ["CLAUDENTITY_INDEX_HOME"] = tmp
        try:
            self.assertTrue(embed.available())
            hits = recall.hybrid(DOCS, u"배포는 어떻게 해?", 2)
            self.assertEqual(hits[0][0], 1)
            v = embed.encode([u"배포"], "query")[0]
            self.assertEqual(len(v), 384)
            self.assertAlmostEqual(sum(a * a for a in v), 1.0, places=3)
        finally:
            embed.reset()
            if old is None:
                os.environ.pop("CLAUDENTITY_INDEX_HOME", None)
            else:
                os.environ["CLAUDENTITY_INDEX_HOME"] = old
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
