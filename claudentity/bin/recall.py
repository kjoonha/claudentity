# -*- coding: utf-8 -*-
"""Ranking of wiki lines: BM25 (`Lexical`), and `hybrid`, BM25 fused with embedding similarity when the optional
embeddings are installed (embed.py), so a question in one language finds a line written in another."""
import collections
import math
import re
import unicodedata

Doc = collections.namedtuple("Doc", "key rel text context")

K1, B = 1.2, 0.75
W_LINE, W_CONTEXT = 1.0, 0.3
CONF_HALF = 6.0  # a BM25 score of this size reads as confidence 0.5

STOP = frozenset((
    "a an the and or but if then else for of to in on at by with from into as is are was were be been being do "
    "does did done it its this that these those i you he she we they my your our their me us them not no yes so "
    "can could will would should may might must have has had having just also than too very there here what "
    "which who when where why how about before after again any all each some such only own same up out over "
    "under more most other another please use used using get got let make").split())
# Korean pieces that carry no topic: request endings and the commonest particles
HANGUL_STOP = frozenset(u"해줘 해주 주세 세요 니다 습니 합니 입니 에서 으로 에게 한테 까지 부터 하는 하고 하면 해서 "
                        u"하기 되는 있는 있습 없는 해야 하세 이다 였다 한다 된다 해라 해봐 줘요 어요 아요 에는 에도 "
                        u"으며 하여 한다 보다 때는 에서는".split())
_HANGUL = re.compile(u"[가-힣]+")
_CHUNK = re.compile(u"[^\\s,;()\\[\\]{}\"'`<>|!?]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def singular(word):
    """The singular of a plain English plural ("tests": "test", "queries": "query"), else None: a query's word and
    a line's then meet whichever of them is plural. Never for a short word or one ending in ss, us or is."""
    if len(word) < 4 or not word.isalpha() or not word.isascii() or not word.endswith("s") \
            or word.endswith(("ss", "us", "is")):
        return None
    return word[:-3] + "y" if word.endswith("ies") and len(word) > 4 else word[:-1]


def _ident(word, out):
    """An identifier: whole, plus the parts of snake_case, kebab-case, dotted and camelCase."""
    w = word.strip(".-_:")
    if not w:
        return
    if len(w) > 1 and w.lower() not in STOP:
        out.append(w.lower())
        single = singular(w.lower())
        if single:
            out.append(single)
    parts = [p for p in re.split(r"[_.\-:]+", w) if p]
    pieces = []
    for p in parts:
        pieces.extend(x for x in _CAMEL.split(p) if x)
    if len(pieces) > 1 or (pieces and pieces[0].lower() != w.lower()):
        for p in pieces:
            p = p.lower()
            if len(p) > 1 and p not in STOP and p != w.lower():
                out.append(p)


def _hangul(run, out):
    if len(run) == 1:
        out.append(run)
        return
    for i in range(len(run) - 1):
        piece = run[i:i + 2]
        if piece not in HANGUL_STOP:
            out.append(piece)


def tokens(text):
    """The terms of a text, in order, with repeats (NFKC, lower case)."""
    out = []
    for chunk in _CHUNK.findall(unicodedata.normalize("NFKC", text or "")):
        chunk = chunk.rstrip(".,:;")
        if not chunk:
            continue
        if "=" in chunk and not chunk.startswith("="):  # KEY=value
            key, _, value = chunk.partition("=")
            _ident(key.lstrip("-"), out)
            chunk = value
        if "/" in chunk or "\\" in chunk:  # a path: whole, parts, basename, stem
            norm = chunk.replace("\\", "/").strip("/")
            if norm:
                out.append(norm.lower())
                names = [p for p in norm.split("/") if p]
                for part in names:
                    _ident(part, out)
                if names:
                    stem = names[-1].rsplit(".", 1)[0]
                    if stem and stem != names[-1]:
                        _ident(stem, out)
            continue
        if chunk.startswith("--") and len(chunk) > 2:  # --flag
            out.append(chunk.lower())
        pos = 0
        for m in _HANGUL.finditer(chunk):
            _word(chunk[pos:m.start()], out)
            _hangul(m.group(0), out)
            pos = m.end()
        _word(chunk[pos:], out)
    return out


def _word(piece, out):
    for w in re.findall(r"[0-9A-Za-z_.\-:]+", piece):
        _ident(w.lstrip("-"), out)


class Lexical(object):
    """BM25 over the line (1.0) and the page name and when: text (0.3)."""

    def fit(self, docs):
        """Index `docs` (Doc tuples); returns self."""
        self.n = len(docs)
        self.tf = []
        self.df = collections.Counter()
        for d in docs:
            c = collections.Counter()
            for text, w in ((d.text, W_LINE), (d.context, W_CONTEXT)):
                for t in tokens(text):
                    c[t] += w
            self.tf.append(c)
            self.df.update(c.keys())
        self.avg = (sum(sum(c.values()) for c in self.tf) / float(self.n)) if self.n else 1.0
        self.lens = [sum(c.values()) for c in self.tf]
        return self

    def rank(self, query, k):
        """[(doc_index, confidence in [0,1])], best first, at most k."""
        q = collections.Counter(tokens(query))
        scored = []
        for i, c in enumerate(self.tf):
            s = 0.0
            norm = K1 * (1 - B + B * self.lens[i] / (self.avg or 1.0))
            for t in q:
                f = c.get(t)
                if f:
                    idf = math.log(1 + (self.n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                    s += idf * f * (K1 + 1) / (f + norm)
            if s > 0:
                scored.append((i, s))
        scored.sort(key=lambda p: (-p[1], p[0]))
        return [(i, s / (s + CONF_HALF)) for i, s in scored[:k]]


RRF_K = 60  # reciprocal rank fusion: score = sum over the rankings of 1 / (RRF_K + rank)
# The embedding ranking adds its best EMB_TOP lines and nothing else. Its similarities carry no usable floor:
# e5 scores every pair high (about 0.7 to 0.85) and an unrelated question ("오늘 날씨") can score above a
# related one, so it takes part by rank, as one vote beside BM25. CENTER: subtract the corpus' mean vector from
# every vector first (it spreads the scores out; see bench/memory RESULTS for whether it ranks better).
EMB_TOP = 10
CENTER = True


def passage_text(doc):
    """What a doc's vector is made from: its line, after its page name and when: text when it has them."""
    return ("%s: %s" % (doc.context, doc.text)) if (doc.context or "").strip() else doc.text


def semantic(docs, query, encoder=None, top=None):
    """[(doc_index, similarity)] of the `top` (EMB_TOP) docs closest to the query by meaning, best first, or None
    when embeddings are not available. `encoder(texts, kind)` stands in for embed.encode (tests)."""
    if encoder is None:
        import embed
        if not embed.available():
            return None
        encoder = embed.encode
    if not docs:
        return []
    q = encoder([query], "query")
    vecs = encoder([passage_text(d) for d in docs], "passage")
    if not q or vecs is None or len(vecs) != len(docs):
        return None
    center = CENTER and len(vecs) > 2
    try:
        import numpy as np  # there whenever the embeddings are (embed.py's venv)
    except ImportError:
        np = None
    if np is not None:
        m, qv = np.asarray(vecs, dtype=np.float32), np.asarray(q[0], dtype=np.float32)
        if center:
            mean = m.mean(axis=0)
            m, qv = m - mean, qv - mean
            m /= np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)
            qv /= max(float(np.linalg.norm(qv)), 1e-12)
        scores = (m @ qv).tolist()
    else:
        qv = q[0]
        if center:
            mean = [sum(v[j] for v in vecs) / len(vecs) for j in range(len(qv))]
            unit = lambda v: _unit([a - b for a, b in zip(v, mean)])  # noqa: E731
            qv, vecs = unit(qv), [unit(v) for v in vecs]
        scores = [sum(a * b for a, b in zip(qv, v)) for v in vecs]
    sims = sorted(enumerate(scores), key=lambda p: (-p[1], p[0]))
    return sims[:top or EMB_TOP]


def _unit(v):
    n = math.sqrt(sum(a * a for a in v)) or 1.0
    return [a / n for a in v]


_CODE = re.compile(r"[_./\\:()\[\]#$@=]|[a-z][A-Z]|[A-Za-z]\d|\d[A-Za-z]|^--?\w")


def code_query(query):
    """Whether every word of the query is an identifier, a path, a flag or a command name with code marks
    (`apply_tax`, `user.py`, `--offline`, `getUser`): the words name the line exactly, and meaning would rank
    near-misses above it."""
    words = [w.strip("`'\"") for w in (query or "").split()]
    words = [w for w in words if w]
    return bool(words) and all(_CODE.search(w) for w in words)


def hybrid(docs, query, k, encoder=None, meaning=True):
    """[(doc_index, confidence in [0,1])], best first, at most k: BM25 fused with embedding similarity by
    reciprocal rank fusion when embeddings are available, else exactly Lexical's ranking. A confidence of 1 is
    first in both rankings; first in one of them alone is 0.5. `meaning` False: Lexical's ranking alone, the
    embeddings left untouched."""
    lexical = Lexical().fit(docs).rank(query, max(k, len(docs))) if docs else []
    if code_query(query) or not meaning:
        return lexical[:k]
    try:
        close = semantic(docs, query, encoder)
    except Exception as e:  # noqa: BLE001 - embeddings are extra: BM25 answers without them
        import core  # only here: ranking alone needs no home
        core.log_crash("search by meaning", e)
        close = None
    if close is None:
        return lexical[:k]
    fused = collections.defaultdict(float)
    for ranking in (lexical, close):
        for rank, (i, _) in enumerate(ranking, 1):
            fused[i] += 1.0 / (RRF_K + rank)
    best = 2.0 / (RRF_K + 1)
    ordered = sorted(fused.items(), key=lambda p: (-p[1], p[0]))
    return [(i, min(1.0, s / best)) for i, s in ordered[:k]]
