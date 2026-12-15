"""claude-mem's search ranking eval (scripts/eval/search-fusion-eval.ts), over claudentity's search: no model call.

    python ext_search.py locomo <folder with locomo10.json> [--variant title|plain] [--embed on|off]
    python ext_search.py commits <git repository> [--embed on|off]

locomo: each dialogue turn of LOCOMO (snap-research/locomo, data/locomo10.json; non-commercial licence: keep it out
of this repository) is one doc and each conversation one corpus, as claude-mem builds it: the text is
"<speaker>: <turn>" (with " [shares <caption>]" for an image), the title "<speaker> on <session date>". Queries are
the questions of categories 1 to 4; their evidence turns are the relevant docs.
  variant "title": the title is the doc's context (claudentity's BM25 reads it at a lower weight, and claudentity's embedding reads
                   "<context>: <text>"); claude-mem's FTS5 indexes the title, its vector leg only the text.
  variant "plain": no title at all.
commits: each commit of a repository (subject, then body) is one doc, one corpus; a query is a code identifier in
backticks (6 to 41 characters, with a capital inside, an underscore or a dot) that at most five commits contain,
those commits being the relevant docs; 600 sampled with claude-mem's seeded generator. claude-mem used its merged
pull requests: another corpus, so the figures compare only in kind.

Rankings: "bm25" is recall.Lexical; "hybrid" is recall.hybrid as the product runs it (BM25 fused with the embedding
ranking's best recall.EMB_TOP docs, k = recall.RRF_K); "embedding" is the embedding ranking alone; "hybrid top100"
fuses BM25 with the embedding ranking's best 100 (claude-mem's vector leg reads 100 rows) - a reference only, the
product does not do it. Metrics as claude-mem's: R@5, R@10, nDCG@10, MRR@10, averaged over queries.
"""

import argparse
import collections
import json
import math
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "claudentity", "bin"))
import recall  # noqa: E402

CLAUDE_MEM = {  # their published LOCOMO all (1,535) R@10 / nDCG@10, 2026-12-04, real dates
    "keyword": (0.569, 0.444), "no window": (0.557, 0.399), "rrf k=5": (0.615, 0.441), "vector 90d": (0.326, 0.246)}
CLAUDE_MEM_IDS = {"keyword": (0.987, 0.971), "no window": (0.985, 0.912), "rrf k=5": (0.985, 0.906)}


def locomo(folder, variant):
    with open(os.path.join(folder, "locomo10.json"), encoding="utf-8") as f:
        samples = json.load(f)
    corpora = []
    for index, sample in enumerate(samples):
        conv, docs = sample["conversation"], []
        s = 1
        while ("session_%d" % s) in conv:
            date = conv.get("session_%d_date_time" % s) or ""
            for turn in conv["session_%d" % s]:
                text = turn["text"] + (" [shares %s]" % turn["blip_caption"] if turn.get("blip_caption") else "")
                title = "%s on %s" % (turn["speaker"], date)
                docs.append(recall.Doc(str(turn["dia_id"]), "locomo-%d" % index, "%s: %s" % (turn["speaker"], text),
                                       title if variant == "title" else ""))
            s += 1
        queries = []
        for qa in sample["qa"]:
            if qa.get("category") not in (1, 2, 3, 4) or not qa.get("evidence"):
                continue
            rel = [e for ev in qa["evidence"] for e in re.split(r"[;,\s]+", str(ev)) if e]
            queries.append({"text": str(qa["question"]), "relevant": rel, "group": "cat%d" % qa["category"]})
        corpora.append((docs, queries))
    return corpora


def commits(repo):
    out = subprocess.run(["git", "-C", repo, "log", "--no-merges", "--format=%H%x00%s%x00%b%x1e"],
                         stdout=subprocess.PIPE, check=True).stdout.decode("utf-8", "replace")
    docs = []
    for rec in out.split("\x1e"):
        parts = rec.strip("\n").split("\x00")
        if len(parts) < 3:
            continue
        sha, subject, body = parts[0].strip(), parts[1].strip(), parts[2].strip()
        docs.append(recall.Doc(sha, "commits", (subject + "\n" + body).strip(), ""))
    ids = set()
    for d in docs:
        for m in re.finditer(r"`([A-Za-z_][A-Za-z0-9_.]{5,40})`", d.text):
            i = m.group(1)
            if re.search(r"[a-z][A-Z]|_|\.", i) and not i[0].isdigit():
                ids.add(i)
    queries = []
    for i in sorted(ids):
        rel = [d.key for d in docs if i in d.text]
        if 1 <= len(rel) <= 5:
            queries.append({"text": i, "relevant": rel, "group": "identifier"})
    seed = [42]

    def rand():
        seed[0] = (seed[0] * 1103515245 + 12345) % 2 ** 31
        return seed[0] / 2.0 ** 31
    sampled = [q for _, q in sorted(((rand(), q) for q in queries), key=lambda p: p[0])][:600]
    return [(docs, sampled)], len(queries)


def metrics(ranked, relevant):
    top = ranked[:10]
    at = lambda n: len([k for k in ranked[:n] if k in relevant]) / float(len(relevant))  # noqa: E731
    dcg = sum(1 / math.log2(i + 2) for i, k in enumerate(top) if k in relevant)
    idcg = sum(1 / math.log2(i + 2) for i in range(min(10, len(relevant))))
    first = next((i for i, k in enumerate(top) if k in relevant), None)
    return {"r5": at(5), "r10": at(10), "ndcg10": dcg / idcg, "mrr10": 0.0 if first is None else 1.0 / (first + 1)}


class Encoder(object):
    """embed.encode with an in-process memory: the same passages are ranked for every query of a corpus."""
    def __init__(self):
        import embed
        if not embed.available():
            raise SystemExit("embeddings are not available (set CLAUDENTITY_EMBED_HOME to an installed home)")
        self.embed, self.memo, self.seconds = embed, {}, 0.0

    def __call__(self, texts, kind):
        want = [t for t in texts if (kind, t) not in self.memo]
        if want:
            t0 = time.time()
            vecs = self.embed.encode(want, kind)
            self.seconds += time.time() - t0
            if vecs is None:
                return None
            for t, v in zip(want, vecs):
                self.memo[(kind, t)] = v
        return [self.memo[(kind, t)] for t in texts]


def fuse(rankings, k):
    score = collections.defaultdict(float)
    for ranking in rankings:
        for rank, i in enumerate(ranking, 1):
            score[i] += 1.0 / (k + rank)
    return [i for i, _ in sorted(score.items(), key=lambda p: (-p[1], p[0]))]


def run(corpora, use_embed):
    enc = Encoder() if use_embed else None
    totals = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.Counter()))
    skipped, empty_bm25, rank_s = 0, 0, collections.Counter()
    for docs, queries in corpora:
        keys = [d.key for d in docs]
        have = set(keys)
        lex = recall.Lexical().fit(docs)
        for q in queries:
            relevant = set(k for k in q["relevant"] if k in have)
            if not relevant:
                skipped += 1
                continue
            t0 = time.time()
            bm = [i for i, _ in lex.rank(q["text"], len(docs))]
            rank_s["bm25"] += time.time() - t0
            if not bm:
                empty_bm25 += 1
            ranked = {"bm25": bm}
            if enc is not None:
                t0 = time.time()
                ranked["hybrid"] = [i for i, _ in recall.hybrid(docs, q["text"], 10, encoder=enc)]
                rank_s["hybrid"] += time.time() - t0
                sem = recall.semantic(docs, q["text"], enc, top=len(docs)) or []
                ranked["embedding"] = [i for i, _ in sem]
                ranked["hybrid top100"] = fuse([bm, [i for i, _ in sem[:100]]], recall.RRF_K)
            for name, order in ranked.items():
                m = metrics([keys[i] for i in order], relevant)
                for group in (q["group"], "all"):
                    t = totals[group][name]
                    t["n"] += 1
                    for k, v in m.items():
                        t[k] += v
    table = {}
    for group, by in totals.items():
        table[group] = dict((name, dict(n=t["n"], **dict((k, round(t[k] / t["n"], 4))
                                                          for k in ("r5", "r10", "ndcg10", "mrr10"))))
                            for name, t in by.items())
    return {"table": table, "queries_without_a_known_relevant_doc": skipped, "bm25_empty": empty_bm25,
            "rank_seconds": dict((k, round(v, 2)) for k, v in rank_s.items()),
            "encode_seconds": round(enc.seconds, 1) if enc else None}


def main(argv):
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["locomo", "commits"])
    p.add_argument("source")
    p.add_argument("--variant", default="title", choices=["title", "plain"])
    p.add_argument("--embed", default="on", choices=["on", "off"])
    p.add_argument("--out")
    a = p.parse_args(argv)
    start = time.time()
    config = {"what": a.what, "embed": a.embed, "rrf_k": recall.RRF_K, "emb_top": recall.EMB_TOP,
              "center": recall.CENTER}
    if a.what == "locomo":
        corpora = locomo(a.source, a.variant)
        config["variant"] = a.variant
        config["claude_mem_published"] = CLAUDE_MEM
    else:
        corpora, total = commits(a.source)
        config["identifiers_eligible"] = total
        config["claude_mem_published_on_their_prs"] = CLAUDE_MEM_IDS
    config["docs"] = sum(len(d) for d, _ in corpora)
    config["queries"] = sum(len(q) for _, q in corpora)
    result = run(corpora, a.embed == "on")
    result.update(config=config, seconds=round(time.time() - start, 1))
    for group in sorted(result["table"]):
        for name, t in sorted(result["table"][group].items()):
            print("%-10s %-14s n=%-5d R@10 %.3f  nDCG@10 %.3f  R@5 %.3f  MRR@10 %.3f"
                  % (group, name, t["n"], t["r10"], t["ndcg10"], t["r5"], t["mrr10"]))
    print("docs %d, queries %d, skipped %d, bm25 empty %d, %.0fs (encode %s s)" % (
        config["docs"], config["queries"], result["queries_without_a_known_relevant_doc"], result["bm25_empty"],
        result["seconds"], result["encode_seconds"]))
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
