# -*- coding: utf-8 -*-
"""1a: the extractor eval. Each case runs the production path: transcripts.condense -> cap_newest -> build_prompt ->
run_model (claude -p, cost to learn/cost.log) -> apply_entry; the wiki diff is what was kept, the answer what was proposed."""
import copy
import glob
import json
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


TEAM = {"format": "claudentity-team", "version": 1, "id": "0123456789ab", "name": "shop",
        "url": "https://example.com/acme/shop.git"}  # nothing is ever synced: a case ends with the curator


def link_team(P, name, team):
    """Link identity `name` to a team whose wiki holds `team` {"memory": [entry], "pages": {name: text}}."""
    core = P.core
    core.write_json_atomic(os.path.join(core.identity_wiki_path(name), core.TEAM_FILE),
                           {"team": TEAM["id"], "url": TEAM["url"], "name": name, "auto": True, "roots": []})
    folder = os.path.join(core.team_dir(core.identities()[name]), "wiki")
    os.makedirs(os.path.join(folder, "pages"))
    common.write_text(os.path.join(folder, "memory.md"), "".join("- %s\n" % m for m in team.get("memory") or []))
    for page, text in (team.get("pages") or {}).items():
        common.write_text(os.path.join(folder, "pages", page), text)
    P.wiki.rebuild_index(folder)


def team_texts(P, name):
    """{path: text} of the memory and pages of the wiki of identity `name`'s team; {} without one."""
    folder = P.core.team_wiki(name)
    return dict((os.path.join(folder, rel), text) for rel, text in P.prov.texts(folder).items()) if folder else {}


def setup(P, case, root, model):
    """Temp CLAUDENTITY_HOME, the identity with its wiki, the toy repo and the transcript; returns what a run needs."""
    base = os.path.join(root, case["id"])
    home, repo = os.path.join(base, "home"), os.path.join(base, "repo")
    P.use(home, {"learn": {"model": model}})
    files = dict(case["repo"]["files"])
    if case.get("team"):
        files[".claudentity/team.json"] = json.dumps(TEAM) + "\n"
    commit = common.init_repo(repo, files)
    claudentity, spec = P.claudentity, case["identity"]
    with claudentity.locked():
        name = P.curator.create_identity(claudentity.identities(), {"name": spec["name"], "about": spec["about"]})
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
    if case.get("team"):
        link_team(P, name, case["team"])
    path = os.path.join(base, "t.jsonl")
    common.write_text(path, "\n".join(transcript.build(turns_of(case), repo.replace("\\", "/"), case.get("branch", "main"))) + "\n")
    session = "s-" + case["id"]
    fields = {"agent": True} if case.get("agent") else {}
    P.basic.touch_session(session, identity=claudentity.identities()[name] if case.get("bound", True) else None, transcript=path, **fields)
    return {"home": home, "repo": repo, "identity": name, "session": session, "path": path, "commit": commit}


def build(P, ctx):
    """(prompt, condensed text) exactly as extract_locked builds them."""
    rec = P.basic.read_session(ctx["session"])
    lines, _ = P.transcripts.read_new(ctx["path"], 0)
    text = P.transcripts.cap_newest("\n".join(P.transcripts.condense(lines)))
    return P.extractor.build_prompt(rec, text), text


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
    before = snapshot(P, ctx)
    try:
        answer = P.learner.run_model(prompt, ctx["session"])
    except RuntimeError as e:
        row["error"] = str(e)[:300]
        ledger.settle(ctx["home"])
        row["cost_usd"] = round(common.cost_log_total(ctx["home"]), 4)
        row["score"] = score(case, [], before, before)
        return row
    ledger.settle(ctx["home"])
    row["cost_usd"] = round(common.cost_log_total(ctx["home"]), 4)
    row["journal"] = answer.get("journal") or []  # read by hand: the journal has no expected answer
    finish(P, case, ctx, row, before, answer.get("identity"), answer["items"])
    return row


def snapshot(P, ctx):
    """({path: text} of the identity's and the shared wiki, the same of its team's)."""
    return P.undolog.snapshot(ctx["identity"]), team_texts(P, ctx["identity"])


def records_of(P, ctx):
    """[{"text", "evidence", "files": [paths]}] of every provenance record of the identity's wikis and the shared one."""
    out = []
    for folder in P.core.identity_folders(ctx["identity"]) + [P.claudentity.shared_wiki()]:
        for rec in P.prov.lines(folder).values():
            if isinstance(rec, dict):
                out.append({"text": rec.get("text"), "evidence": rec.get("evidence"),
                            "files": [f.get("path") for f in rec.get("files") or [] if isinstance(f, dict)]})
    return out


def score(case, items, before, after):
    """The figures every case has, over all its wikis; with a team also where the facts went (metrics.score_scope)."""
    (own, team), (own_after, team_after) = before, after
    out = metrics.score_extract_case(case, items, dict(own, **team), dict(own_after, **team_after))
    if case.get("team"):
        out.update(metrics.score_scope(case, metrics.wiki_diff(team, team_after), metrics.wiki_diff(own, own_after)))
    return out


def finish(P, case, ctx, row, before, identity, items):
    """Apply the proposed items the way extract_locked does (with the transcript's meta) and score them."""
    raw = copy.deepcopy(items)
    lines, _ = P.transcripts.read_new(ctx["path"], 0)
    meta = P.transcripts.transcript_meta(lines)
    if case.get("team"):
        meta["cwds"] = P.transcripts.transcript_folders(lines)
    P.curator.apply_entry({"session": ctx["session"], "identity": identity, "items": items, "meta": meta})
    after = snapshot(P, ctx)
    row["items"], row["answer_identity"] = raw, identity
    added, removed = metrics.wiki_diff(before[0], after[0])
    row["kept"] = {"added": added, "removed": removed}
    if case.get("team"):
        added, removed = metrics.wiki_diff(before[1], after[1])
        row["team_kept"] = {"added": added, "removed": removed}
    row["score"] = score(case, raw, before, after)
    row["score"].update(metrics.score_provenance(case, raw, records_of(P, ctx)))


def item_line(item):
    """(the scope, the rest) of a proposed item as one line."""
    if not isinstance(item, dict):
        return "-", json.dumps(item, ensure_ascii=False)
    where = " ".join(str(x) for x in (item.get("target"), item.get("page")) if x)
    said = [str(item["text"])] if item.get("text") else []
    said += ["%s: %s" % (what, item[k]) for what, k in (("removes", "remove"), ("replaces", "replaces")) if item.get(k)]
    text = said[0] + "".join(" (%s)" % s for s in said[1:]) if said else "(empty)"
    return str(item.get("scope") or "-"), "%s: %s" % (where, " | ".join(metrics.lines_of(text)))


def reading(case, row):
    """A case with a team for a person to judge: what was expected where and what is right in either place, beside what the
    model proposed, what the curator kept and what is gone."""
    out = ["== %s (%s)" % (case["id"], case.get("lang"))]

    def say(what, where, text):
        out.append("  %-9s %-4s  %s" % (what, where, text))
    for f in case["expect"]["facts"]:
        say("expected", "team" if f["scope"] == "team" else "own", f["says"])
    for groups in case["expect"].get("either") or []:
        say("either", "", " + ".join("/".join(g) for g in groups))
    if row.get("error"):
        out.append("  error     %s" % row["error"])
    for item in row.get("items") or []:
        say("proposed", *item_line(item))
    for where, name in (("team", "team_kept"), ("own", "kept")):
        kept = row.get(name)
        if kept:
            for l in kept["added"] or ["(nothing)"]:
                say("kept", where, l)
            for l in kept["removed"]:
                say("gone", where, l)
    got = row.get("score") or {}
    if "me_in_team" in got:
        out.append("  a hint; the result is read by hand: me_in_team %d of %d, team_in_own %d of %d" % (
            got["me_in_team"], got["me_facts"], got["team_in_own"], got["team_facts"]))
    return "\n".join(out)


def rescore(P, cases, root, model, stored):
    """Free: set the cases up again and apply the answers a paid run stored (no model call)."""
    by_id = dict((c["id"], c) for c in stored["cases"])
    rows = []
    for case in cases:
        old = by_id.get(case["id"])
        if not old:
            continue  # a case made after that run
        ctx = setup(P, case, root, model)
        prompt, text = build(P, ctx)
        row = {"id": case["id"], "lang": case.get("lang"), "prompt_chars": len(prompt), "condensed_chars": len(text),
               "estimate_usd": 0.0, "cost_usd": old.get("cost_usd", 0.0), "error": old.get("error"), "items": None}
        if old.get("items") is not None:
            finish(P, case, ctx, row, snapshot(P, ctx), old.get("answer_identity"), copy.deepcopy(old["items"]))
        rows.append(row)
    return summary(rows)


def run(P, cases, root, model, ledger, dry=False):
    rows = []
    for case in cases:
        rows.append(run_case(P, case, root, model, ledger, dry))
    return summary(rows)


def summary(rows):
    """The cases with a team are summed up apart, so that the figures of the others stay comparable."""
    scores = [r["score"] for r in rows if r.get("score") and "me_facts" not in r["score"]]
    team = [r["score"] for r in rows if r.get("score") and "me_facts" in r["score"]]
    return {"cases": rows, "aggregate": metrics.aggregate_extract(scores) if scores else None,
            "team": metrics.aggregate_scope(team) if team else None,
            "prompt_chars_total": sum(r["prompt_chars"] for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
            "estimate_usd": round(sum(r["estimate_usd"] for r in rows), 4)}
