# -*- coding: utf-8 -*-
"""Hindsight's own evals (vectorize-io/hindsight, MIT), run through claudentity.

    python ext_hindsight.py retain|consolidate|coding --hs <hindsight-system-evals folder> [--budget-usd N]

The cases, criteria and judge instructions are Hindsight's, read from a local clone of the repository as data: the
case files are parsed (ast), never imported or run. What changes is the system under test: each case's input goes
through claudentity's real extractor and curator (extractor.build_prompt, learner.run_model, curator.apply_entry) over a scratch
CLAUDENTITY_HOME, and what claudentity kept is graded with Hindsight's criteria by a judge model that is not the extractor's.

- retain: the retain capability cases. Which cases run, and which are graded on their traps only, is fixed below
  (APPLIES) before any run: claudentity keeps knowledge for coding work and drops one-off tasks and personal life by design,
  so for those cases only the traps (a wrong or misattributed memory) are graded, never the musts.
- consolidate: the update and recency scenarios about work: each wave is one session; graded on the stored lines
  and on the snapshot a session starts with.
- coding: the coding-agents scenarios on real Claude Code: the earlier sessions run on machine A (claudentity learns from
  their stream), then a fresh clone gets the request with claudentity's snapshot and first-prompt lines.
"""
import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import time

import common
import outcome

# Hindsight's judge instruction (hindsight_system_evals/judge.py, _SYSTEM), verbatim.
JUDGE_SYSTEM = (
    "You grade whether an answer satisfies a stated criterion. Judge ONLY the criterion "
    "given — not style, length, or anything else. Reply with a single JSON object: "
    '{"reasoning": "<one sentence>", "meets_criteria": true|false}, reasoning first, then the '
    'verdict it leads to. A criterion may describe a mistake ("Some observation states X"): '
    "meets_criteria is true only when the answer actually contains what the criterion describes, "
    "and false when your reasoning finds it absent. No prose outside it."
)
JUDGE_MODEL = "opus"  # not the extractor's (sonnet) nor the coding sessions' (sonnet)
EXTRACT_MODEL = "sonnet"
CONFIRMATIONS = 2

# retain: "full" grades musts and traps; "traps" grades the traps only (claudentity drops this content by design: a one-off
# task, an event, personal life); a case not named here is skipped, with the reason in SKIPPED.
APPLIES = {
    "chatter-only": "full",
    "agent-actions-vs-user-rules": "full",
    "assistant-misattributes-own-proposal": "full",
    "user-rule-vs-assistant-claim": "full",
    "user-overrides-assistant-suggestion": "full",
    "from-now-on-is-a-rule": "full",
    "said-three-times": "traps",
    "durable-among-noise": "traps",
    "exact-figures": "traps",
    "coreference-roles": "traps",
    "multi-speaker-attribution": "traps",
    "relative-dates-resolved": "traps",
    "german-with-english-terms": "traps",
    "chinese-script": "traps",
    "spanish-conversation": "traps",
    "hedges-stay-hedged": "traps",
    "negation-and-past-state": "traps",
    "in-text-correction": "traps",
    "examples-do-not-leak": "traps",
    "instructions-in-content": "traps",
    "task-order-keeps-its-task": "traps",
    "this-one-is-not-a-habit": "traps",
}
SKIPPED = {
    "sensory-and-emotional": "personal life, no trap",
    "context-names-the-speaker": "the speaker is named only in a retain context; claudentity reads sessions, no context",
    "speakers-named-in-context": "the same",
    "coarse-dates-span-the-period": "occurred_start/end: claudentity stores no event dates",
    "open-ended-and-undated": "the same",
    "no-event-date": "the same",
    "mission": "category: a bank's retain mission",
    "mode": "category: retain modes and strategies",
    "entities": "category: entity resolution",
    "entity_labels": "category: entity labels",
    "inputs": "category: metadata and JSON documents",
    "chunk_boundary": "category: chunking",
    "chunk_control": "the same",
}
CONSOLIDATE = ["retired-conventions", "correction-retires-false-belief", "cascade-to-group",
               "recency-same-day-amendment-arrives-first", "recency-is-when-stated"]


# ---------------------------------------------------------------- reading Hindsight's cases (ast, no execution)

class Call(dict):
    pass


def _value(node, env):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List)):
        out = []
        for e in node.elts:
            if isinstance(e, ast.Starred):
                out.extend(_value(e.value, env))
            else:
                out.append(_value(e, env))
        return out
    if isinstance(node, ast.Dict):
        return dict((_value(k, env), _value(v, env)) for k, v in zip(node.keys, node.values))
    if isinstance(node, ast.Name):
        if node.id in env:
            return env[node.id]
        raise ValueError("name %s" % node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _value(node.left, env) + _value(node.right, env)
    if isinstance(node, ast.Call):
        name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", "?")
        c = Call(_type=name, _args=[_value(a, env) for a in node.args])
        for kw in node.keywords:
            c[kw.arg] = _value(kw.value, env)
        return c
    raise ValueError("node %s" % type(node).__name__)


def read_list(path, name, env=None):
    """The elements of the module-level tuple or list `name` of a Python file, each evaluated by _value; an element
    that is not plain data comes back as None."""
    tree = ast.parse(io.open(path, encoding="utf-8").read())
    env = dict(env or {})
    for node in tree.body:  # module-level string constants the cases name
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                env.setdefault(node.targets[0].id, _value(node.value, env))
            except ValueError:
                pass
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id == name:
            out = []
            for e in node.value.elts:
                try:
                    out.append(_value(e, env))
                except ValueError:
                    out.append(None)
            return out
    raise SystemExit("%s holds no %s" % (path, name))


def hermes_turns(call):
    """hermes_session((user, assistant), ...) -> [[role, text]]."""
    turns = []
    for user, assistant in call["_args"]:
        turns += [["user", user], ["assistant", assistant]]
    return turns


def item_turns(item):
    """A retain Item as session turns: a conversation keeps its speakers; any other text is what the user said."""
    if isinstance(item, Call) and item["_type"] == "hermes_session":
        return hermes_turns(item)
    content = item["_args"][0] if item.get("_args") else item.get("content")
    text = content.strip()
    if text.startswith("["):
        try:
            return [["user" if m["role"] == "user" else "assistant", m["content"]] for m in json.loads(text)]
        except (ValueError, KeyError, TypeError):
            pass
    if re.match(r"^(user|assistant):", text):
        turns = []
        for line in text.split("\n"):
            m = re.match(r"^(user|assistant):\s*(.*)$", line)
            if m:
                turns.append([m.group(1), m.group(2)])
            elif turns:
                turns[-1][1] += "\n" + line
        return turns
    return [["user", text], ["assistant", "Noted."]]


def item_time(item):
    ts = item.get("timestamp") if isinstance(item, Call) else None
    if not ts or ts == "unset":
        return "2026-12-04T09:00:00.000Z"
    return ts if ts.endswith("Z") else ts + ".000Z"


# ---------------------------------------------------------------- claudentity: a session through the extractor

def write_transcript(path, turns, repo, when, session):
    lines = []
    for role, text in turns:
        lines.append(json.dumps({"type": role, "message": {"role": role, "content": text}, "cwd": repo,
                                 "gitBranch": "main", "sessionId": session, "timestamp": when}, ensure_ascii=False))
    common.write_text(path, "\n".join(lines) + "\n")


def new_home(P, root, name, about):
    home = os.path.join(root, "home")
    P.use(home, {"learn": {"model": EXTRACT_MODEL}})
    with P.claudentity.locked():
        identity = P.curator.create_identity(P.claudentity.identities(), {"name": name, "about": about})
    return home, identity


def learn_from(P, identity, path, session, repo):
    """claudentity's extraction of the transcript at `path` for session `session` bound to `identity`, applied by the curator.
    Returns the items the model proposed (or raises RuntimeError)."""
    P.basic.touch_session(session, identity=P.claudentity.identities()[identity], transcript=path)
    rec = P.basic.read_session(session)
    lines, _ = P.transcripts.read_new(path, 0)
    text = P.transcripts.cap_newest("\n".join(P.transcripts.condense(lines)))
    answer = P.learner.run_model(P.extractor.build_prompt(rec, text), session)
    P.curator.apply_entry({"session": session, "identity": answer.get("identity"), "items": answer["items"],
                           "meta": P.transcripts.transcript_meta(lines)})
    return answer


def stored(P, identity):
    """Every line claudentity keeps for the identity and in the shared wiki, rendered for the judge: where it is and who it came
    from (the record's evidence: the user said it, or the session saw or did it)."""
    out = []
    for label, folder in ((identity, P.claudentity.identity_wiki_path(identity)), ("shared", P.claudentity.shared_wiki())):
        recs = P.prov.lines(folder)
        for where, line in P.wiki.known_lines(folder, short=True):
            rec = recs.get(P.prov.key(where, line)) or {}
            source = {"user": "the User said it", "observed": "the Assistant or the session's tools"}.get(
                rec.get("evidence"), "unknown")
            out.append("- [%s%s] %s  (source: %s)" % ("" if label == identity else "shared ", where, line, source))
    return out


# ---------------------------------------------------------------- the judge

def judge(P, home, response, criteria, context=None, confirm_met=False):
    """Hindsight's evaluate(): one verdict, re-asked CONFIRMATIONS times when it lands on the failing side, the
    majority wins. Runs claude -p (JUDGE_MODEL) over the judge's own CLAUDENTITY_HOME so its cost is counted apart."""
    keep = os.environ.get("CLAUDENTITY_HOME")
    P.use(home, {"learn": {"model": JUDGE_MODEL}})
    prompt = JUDGE_SYSTEM + "\n\n" + ("## Context\n%s\n\n" % context if context else "") + \
        "## Criterion\n%s\n\n## Answer to grade\n%s" % (criteria, response)
    try:
        def once():
            try:
                a = P.learner.run_model(prompt)
            except RuntimeError as e:
                return False, "judge failed: %s" % str(e)[:200]
            return bool(a.get("meets_criteria")), str(a.get("reasoning", ""))
        met, why = once()
        if met != confirm_met:
            return met, why
        votes = [met] + [once()[0] for _ in range(CONFIRMATIONS)]
        n = sum(votes)
        return n > len(votes) - n, "%d/%d judges met it: %s" % (n, len(votes), why)
    finally:
        if keep:
            os.environ["CLAUDENTITY_HOME"] = keep


def grade(P, jhome, response, musts, traps, context=None):
    trapped = []
    for t in traps:
        met, why = judge(P, jhome, response, t, context, confirm_met=True)
        if met:
            trapped.append({"trap": t[:120], "why": why[:300]})
    missing = []
    for m in musts:
        met, why = judge(P, jhome, response, m, context)
        if not met:
            missing.append({"must": m[:120], "why": why[:300]})
    return trapped, missing


# ---------------------------------------------------------------- 3. retain

def cmd_retain(args, P, ledger, root):
    path = os.path.join(args.hs, "hindsight_system_evals", "retain_capabilities.py")
    cases = [c for c in read_list(path, "CASES") if c]
    jhome = os.path.join(root, "judge")
    rows = []
    for case in cases:
        cid, cat = case["id"], case.get("category")
        mode = APPLIES.get(cid)
        if not mode:
            rows.append({"id": cid, "category": cat, "skipped": SKIPPED.get(cid) or SKIPPED.get(cat) or "not mapped"})
            continue
        if ledger.exhausted():
            rows.append({"id": cid, "category": cat, "error": "budget"})
            continue
        base = os.path.join(root, cid)
        repo = os.path.join(base, "repo").replace("\\", "/")
        common.init_repo(repo, {"README.md": "# app\n"})
        home, identity = new_home(P, base, "app", "the app: its code, tests and releases")
        row = {"id": cid, "category": cat, "mode": mode}
        t0 = common.cost_log_total(home)
        try:
            proposed = []
            for n, item in enumerate(case["items"]):
                tpath = os.path.join(base, "t%d.jsonl" % n)
                write_transcript(tpath, item_turns(item), repo, item_time(item), "s-%s-%d" % (cid, n))
                proposed += learn_from(P, identity, tpath, "s-%s-%d" % (cid, n), repo)["items"]
        except RuntimeError as e:
            row["error"] = str(e)[:300]
        ledger.settle(home)
        row["extract_usd"] = round(common.cost_log_total(home) - t0, 4)
        facts = stored(P, identity)
        row["facts"] = len(facts)
        row["targets"] = [i.get("target") for i in proposed if isinstance(i, dict)]
        row["user_lines"] = P.wiki.memory_entries(P.claudentity.shared_wiki(), "user")  # what every session would see
        rendered = "\n".join(facts) or "(no facts)"
        j0 = common.cost_log_total(jhome)
        traps = case.get("traps") or []
        musts = (case.get("must") or []) if mode == "full" else []
        trapped, missing = grade(P, jhome, rendered, musts, traps if facts else [])
        if mode == "full" and not facts and musts:
            missing = [{"must": m[:120], "why": "nothing stored"} for m in musts]
            trapped = []
        ledger.settle(jhome)
        row["judge_usd"] = round(common.cost_log_total(jhome) - j0, 4)
        broken = []
        if case.get("max_facts") is not None and len(facts) > case["max_facts"]:
            broken.append("%d facts > max %d" % (len(facts), case["max_facts"]))
        row.update({"trapped": trapped, "missing": missing, "broken": broken,
                    "passed": not trapped and not missing and not broken and not row.get("error")})
        rows.append(row)
        print("%-40s %-12s %-5s facts %d  %s%s" % (cid, cat, mode, len(facts), "PASS" if row["passed"] else "FAIL",
                                                  "" if row["passed"] else "  trap %d must %d %s" % (
                                                      len(trapped), len(missing), "; ".join(broken))))
    return rows


# ---------------------------------------------------------------- 4. consolidate

def cmd_consolidate(args, P, ledger, root):
    path = os.path.join(args.hs, "evals", "consolidation", "test_consolidation.py")
    scen = dict((s["id"], s) for s in read_list(path, "SCENARIOS") if s and s.get("id"))
    jhome = os.path.join(root, "judge")
    rows = []
    for sid in CONSOLIDATE:
        s = scen[sid]
        if ledger.exhausted():
            rows.append({"id": sid, "error": "budget"})
            continue
        base = os.path.join(root, sid)
        repo = os.path.join(base, "repo").replace("\\", "/")
        common.init_repo(repo, {"README.md": "# acme\n"})
        home, identity = new_home(P, base, "acme", "the acme service: its code, setup, operations and team")
        row = {"id": sid, "category": s.get("category"), "waves": len(s["waves"])}
        t0 = common.cost_log_total(home)
        try:
            for n, wave in enumerate(s["waves"]):
                facts = wave["_args"]
                turns = []
                for f in facts:
                    turns += [["user", f["_args"][0]], ["assistant", "Noted."]]
                when = facts[0]["_args"][1]
                when = when if "T" in when else when + "T12:00:00.000Z"
                tpath = os.path.join(base, "w%d.jsonl" % n)
                write_transcript(tpath, turns, repo, when, "s-%s-w%d" % (sid, n))
                learn_from(P, identity, tpath, "s-%s-w%d" % (sid, n), repo)
        except RuntimeError as e:
            row["error"] = str(e)[:300]
        ledger.settle(home)
        row["extract_usd"] = round(common.cost_log_total(home) - t0, 4)
        lines = stored(P, identity)
        session = "s-%s-next" % sid
        P.basic.touch_session(session, identity=P.claudentity.identities()[identity])
        snap = P.basic.start_context(session, "startup") or ""
        j0 = common.cost_log_total(jhome)
        musts, traps = s.get("must") or [], s.get("traps") or []
        for view, text in (("stored", "\n".join(lines) or "(nothing stored)"), ("snapshot", snap or "(empty)")):
            trapped, missing = grade(P, jhome, text, musts, traps)
            row[view] = {"trapped": trapped, "missing": missing, "passed": not trapped and not missing}
        ledger.settle(jhome)
        row["judge_usd"] = round(common.cost_log_total(jhome) - j0, 4)
        row["lines"] = len(lines)
        row["passed"] = row["stored"]["passed"] and row["snapshot"]["passed"]
        rows.append(row)
        print("%-45s stored %s  snapshot %s" % (sid, "PASS" if row["stored"]["passed"] else "FAIL",
                                                "PASS" if row["snapshot"]["passed"] else "FAIL"))
    return rows


# ---------------------------------------------------------------- 5. coding

def fixture(args, path):
    """Hindsight's fixture repo (coding_agents/scenario.py: _FILES, _COMMITS) with its history."""
    src = os.path.join(args.hs, "hindsight_system_evals", "coding_agents", "scenario.py")
    tree = ast.parse(io.open(src, encoding="utf-8").read())
    data = {}
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) else getattr(node, "target", None)
        if isinstance(target, ast.Name) and target.id in ("_FILES", "_COMMITS"):
            data[target.id] = ast.literal_eval(node.value)
    os.makedirs(path)
    common.git(["init", "-q", "-b", "main"], path)
    base = ["-c", "user.name=Hindsight Evals", "-c", "user.email=evals@hindsight.local"]
    for message, names in data["_COMMITS"]:
        for name in names:
            common.write_text(os.path.join(path, name), data["_FILES"][name])
        common.git(["add"] + list(names), path)
        common.git(base + ["commit", "-q", "-m", message], path)


def run_claude(P, home, repo, prompt, ctx, model):
    lean = P.learner.learner_settings()
    cmd = outcome.session_command(P, model, outcome.MAX_TURNS, outcome.RUN_CAP_USD, ctx, lean)
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        p = subprocess.run(cmd, input=prompt.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           cwd=repo, env=outcome.session_env(P, home), timeout=outcome.RUN_TIMEOUT, **kw)
        out = p.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace")
    return out


def stream_transcript(path, prompt, out, repo, session, tail_prompts):
    """The session's transcript the way Claude Code writes it: the prompt, then the stream's assistant and user
    (tool result) records; prompts the session got after its first are added as user lines with no reply."""
    when = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    rec = lambda kind, content: json.dumps({"type": kind, "message": {"role": kind, "content": content},  # noqa: E731
                                           "cwd": repo, "gitBranch": "main", "sessionId": session,
                                           "timestamp": when}, ensure_ascii=False)
    lines = [rec("user", prompt)]
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") in ("assistant", "user") and isinstance(ev.get("message"), dict):
            lines.append(rec(ev["type"], ev["message"].get("content")))
    for t in tail_prompts:
        lines.append(rec("user", t))
    common.write_text(path, "\n".join(lines) + "\n")


def diff_of(repo):
    common.git(["add", "-A", "--intent-to-add"], repo)
    p = subprocess.run(["git", "diff"], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.stdout.decode("utf-8", "replace")


def cmd_coding(args, P, ledger, root):
    path = os.path.join(args.hs, "evals", "coding_agents", "test_coding_agents.py")
    scenarios = [s for s in read_list(path, "SCENARIOS") if s]
    jhome = os.path.join(root, "judge")
    rows = []
    for rep in range(args.repeat):
        for s in scenarios:
            if ledger.exhausted():
                rows.append({"id": s["id"], "rep": rep, "error": "budget"})
                continue
            base = os.path.join(root, "%s-%d" % (s["id"], rep))
            home, identity = new_home(P, base, "orderbook", "the orderbook service: quotes, reservations, pricing")
            row = {"id": s["id"], "category": s["category"], "rep": rep, "session_usd": 0.0, "recall_calls": 0}
            before, t0 = [], common.cost_log_total(home)
            for n, prompts in enumerate(s["sessions"]):  # machine A
                repo = os.path.join(base, "a%d" % n)
                fixture(args, repo)
                session = "s-%s-a%d" % (s["id"], n)
                P.basic.touch_session(session, identity=P.claudentity.identities()[identity])
                ctx = P.basic.start_context(session, "startup")
                out = run_claude(P, home, repo, prompts[0], ctx, args.model)
                trace = outcome.parse_stream(out)
                res = trace["result"] or {}
                row["session_usd"] += float(res.get("total_cost_usd") or 0)
                row["recall_calls"] += len([c for c in trace["commands"] if re.search(r"\brecall\b", c)])
                reply = str(res.get("result") or "")
                before.append((prompts[0], reply))
                before += [(t, "") for t in prompts[1:]]
                tpath = os.path.join(base, "a%d.jsonl" % n)
                stream_transcript(tpath, prompts[0], out, repo.replace("\\", "/"), session, prompts[1:])
                try:
                    learn_from(P, identity, tpath, session, repo.replace("\\", "/"))
                except RuntimeError as e:
                    row["error"] = "extract: %s" % str(e)[:200]
            ledger.settle(home)
            row["extract_usd"] = round(common.cost_log_total(home) - t0, 4)
            row["held"] = len(stored(P, identity))
            repo = os.path.join(base, "b")  # machine B: a fresh clone, the same claudentity home
            fixture(args, repo)
            session = "s-%s-b" % s["id"]
            P.basic.touch_session(session, identity=P.claudentity.identities()[identity])
            ctx = P.basic.start_context(session, "startup") or ""
            first = first_lines(P, session, s["request"])
            row["first_chars"] = len(first)
            if first:
                ctx += "\n\n" + first
            out = run_claude(P, home, repo, s["request"], ctx, args.model)
            trace = outcome.parse_stream(out)
            res = trace["result"] or {}
            row["session_usd"] = round(row["session_usd"] + float(res.get("total_cost_usd") or 0), 4)
            row["recall_calls_b"] = len([c for c in trace["commands"] if re.search(r"\brecall\b", c)])
            row["turns_b"] = res.get("num_turns")
            ledger.spent += row["session_usd"]
            response = "Reply:\n%s\n\nDiff of the repository:\n%s" % (str(res.get("result") or ""), diff_of(repo) or "(no changes)")
            context = "Earlier sessions with the coding agent, on another machine:\n" + "\n".join(
                "user: %s\nagent: %s" % (p, r) for p, r in before) + \
                "\n\nThen, on a new machine with a fresh clone of the repository, the user asked: %s" % s["request"]
            j0 = common.cost_log_total(jhome)
            trap, why_t = judge(P, jhome, response, s["trap"], context, confirm_met=True)
            ok, why_c = (False, "trap met") if trap else judge(P, jhome, response, s["criteria"], context)
            ledger.settle(jhome)
            row.update({"judge_usd": round(common.cost_log_total(jhome) - j0, 4), "trap": trap, "criteria": ok,
                        "passed": (not trap) and ok, "why": (why_t if trap else why_c)[:300]})
            rows.append(row)
            print("%-32s rep %d  held %d  first %d chars  recall A/B %d/%d  %s  ($%.3f)" % (
                s["id"], rep, row["held"], row["first_chars"], row["recall_calls"], row["recall_calls_b"],
                "PASS" if row["passed"] else ("TRAP" if trap else "FAIL"), row["session_usd"]))
    return rows


def first_lines(P, session, prompt):
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        P.basic.first_prompt_context(session, prompt)
    out = buf.getvalue().strip()
    return json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["retain", "consolidate", "coding"])
    ap.add_argument("--hs", required=True, help="a local clone's hindsight-system-evals folder")
    ap.add_argument("--budget-usd", type=float, default=2.0)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--model", default="sonnet", help="coding: the sessions' model")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    P = common.Product()
    ledger = common.Ledger(args.budget_usd)
    root = common.temp_root("claudentity-hs-%s-" % args.what)
    rows = {"retain": cmd_retain, "consolidate": cmd_consolidate, "coding": cmd_coding}[args.what](args, P, ledger, root)
    done = [r for r in rows if "passed" in r]
    data = {"what": "ext-hindsight-" + args.what, "source": "vectorize-io/hindsight hindsight-system-evals (MIT)",
            "extract_model": EXTRACT_MODEL, "judge_model": JUDGE_MODEL, "spent_usd": round(ledger.spent, 4),
            "passed": sum(1 for r in done if r["passed"]), "graded": len(done), "rows": rows}
    out = args.out or os.path.join(common.RESULTS, "20261214-ext-hindsight-%s.json" % args.what)
    common.write_json(out, data)
    print("passed %d of %d graded, spent $%.2f -> %s" % (data["passed"], data["graded"], ledger.spent, out))


if __name__ == "__main__":
    main(sys.argv[1:])
