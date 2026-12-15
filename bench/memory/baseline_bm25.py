# -*- coding: utf-8 -*-
"""A naive reference lexical scorer: whitespace tokens, plain BM25 (k1 1.2, b 0.75). The product's scorer
(Phase 3) is measured against it; it knows nothing about Korean particles, identifiers or paths."""
import math
import re

K1, B = 1.2, 0.75
EDGE = re.compile(r"^[^\w]+|[^\w]+$", re.U)


def tokens(text):
    out = []
    for w in (text or "").lower().split():
        w = EDGE.sub("", w)
        if w:
            out.append(w)
    return out


class BM25(object):
    def __init__(self):
        self.docs, self.keys, self.df, self.avg = [], [], {}, 0.0

    def fit(self, docs):
        """docs: [(key, text)]"""
        self.keys = [k for k, _ in docs]
        self.docs = [tokens(t) for _, t in docs]
        self.df = {}
        for d in self.docs:
            for w in set(d):
                self.df[w] = self.df.get(w, 0) + 1
        self.avg = sum(len(d) for d in self.docs) / float(len(self.docs) or 1)
        return self

    def score(self, query, i):
        d, n, total = self.docs[i], len(self.docs), 0.0
        for w in set(tokens(query)):
            f = d.count(w)
            if not f:
                continue
            idf = math.log(1 + (n - self.df[w] + 0.5) / (self.df[w] + 0.5))
            total += idf * f * (K1 + 1) / (f + K1 * (1 - B + B * len(d) / (self.avg or 1.0)))
        return total

    def rank(self, query, k=3):
        """[(doc key, score)] best first, one row per key (the best of its docs), only scores above 0."""
        best = {}
        for i, key in enumerate(self.keys):
            s = self.score(query, i)
            if s > best.get(key, 0.0):
                best[key] = s
        return sorted(best.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
