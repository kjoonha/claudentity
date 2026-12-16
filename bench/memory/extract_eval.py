# -*- coding: utf-8 -*-
"""1a: the extractor eval. Each case runs the production path: learn.condense -> cap_newest -> build_prompt ->
run_model (claude -p, cost to learn/cost.log) -> apply_entry; the wiki diff is what was kept, the answer what was proposed."""
import copy
import glob
import os

import common
import corpus
import metrics
import transcript


def load_cases(selected=None):
    paths = sorted(glob.glob(os.path.join(common.CASES, "extract", "*.json")))
    cases = []
    for p in paths:
        c = common.read_json(p)
        c["_path"] = p
        if not selected or any(s == c["id"] or os.path.basename(p).startswith(s) for s in selected):
            cases.append(c)
    return cases


def turns_of(case):
    turns = list(case["turns"])
    noise = case.get("noise")
    if noise:
        turns[noise["after"]:noise["after"]] = transcript.noise_turns(noise["seed"], noise["count"])
    return turns + list(case.get("tail") or [])


def setup(P, case, root, model):
    """Temp CLAUDENTITY_HOME, the identity with its wiki, the toy repo and the transcript; returns what a run needs."""
    base = os.path.join(root, case["id"])
    home, repo = os.path.join(base, "home"), os.path.join(base, "repo")
    P.use(home, {"learn": {"model": model}})
    commit = common.init_repo(repo, case["repo"]["files"])
    claudentity, spec = P.claudentity, case["identity"]
    with claudentity.locked():
        name = P.learn.create_identity(claudentity.identities(), {"name": spec["name"], "about": spec["about"]})
    folder, shared = claudentity.identity_wiki_path(name), claudentity.shared_wiki()
    if spec.get("corpus") == "large":
        corpus.build(folder, shared, large=True)
    mem = os.path.join(folder, "memory.md")
    old = open(mem, encoding="utf-8").read() if os.path.exists(mem) else ""
    common.write_text(mem, old + "".join("- %s\n" % m for m in spec.get("memory") or []))
    for page, text in (spec.get("pages") or {}).items():
        common.write_text(os.path.join(folder, "pages", page), text)
    if case.get("user_md"):
        common.write_text(os.path.join(shared, "user.md"), "".join("- %s\n" % m for m in case["user_md"]))
    P.wiki.rebuild_index(folder)
    path = os.path.join(base, "t.jsonl")
    common.write_text(path, "\n".join(transcript.build(turns_of(case), repo.replace("\\", "/"))) + "\n")
    session = "s-" + case["id"]
    fields = {"agent": True} if case.get("agent") else {}
    P.basic.touch_session(session, identity=claudentity.identities()[name] if case.get("bound", True) else None, transcript=path, **fields)
    return {"home": home, "repo": repo, "identity": name, "session": session, "path": path, "commit": commit}


def build(P, ctx):
    """(prompt, condensed text) exactly as extract_locked builds them."""
    rec = P.basic.read_session(ctx["session"])
    lines, _ = P.learn.read_new(ctx["path"], 0)
    text = P.learn.cap_newest("\n".join(P.learn.condense(lines)))
    return P.learn.build_prompt(rec, text), text


def run_case(P, case, root, model, ledger, dry=False):
    ctx = setup(P, case, root, model)
    prompt, text = build(P, ctx)
    row = {"id": case["id"], "lang": case.get("lang"), "prompt_chars": len(prompt), "condensed_chars": len(text),
           "estimate_usd": common.estimate_cost(model, len(prompt)), "cost_usd": 0.0, "error": None, "items": None}
    if dry:
        return row
    if ledger.exhausted():
        row["error"] = "budget"
        return row
    before = P.learn.snapshot(ctx["identity"])
    try:
        answer = P.learn.run_model(prompt, ctx["session"])
    except RuntimeError as e:
        row["error"] = str(e)[:300]
        ledger.settle(ctx["home"])
        row["cost_usd"] = round(common.cost_log_total(ctx["home"]), 4)
        row["score"] = metrics.score_extract_case(case, [], before, before)
        return row
    ledger.settle(ctx["home"])
    row["cost_usd"] = round(common.cost_log_total(ctx["home"]), 4)
    row["journal"] = answer.get("journal") or []  # read by hand: the journal has no expected answer
    finish(P, case, ctx, row, before, answer.get("identity"), answer["items"])
    return row


def records_of(P, ctx):
    """[{"text", "evidence", "files": [paths]}] of every provenance record of the identity's wiki and the shared one."""
    out = []
    for folder in (P.claudentity.identity_wiki_path(ctx["identity"]), P.claudentity.shared_wiki()):
        for rec in P.prov.lines(folder).values():
            if isinstance(rec, dict):
                out.append({"text": rec.get("text"), "evidence": rec.get("evidence"),
                            "files": [f.get("path") for f in rec.get("files") or [] if isinstance(f, dict)]})
    return out


def finish(P, case, ctx, row, before, identity, items):
    """Apply the proposed items the way extract_locked does (with the transcript's meta) and score them."""
    raw = copy.deepcopy(items)
    lines, _ = P.learn.read_new(ctx["path"], 0)
    P.learn.apply_entry({"session": ctx["session"], "identity": identity, "items": items,
                                "meta": P.learn.transcript_meta(lines)})
    after = P.learn.snapshot(ctx["identity"])
    row["items"], row["answer_identity"] = raw, identity
    added, removed = metrics.wiki_diff(before, after)
    row["kept"] = {"added": added, "removed": removed}
    row["score"] = metrics.score_extract_case(case, raw, before, after)
    row["score"].update(metrics.score_provenance(case, raw, records_of(P, ctx)))


def rescore(P, cases, root, model, stored):
    """Free: set the cases up again and apply the answers a paid run stored (no model call)."""
    by_id = dict((c["id"], c) for c in stored["cases"])
    rows = []
    for case in cases:
        old = by_id.get(case["id"])
        ctx = setup(P, case, root, model)
        prompt, text = build(P, ctx)
        row = {"id": case["id"], "lang": case.get("lang"), "prompt_chars": len(prompt), "condensed_chars": len(text),
               "estimate_usd": 0.0, "cost_usd": old.get("cost_usd", 0.0), "error": old.get("error"), "items": None}
        if old.get("items") is not None:
            finish(P, case, ctx, row, P.learn.snapshot(ctx["identity"]), old.get("answer_identity"), copy.deepcopy(old["items"]))
        rows.append(row)
    return summary(rows)


def run(P, cases, root, model, ledger, dry=False):
    rows = []
    for case in cases:
        rows.append(run_case(P, case, root, model, ledger, dry))
    return summary(rows)


def summary(rows):
    scores = [r["score"] for r in rows if r.get("score")]
    return {"cases": rows, "aggregate": metrics.aggregate_extract(scores) if scores else None,
            "prompt_chars_total": sum(r["prompt_chars"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
            "estimate_usd": round(sum(r["estimate_usd"] for r in rows), 4)}
