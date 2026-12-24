# -*- coding: utf-8 -*-
"""1d: latency of the hooks (subprocess p50/p95 of `claudentity.py hook session-start` and `hook prompt`) and of the in-process
wiki.snapshot / extractor.build_prompt / recall's word ranking (recall.Lexical over the identity's lines: what `claudentity recall`
and a first prompt run without embeddings) on wikis of 100 / 300 / 600 / 1000 lines."""
import json
import os
import subprocess
import sys
import time

import common
import corpus
import metrics

SIZES = (100, 300, 600, 1000)


def clock(fn, n):
    out = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t) * 1000.0)
    return out


def hook(event, home, session, payload):
    env = dict(os.environ, CLAUDENTITY_HOME=home)
    for k in ("CLAUDENTITY_LEARNER",):
        env.pop(k, None)
    cmd = [sys.executable, "-B", os.path.join(common.BIN, "claudentity.py"), "hook", event]
    def run():
        p = subprocess.run(cmd, input=json.dumps(payload).encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        return p.stdout
    return run


def anchor(P, root, folder, count):
    """`count` provenance records, each anchored to its own file of a toy repo; every fifth file is edited
    afterwards (so the check reads and hashes it) and flagged in the snapshot."""
    repo = os.path.join(root, "anchor-repo")
    common.write_text(os.path.join(repo, ".git", "HEAD"), "ref: refs/heads/main\n")
    common.write_text(os.path.join(repo, ".git", "refs", "heads", "main"), "a" * 40 + "\n")
    info = {"source": "extract", "session": "s", "evidence": "observed", "cwd": repo.replace("\\", "/"),
            "repo": P.prov.git_info(repo)}
    records = {}
    for i in range(count):
        rel = "src/f%d.py" % i
        common.write_text(os.path.join(repo, *rel.split("/")), "F%d_ENV = 1\n" % i)
        text = "%s reads F%d_ENV" % (rel, i)
        records[P.prov.key("memory.md", "- " + text)] = P.prov.record(text, info)
    P.wiki.meta_update(folder, lambda meta: meta["lines"].update(records))
    for i in range(0, count, 5):
        common.write_text(os.path.join(repo, "src", "f%d.py" % i), "nothing = 1\n")


def run(P, root, warm=3, timed=30, sizes=SIZES, anchors=0):
    out = {"warmups": warm, "timed": timed, "anchors": anchors, "sizes": {}}
    for size in sizes:
        home = os.path.join(root, "lat-%d" % size)
        P.use(home, {})
        claudentity = P.claudentity
        with claudentity.locked():
            P.curator.create_identity(claudentity.identities(), {"name": "shop", "about": "the shop service"})
        folder, shared = claudentity.identity_wiki_path("shop"), claudentity.shared_wiki()
        info = corpus.build(folder, shared, lines=size, rebuild_index=P.wiki.rebuild_index)
        if anchors:
            anchor(P, root, folder, anchors)
        session = "s-lat"
        P.basic.touch_session(session, identity=P.claudentity.identities()["shop"], transcript=os.path.join(home, "t.jsonl"))
        common.write_text(os.path.join(home, "t.jsonl"), "")
        row = {"lines": info["lines"], "pages": info["pages"]}
        start = hook("session-start", home, session, {"session_id": session, "source": "startup"})
        prompt = hook("prompt", home, session, {"session_id": session, "prompt": "hello"})
        for label, fn in (("session_start_ms", start), ("prompt_ms", prompt)):
            for _ in range(warm):
                fn()
            row[label] = metrics.percentiles(clock(fn, timed))
        row["session_start_prints_snapshot"] = b"Memory snapshot" in start()
        row["snapshot_ms"] = metrics.percentiles(clock(lambda: claudentity.memory_snapshot("shop", soul=True), timed))
        rec = P.basic.read_session(session)
        text = "user: run the tests\ntool: Bash pytest -q -> error: SystemExit: set SHOP_ENV=test"
        row["build_prompt_ms"] = metrics.percentiles(clock(lambda: P.extractor.build_prompt(rec, text), timed))
        docs = P.lookup.recall_docs(["shop"], journal=False)
        row["recall_ms"] = metrics.percentiles(clock(
            lambda: P.recall.Lexical().fit(docs).rank("run the tests with SHOP_ENV pytest", 10), timed))
        row["snapshot_chars"] = len(claudentity.memory_snapshot("shop", soul=True))
        out["sizes"][str(size)] = row
    return out
