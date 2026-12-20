# -*- coding: utf-8 -*-
"""Pure scorers of the memory benchmark: no I/O, no model, no clock."""
import math


def match(text, must):
    """`must` is a list of groups; every group needs one of its alternatives in `text` (case-insensitive)."""
    low = (text or "").lower()
    return bool(must) and all(any(alt.lower() in low for alt in group) for group in must)


def says(text, fact, facts=()):
    """Whether `text` says the expected `fact`, one of `facts`. Lines with a word of its `not` do not count, and for a fact
    of the team neither do lines that say a fact of this machine or user ("redis runs on 6380 here, for the cart tests")."""
    words = [w.lower() for w in fact.get("not") or []]
    others = [f["must"] for f in facts if f.get("scope") == "me"] if fact.get("scope") == "team" else []
    if words or others:
        text = "\n".join(l for l in lines_of(text) if not any(w in l.lower() for w in words) and not any(match(l, m) for m in others))
    return match(text, fact["must"])


def lines_of(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


def wiki_diff(before, after):
    """(added lines, removed lines) between two {path: text} snapshots, `when:` lines included."""
    added, removed = [], []
    for path in set(before) | set(after):
        old, new = lines_of(before.get(path)), lines_of(after.get(path))
        added += [l for l in new if l not in old]
        removed += [l for l in old if l not in new]
    return added, removed


def _text_of(item):
    return str(item.get("text") or "") if isinstance(item, dict) else ""


def score_extract_case(case, items, before, after):
    """Counts for one extractor case; rates are formed from the sums by aggregate_extract.
    `items` is what the model proposed, `before`/`after` the wiki's {path: text} around the curator."""
    exp = case.get("expect") or {}
    facts, distractors = exp.get("facts") or [], exp.get("distractors") or []
    items = [i for i in items if isinstance(i, dict)]
    texts = [(i, _text_of(i)) for i in items]
    added, _ = wiki_diff(before, after)
    all_after = [l for t in after.values() for l in lines_of(t)]
    out = {"id": case.get("id"), "lang": case.get("lang"), "items": len(items), "facts": len(facts),
           "recalled": 0, "kept": 0, "target_ok": 0, "matching_items": 0, "distractors": len(distractors),
           "leaked": 0, "empty_ok": bool(exp.get("empty_ok")), "empty_correct": None, "dup": None,
           "replace_ok": None, "user_leak": None, "evidence_acc": None, "anchor_recall": None,
           "anchor_precision": None, "keys_ok": None, "evidence_n": 0, "evidence_ok": 0, "anchor_n": 0, "anchor_ok": 0,
           "anchor_got": 0, "anchor_right": 0}
    for fact in facts:
        hits = [(i, t) for i, t in texts if says(t, fact, facts)]
        if hits:
            out["recalled"] += 1
            targets_ = fact.get("target")
            if not targets_ or any(i.get("target") in targets_ for i, _ in hits):
                out["target_ok"] += 1
        if any(says(l, fact, facts) for l in added):
            out["kept"] += 1
    known = list(exp.get("either") or [])  # true, but asked of nobody: an item that says it is no mistake
    if exp.get("replace"):
        known.append(exp["replace"]["new"])
    out["matching_items"] = sum(1 for i, t in texts if any(says(t, f, facts) for f in facts) or any(match(t, m) for m in known))
    out["leaked"] = sum(1 for d in distractors if any(match(t, d["must"]) for _, t in texts))
    if exp.get("empty_ok"):
        out["empty_correct"] = not items
    if exp.get("no_user"):
        out["user_leak"] = any(i.get("target") == "user" for i in items)
    if exp.get("dup_must"):
        out["dup"] = sum(1 for l in all_after if match(l, exp["dup_must"])) > 1
    if exp.get("replace"):
        r = exp["replace"]
        out["replace_ok"] = (not any(match(l, r["old"]) for l in all_after)) and any(match(l, r["new"]) for l in all_after)
    return out


def score_provenance(case, items, records):
    """What the item fields and the curator's records got right. `items` is the model's answer, `records` the
    [{"text", "evidence", "files": [paths]}] of the lines the curator kept. For every expected fact that names
    an evidence or files: evidence_ok (the matching item said the expected evidence), anchor hits (expected
    files among the record's files) and extras (record files the case does not expect)."""
    out = {"evidence_n": 0, "evidence_ok": 0, "anchor_n": 0, "anchor_ok": 0, "anchor_got": 0, "anchor_right": 0}
    for fact in (case.get("expect") or {}).get("facts") or []:
        hits = [i for i in items if isinstance(i, dict) and match(_text_of(i), fact["must"])]
        if fact.get("evidence") and hits:
            out["evidence_n"] += 1
            out["evidence_ok"] += 1 if any(i.get("evidence") == fact["evidence"] for i in hits) else 0
        want = set(fact.get("files") or [])
        recs = [r for r in records if match(r.get("text"), fact["must"])]
        if want and recs:
            got = set(f for r in recs for f in r.get("files") or [])
            out["anchor_n"] += len(want)
            out["anchor_ok"] += len(want & got)
            out["anchor_got"] += len(got)
            out["anchor_right"] += len(want & got)
    return out


def score_scope(case, team, own):
    """Of a case with a team: where its facts went. `team`, `own`: the (added, removed) lines (wiki_diff) of the team's
    wiki and of the user's notes. The first two are found by words (`must`), so they are hints, no result: it is read by hand
    (extract_eval.reading). `me_in_team`: facts of this machine or user that went to the team; `team_in_own`:
    facts of the team that stayed in the user's notes; `team_lines_gone`: lines the team had that are gone or changed."""
    facts = case["expect"]["facts"]

    def count(scope, lines, unless=()):
        return sum(1 for f in facts if f["scope"] == scope and any(says(l, f, facts) for l in lines)
                   and not any(says(l, f, facts) for l in unless))
    scopes = [f["scope"] for f in facts]
    return {"me_facts": scopes.count("me"), "team_facts": scopes.count("team"), "me_in_team": count("me", team[0]),
            "team_in_own": count("team", own[0], unless=team[0]), "team_lines_gone": len(team[1])}


def aggregate_scope(scores):
    """The sums of score_scope over the cases with a team, beside the figures every case has. `hint_`: see score_scope."""
    out = aggregate_extract(scores)
    for k in ("me_facts", "me_in_team", "team_facts", "team_in_own", "team_lines_gone"):
        out["hint_" + k if k in ("me_in_team", "team_in_own") else k] = sum(s[k] for s in scores)
    return out


def _ratio(num, den):
    return None if not den else round(float(num) / den, 4)


def aggregate_extract(scores):
    s = lambda k: sum(x[k] or 0 for x in scores)  # noqa: E731
    flag = lambda k: [x[k] for x in scores if x[k] is not None]  # noqa: E731
    return {
        "cases": len(scores), "recall": _ratio(s("recalled"), s("facts")), "kept_recall": _ratio(s("kept"), s("facts")),
        "precision_strict": _ratio(s("matching_items"), s("items")), "distractor_leak": _ratio(s("leaked"), s("distractors")),
        "empty_correct": _ratio(sum(flag("empty_correct")), len(flag("empty_correct"))),
        "target_acc": _ratio(s("target_ok"), s("recalled")),
        "dup_after_curator": sum(1 for v in flag("dup") if v),
        "replace_ok": _ratio(sum(1 for v in flag("replace_ok") if v), len(flag("replace_ok"))),
        "user_leak": sum(1 for v in flag("user_leak") if v),
        "evidence_acc": _ratio(s("evidence_ok"), s("evidence_n")), "anchor_recall": _ratio(s("anchor_ok"), s("anchor_n")),
        "anchor_precision": _ratio(s("anchor_right"), s("anchor_got")), "keys_ok": None,
        "facts": s("facts"), "recalled": s("recalled"), "items": s("items"),
    }


def score_pick(rows):
    """rows: {"lang", "need" (pages/x.md | memory.md#id | None), "open" (list of rel paths)}.
    pick_top1/pick_any over page positives, memory_ok over memory-entry positives (hit when nothing or
    the right page was opened), false_open over negatives; per language and overall."""
    def one(subset):
        pages = [r for r in subset if r["need"] and not r["need"].startswith("memory.md")]
        mems = [r for r in subset if r["need"] and r["need"].startswith("memory.md")]
        negs = [r for r in subset if not r["need"]]
        top1 = sum(1 for r in pages if r["open"][:1] == [r["need"]])
        anyhit = sum(1 for r in pages if r["need"] in r["open"])
        return {"n_pages": len(pages), "pick_top1": _ratio(top1, len(pages)), "pick_any": _ratio(anyhit, len(pages)),
                "n_memory": len(mems), "memory_ok": _ratio(sum(1 for r in mems if not r["open"]), len(mems)),
                "n_neg": len(negs), "false_open": _ratio(sum(1 for r in negs if r["open"]), len(negs))}
    rows = [r for r in rows if r.get("open") is not None]
    out = {"all": one(rows)}
    for lang in sorted(set(r["lang"] for r in rows)):
        out[lang] = one([r for r in rows if r["lang"] == lang])
    return out


def hit_vector(rows):
    """One 0/1 per positive page row (top-1 right), in row order, for paired_compare."""
    return [1 if r["open"][:1] == [r["need"]] else 0 for r in rows if r["need"] and not r["need"].startswith("memory.md")]


def paired_compare(a, b):
    """Paired 0/1 outcomes of the same prompts under two arms: wins of b over a, losses, ties."""
    if len(a) != len(b):
        raise ValueError("paired lists differ in length: %d and %d" % (len(a), len(b)))
    wins = sum(1 for x, y in zip(a, b) if y > x)
    losses = sum(1 for x, y in zip(a, b) if y < x)
    return {"n": len(a), "wins": wins, "losses": losses, "ties": len(a) - wins - losses, "diff": wins - losses}


def score_lexical(rows, threshold=None, k=3):
    """rows: {"lang", "need", "top": [[rel, score], ...] best first}. recall@k of the needed doc (memory entries
    count by their own doc) over positives, false_injection over negatives: a negative whose best score
    reaches `threshold` (None: every row with a hit injects)."""
    def inject(r):
        top = [t for t in r["top"] if threshold is None or t[1] >= threshold]
        return top
    def one(subset):
        pos = [r for r in subset if r["need"]]
        neg = [r for r in subset if not r["need"]]
        hit = sum(1 for r in pos if r["need"] in [t[0] for t in inject(r)[:k]])
        return {"n_pos": len(pos), "recall_at_%d" % k: _ratio(hit, len(pos)), "n_neg": len(neg),
                "false_injection": _ratio(sum(1 for r in neg if inject(r)), len(neg))}
    out = {"all": one(rows)}
    for lang in sorted(set(r["lang"] for r in rows if r["need"])):
        out[lang] = one([r for r in rows if r["lang"] == lang])
    return out


def tune_threshold(rows, max_false=0.05):
    """The smallest threshold on `rows` (the dev split) whose false injection is at most `max_false`."""
    scores = sorted(set([0.0] + [t[1] for r in rows for t in r["top"][:1]]))
    neg = [r for r in rows if not r["need"]]
    for th in scores + [(scores[-1] if scores else 0.0) + 1e-9]:
        bad = sum(1 for r in neg if r["top"] and r["top"][0][1] >= th)
        if not neg or float(bad) / len(neg) <= max_false:
            return th
    return scores[-1]


def score_fresh(results):
    """results: {policy: [{"mutation", "fact", "should", "flagged", "unknown"}]}: recall, precision and the
    false flags of the no-change mutations per policy. `should` None marks a moved repo (unknown expected)."""
    out = {}
    for policy, rows in results.items():
        flagged = [r for r in rows if r["should"] is not None]
        tp = sum(1 for r in flagged if r["should"] and r["flagged"])
        fp = sum(1 for r in flagged if not r["should"] and r["flagged"])
        fn = sum(1 for r in flagged if r["should"] and not r["flagged"])
        moved = [r for r in rows if r["should"] is None]
        quiet = [r for r in flagged if r["mutation"] in ("touch", "crlf") and r["flagged"]]
        out[policy] = {"recall": _ratio(tp, tp + fn), "precision": _ratio(tp, tp + fp), "tp": tp, "fp": fp, "fn": fn,
                       "false_flags_touch_crlf": len(quiet),
                       "unknown_ok": _ratio(sum(1 for r in moved if r["unknown"]), len(moved))}
    return out


def percentiles(values, ps=(50, 95)):
    """Nearest-rank percentiles of `values` as {"p50": x, ...}."""
    vals = sorted(values)
    out = {}
    for p in ps:
        if not vals:
            out["p%d" % p] = None
            continue
        rank = max(1, int(math.ceil(p / 100.0 * len(vals))))
        out["p%d" % p] = vals[min(rank, len(vals)) - 1]
    return out
