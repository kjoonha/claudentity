# -*- coding: utf-8 -*-
"""Memory benchmark runner.  eval.py {extract,pick,fresh,latency,outcome,all,compare,build-cases} [options]
Dev-only (not shipped in claudentity/). Imports the product from claudentity/bin with CLAUDENTITY_HOME pointed at a temp folder.
Python 3.6+. Model calls go through learn.run_model, so every call is in learn/cost.log and capped by --budget-usd."""
import argparse
import glob
import json
import os
import shutil
import sys
import time

import arms
import common
import extract_eval
import fresh
import latency
import metrics
import outcome
import pick_eval


def out_path(args, what):
    if args.out:
        return args.out
    return os.path.join(common.RESULTS, "%s-%s.json" % (time.strftime("%Y%m%d-%H%M%S"), what))


def save(args, what, data):
    path = out_path(args, what)
    common.write_json(path, data)
    print("wrote %s" % path)
    return path


def case_files(*patterns):
    out = []
    for p in patterns:
        out += glob.glob(os.path.join(common.CASES, p))
    return out


def cmd_build_cases(args):
    common.write_json(os.path.join(common.CASES, "pick.json"), {"queries": pick_eval.build_queries()})
    print("wrote cases/pick.json (%d queries)" % len(pick_eval.build_queries()))
    return 0


def print_extract(cases, res):
    """The figures, then each case with a team as a person judges it."""
    print(json.dumps({"aggregate": res["aggregate"], "team": res["team"]}, indent=1))
    by_id = dict((c["id"], c) for c in cases if c.get("team"))
    texts = [extract_eval.reading(by_id[r["id"]], r) for r in res["cases"] if r["id"] in by_id]
    if texts:
        text = "\nThe cases with a team, to be judged by hand (hint_me_in_team and hint_team_in_own are hints):\n\n" + "\n\n".join(texts)
        known = getattr(sys.stdout, "encoding", None) or "utf-8"
        print(text.encode(known, "backslashreplace").decode(known))  # a console may lack a character


def cmd_extract(args, P=None):
    P = P or common.Product()
    root = common.temp_root()
    ledger = common.Ledger(args.budget_usd)
    cases = extract_eval.load_cases([c for c in (args.cases or "").split(",") if c])
    model = args.model or "sonnet"
    try:
        if args.rescore:
            res = extract_eval.rescore(P, cases, root, model, common.read_json(args.rescore))
        else:
            res = extract_eval.run(P, cases, root, model, ledger, args.dry_run)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    for r in res["cases"]:
        print("%-24s prompt %6d chars  est $%.3f  %s" % (r["id"], r["prompt_chars"], r["estimate_usd"],
                                                         "" if args.dry_run else "cost $%.4f %s" % (r["cost_usd"], r["error"] or "")))
    print("total: prompt %d chars, estimate $%.3f%s" % (res["prompt_chars_total"], res["estimate_usd"],
                                                        "" if args.dry_run else ", spent $%.4f" % ledger.spent))
    if args.dry_run:
        return 0
    if args.rescore:
        res["meta"] = dict(common.read_json(args.rescore).get("meta") or {}, rescored_from=os.path.basename(args.rescore))
        save(args, "extract", res)
        print_extract(cases, res)
        return 0
    res["meta"] = common.meta(model, case_files("extract/*.json"), {"budget_usd": args.budget_usd, "spent_usd": round(ledger.spent, 4)})
    save(args, "extract", res)
    print_extract(cases, res)
    return 0


def pick_queries(args):
    queries = pick_eval.load_queries()
    return pick_eval.select(queries, args.split, args.positives, args.negatives), queries


def cmd_pick(args, P=None):
    P = P or common.Product()
    root = common.temp_root()
    model = args.model or "haiku"
    ledger = common.Ledger(args.budget_usd)
    chosen, everything = pick_queries(args)
    res = {"arms": {}, "n_queries": len(chosen), "split": args.split, "corpus": "stress" if args.stress else "large" if args.large else "normal"}
    restore = None
    try:
        home, folder, shared = pick_eval.setup_wiki(P, root, model, large=args.large, stress=args.stress)
        keys = common.read_json(os.path.join(common.CASES, "pick-keys.json")) if os.path.exists(os.path.join(common.CASES, "pick-keys.json")) else None
        restore = pick_eval.cache_settings(P)
        if args.make_keys:
            made = pick_eval.make_keys(P, folder, ledger, home)
            common.write_json(os.path.join(common.CASES, "pick-keys.json"), made)
            print("keys for %d of %d pages -> cases/pick-keys.json, spent $%.3f" % (
                made and len(made), len(os.listdir(os.path.join(folder, "pages"))), ledger.spent))
            return 0
        for arm_no in [int(a) for a in args.arms.split(",")]:
            arm = arms.build_arm(P, arm_no, root, folder, shared, "shop", keys)
            if arm.reason:
                res["arms"][str(arm_no)] = {"unavailable": arm.reason}
                print("arm %d: %s" % (arm_no, arm.reason))
                continue
            rows = pick_eval.run_arm(P, arm, chosen, ledger, home, workers=args.workers, repeat=args.repeat, dry=args.dry_run)
            chars = sum(r["prompt_chars"] for r in rows)
            est = round(len(rows) * common.estimate_cost(model, chars / max(1, len(rows))), 3)
            entry = {"rows": rows, "prompt_chars_total": chars, "estimate_usd": est}
            if not args.dry_run:
                entry["scores"] = metrics.score_pick([r for r in rows if r["open"] is not None])
                entry["errors"] = len([r for r in rows if r["error"]])
                print("arm %d: %s" % (arm_no, json.dumps(entry["scores"]["all"])))
            else:
                print("arm %d (dry run): %d calls, prompt %d chars, estimate $%.3f" % (arm_no, len(rows), chars, est))
            res["arms"][str(arm_no)] = entry
        res["lexical"] = pick_eval.lexical_report(everything, folder)
    finally:
        if restore:
            restore()
        shutil.rmtree(root, ignore_errors=True)
    print("lexical reference (test, with dev-tuned threshold): %s" % json.dumps(res["lexical"]["test"]["with_threshold"]["all"]))
    if args.dry_run:
        return 0
    res["meta"] = common.meta(model, case_files("pick.json", "pick-keys.json"), {"budget_usd": args.budget_usd, "spent_usd": round(ledger.spent, 4)})
    save(args, "pick", res)
    return 0


def cmd_fresh(args, P=None):
    root = common.temp_root()
    try:
        res = fresh.run(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    res["meta"] = common.meta(None, ())
    for name, s in res["policies"].items():
        print("%-9s recall %s precision %s false flags (touch/crlf) %s" % (name, s["recall"], s["precision"], s["false_flags_touch_crlf"]))
    if not args.dry_run:
        save(args, "fresh", res)
    return 0


def cmd_latency(args, P=None):
    P = P or common.Product()
    root = common.temp_root()
    try:
        res = latency.run(P, root, 3, args.timed, anchors=args.anchors)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    res["meta"] = common.meta(None, ())
    for size, r in sorted(res["sizes"].items(), key=lambda kv: int(kv[0])):
        print("%5s lines: session-start p50 %.0f p95 %.0f ms, prompt p50 %.0f p95 %.0f ms, snapshot p50 %.2f ms, build_prompt p50 %.2f ms" % (
            size, r["session_start_ms"]["p50"], r["session_start_ms"]["p95"], r["prompt_ms"]["p50"], r["prompt_ms"]["p95"],
            r["snapshot_ms"]["p50"], r["build_prompt_ms"]["p50"]))
    if not args.dry_run:
        save(args, "latency", res)
    return 0


def cmd_outcome(args, P=None):
    """Cold vs warm sessions on toy repos with a trap (outcome.py); not part of `all`: it runs real sessions."""
    return outcome.cmd_outcome(args, save)


def cmd_all(args):
    P = common.Product()
    code = 0
    for fn, what in ((cmd_extract, "extract"), (cmd_pick, "pick"), (cmd_fresh, "fresh"), (cmd_latency, "latency")):
        args.out = None
        code = fn(args, P) or code
    return code


def flat(d, prefix=""):
    out = {}
    for k, v in sorted(d.items()):
        if isinstance(v, dict):
            out.update(flat(v, prefix + k + "."))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            out[prefix + k] = v
    return out


def cmd_recall(args, P=None):
    """Free: `claudentity recall`'s scorer (the product's recall.hybrid over learn.recall_docs: BM25, fused with the local
    embeddings when they are installed and --embed is not off) against the naive BM25 reference, recall@3 by
    language, on the pick queries and corpus. No model call. The embeddings are looked for in $CLAUDENTITY_EMBED_HOME
    (the run's CLAUDENTITY_HOME is a temp folder)."""
    P = P or common.Product()
    rec = P.learn.recall
    if args.embed == "off":
        os.environ["CLAUDENTITY_EMBED"] = "0"
    import embed
    embed.reset()
    if args.center is not None:
        rec.CENTER = args.center == "on"
    root = common.temp_root()
    _, everything = pick_queries(args)
    try:
        _, folder, _ = pick_eval.setup_wiki(P, root, "haiku", large=args.large, stress=args.stress)
        docs = P.learn.recall_docs(["shop"], journal=False)
        keyed = []
        for d in docs:
            wiki, rel = d.rel.split(" ", 1)
            if wiki != "shop":
                keyed.append(None)
            elif rel == "memory.md":
                keyed.append("memory.md#" + arms.memory_id(d.text))
            else:
                keyed.append(rel)
        use = embed.available()
        if args.embed == "on" and not use:
            raise SystemExit("--embed on: no embeddings here (set CLAUDENTITY_EMBED_HOME to where `claudentity setup embeddings` put them)")
        rows = []
        started = time.time()
        for q in everything:
            top, seen = [], set()
            for i, c in rec.hybrid(docs, q["q"], 50):
                if keyed[i] and keyed[i] not in seen:
                    seen.add(keyed[i])
                    top.append([keyed[i], c])
                if len(top) == 3:
                    break
            rows.append({"id": q["id"], "lang": q["lang"], "need": q["need"], "split": q["split"], "top": top})
        test = [r for r in rows if args.split == "all" or r["split"] == args.split]
        res = {"corpus": "stress" if args.stress else "large" if args.large else "normal",
               "split": args.split, "product": metrics.score_lexical(test),
               "reference": pick_eval.lexical_report(everything, folder)[args.split]["no_threshold"],
               "embeddings": use, "center": rec.CENTER if use else None, "docs": len(docs),
               "seconds": round(time.time() - started, 2)}
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("%-10s %-22s %-22s" % ("language", "claudentity recall recall@3", "naive BM25 recall@3"))
    for lang in sorted(res["product"]):
        print("%-10s %-22s %-22s" % (lang, res["product"][lang].get("recall_at_3"), (res["reference"].get(lang) or {}).get("recall_at_3")))
    if args.out:
        common.write_json(args.out, res)
    return 0


def cmd_compare(args):
    if len(args.files) != 2:
        print("compare takes two result files: baseline then new")
        return 2
    a, b = [flat(common.read_json(p)) for p in args.files]
    print("%-60s %10s %10s %10s" % ("metric", "baseline", "new", "delta"))
    for k in sorted(set(a) & set(b)):
        print("%-60s %10s %10s %10s" % (k, a[k], b[k], round(b[k] - a[k], 4)))
    return 0


def parser():
    p = argparse.ArgumentParser(prog="eval.py", description=__doc__)
    p.add_argument("what", choices=["extract", "pick", "fresh", "latency", "outcome", "all", "compare", "build-cases", "recall", "gitseed"])
    p.add_argument("files", nargs="*", help="compare: baseline and new result files")
    p.add_argument("--model", help="extract and outcome default sonnet, pick default haiku")
    p.add_argument("--budget-usd", type=float, default=3.0)
    p.add_argument("--cases", help="extract: comma separated case ids or number prefixes")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--tasks", help="outcome: comma separated task ids or prefixes (default all)")
    p.add_argument("--max-turns", type=int, default=outcome.MAX_TURNS, help="outcome: --max-turns of each session")
    p.add_argument("--arms", default="1")
    p.add_argument("--outcome-arms", default="cold,warm", help="outcome: comma separated cold, warm, git")
    p.add_argument("--split", default="test", choices=["dev", "test", "all"])
    p.add_argument("--positives", type=int, default=60)
    p.add_argument("--negatives", type=int, default=20)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--timed", type=int, default=30)
    p.add_argument("--rescore", metavar="RESULT", help="extract: apply the answers a paid run stored, no model call")
    p.add_argument("--anchors", type=int, default=0, help="latency: provenance records anchored to files (every fifth file edited)")
    p.add_argument("--large", action="store_true", help="pick: the ~90 page corpus (its index is over the budget)")
    p.add_argument("--stress", action="store_true", help="pick: the 200 page corpus with near-miss `when:` lines")
    p.add_argument("--make-keys", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="print prompt sizes and the estimated cost; call no model")
    p.add_argument("--out")
    p.add_argument("--gitseed-identity", help="gitseed: an identity of your own claudentity home (the truth)")
    p.add_argument("--gitseed-repo", help="gitseed: the repository its sessions worked in")
    p.add_argument("--embed", default="auto", choices=["auto", "on", "off"], help="recall: the local embeddings")
    p.add_argument("--center", choices=["on", "off"], help="recall: mean-center the vectors (default recall.CENTER)")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    fn = {"extract": cmd_extract, "pick": cmd_pick, "fresh": cmd_fresh, "latency": cmd_latency, "outcome": cmd_outcome, "all": cmd_all,
          "compare": cmd_compare, "build-cases": cmd_build_cases, "recall": cmd_recall,
          "gitseed": lambda a: __import__("gitseed").cmd_gitseed(a, save)}[args.what]
    return fn(args)


if __name__ == "__main__":
    sys.exit(main())
