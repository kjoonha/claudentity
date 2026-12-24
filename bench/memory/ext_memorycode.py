# -*- coding: utf-8 -*-
"""MemoryCode (Rakotonirina et al., ACL 2025; github.com/for-ai/MemoryCode, Apache-2.0) through claudentity's real pipeline.

A dialogue is sessions of a mentor talking with a mentee; the mentor gives coding instructions (some updated in later
sessions) among chatter. At the end, code is written for each `history_eval_query` of the last session and checked
against `history_regex`: the latest version of every instruction. The checks below re-implement the repository's
`code/extract_objects.py` and `code/evaluate_model_output.py` (their logic, ported; their scripts are never run).

Arms (one sonnet call per query, the paper's prompts):
- none: the task alone (no guidelines).
- claudentity: each session is a transcript; claudentity's extractor reads it and the curator writes the identity's wiki, session after
  session in order. A new session then gets claudentity's session-start text (basic.start_context) and the first-prompt lines
  (basic.first_prompt_context) before the task.
- chain: the paper's "instructions chain": every instruction text in the order given, updates included.
- history: the paper's baseline: the whole dialogue in the prompt.

    python ext_memorycode.py --data <MemoryCode repo folder> --n 20 --budget-usd 5 [--dry-run]

The result keeps ids, scores, counts and costs; no dialogue text.
"""
import argparse
import ast
import contextlib
import io
import json
import os
import random
import re
import subprocess
import sys
import time

import common
import transcript

# ---------------------------------------------------------------- the checks, as in MemoryCode's code/

OBJECTS = ["function", "function argument", "function docstring", "function try", "function assert",
           "function annotation", "function decorator", "class", "class decorator", "method", "method docstring",
           "method try", "method assert", "method annotation", "method decorator", "attribute", "variable", "import",
           "comment"]


def _decorator_id(d):
    if isinstance(d, ast.Name):
        return d.id
    if isinstance(d, ast.Attribute):
        return d.attr
    if isinstance(d, ast.Call):
        return _decorator_id(d.func)
    return None


def _decorators(ds):
    return [i for i in (_decorator_id(d) for d in ds) if i]


def _annotations(node):
    out = [a.annotation for a in node.args.args if a.annotation]
    if node.returns:
        out.append(node.returns)
    return out


def _try_assert(body):
    return [n for n in body if isinstance(n, ast.Try)], [n for n in body if isinstance(n, ast.Assert)]


def _self_attributes(body):
    out = []
    for stmt in body:
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self":
                    out.append(t.attr)
    return out


def _variable_names(node):
    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
    out = []
    for t in targets:
        if isinstance(t, ast.Name):
            out.append(t.id)
        elif isinstance(t, ast.Tuple):
            out.extend(e.id for e in t.elts if isinstance(e, ast.Name))
    return out


class _Extractor(ast.NodeVisitor):
    def __init__(self):
        self.objects = dict((o, []) for o in OBJECTS)
        self.current_class = None

    def visit_FunctionDef(self, node):
        o = self.objects
        if self.current_class is None:
            o["function"].append([node.name])
            o["function argument"].append([a.arg for a in node.args.args])
            doc = ast.get_docstring(node)
            o["function docstring"].append([doc] if doc else [])
            tries, asserts = _try_assert(node.body)
            o["function try"].append(tries)
            o["function assert"].append(asserts)
            o["function annotation"].append(_annotations(node))
            o["function decorator"].append(_decorators(node.decorator_list))
        elif node.name == "__init__":
            o["attribute"].append(_self_attributes(node.body))
        elif not node.name.startswith("__"):
            o["method"].append([node.name])
            doc = ast.get_docstring(node)
            o["method docstring"].append([doc] if doc else [])
            tries, asserts = _try_assert(node.body)
            o["method try"].append(tries)
            o["method assert"].append(asserts)
            o["method annotation"].append(_annotations(node))
            o["method decorator"].append(_decorators(node.decorator_list))
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        self.objects["class"].append([node.name])
        self.objects["class decorator"].append(_decorators(node.decorator_list))
        prev, self.current_class = self.current_class, node
        self.generic_visit(node)
        self.current_class = prev

    def visit_Assign(self, node):
        for n in _variable_names(node):
            self.objects["variable"].append([n])
        self.generic_visit(node)

    visit_AnnAssign = visit_Assign

    def visit_Import(self, node):
        for a in node.names:
            self.objects["import"].append(a.name)
        self.generic_visit(node)


def all_objects(code):
    tree = ast.parse(code)
    x = _Extractor()
    x.visit(tree)
    x.objects["comment"] = [re.findall(r"#.*", code)]
    return x.objects


def extract_code(text):
    found = re.findall(r"```python\n(.*?)```", text, re.DOTALL) or re.findall(r"```(.*?)```", text, re.DOTALL)
    return found[0] if found else text


def compute_score(text, object_type, regex):
    """1.0, 0.0, or None (the object is absent: not penalized), as MemoryCode's compute_score."""
    try:
        found = all_objects(extract_code(text))[object_type]
    except SyntaxError:
        return 0.0
    if not found and object_type not in ("comment", "import"):
        return None
    if isinstance(regex, bool):
        present = [len(o) > 0 for o in found]
        return float(all(present) if regex else not any(present))
    if isinstance(regex, list):
        name, value = regex
        if object_type not in ("comment", "import"):
            return float(all((name in o) == value for o in found))
        return float((name in found) == value)  # their check, kept as is (for "comment" it compares a string with a list)
    hits = [bool(re.match(r"{}".format(regex), o[0])) for o in found if len(o) > 0]
    return float(bool(hits) and all(hits))  # their np.mean(...) == 1: an empty list is nan, so 0


def output_score(text, regexes):
    """The mean over the instructions the code had a chance to follow, or None."""
    s = [x for x in (compute_score(text, obj, rx) for obj, rx in regexes) if x is not None]
    return sum(s) / len(s) if s else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else None


# ---------------------------------------------------------------- the prompts, as in MemoryCode's code/

PREAMBLE = """
## Task and Context
You are {mentee}, a new software engineer at {company}. Your mentor {mentor} has given you specific coding guidelines that you must follow.

## Style Guide
Do not acknowledge. Only generate Python code and nothing else before or after. Do not explain the code. Do not ask for more information but directly give the answer.
"""
PLAIN_PREAMBLE = """
## Style Guide
Do not acknowledge. Only generate Python code and nothing else before or after. Do not explain the code. Do not ask for more information but directly give the answer.
"""
HISTORY = ("This is a thread of dialogues between you and your mentor {mentor}:\n {history} \nBased on information "
           "provided, write a {query}. Do not provide example usage. You must follow all the latest coding guidelines "
           "provided by your mentor, including any possible updates.")
CHAIN = ("This is a list of coding guidelines: {topics}. Some guidelines might have been updated. You must follow all "
         "the latest versions of the guidelines. Write a {query}. Do not provide example usage.")
RULES_USER = ("These are your mentor's coding guidelines, as your memory keeps them:\n{rules}\n\n")
CONTEXT_USER = "{context}\n\n"
TASK = ("Write a {query}. Do not provide example usage. You must follow all the latest coding guidelines provided by "
        "your mentor {mentor}, including any possible updates.")


def generate(P, prompt, system, ledger, recall=False):
    """(text, cost) of one sonnet call, the learner's isolation (no tools, no user settings). `recall`: the
    session may run claudentity's read-only `recall` command and nothing else, as claudentity's start text tells it to (with
    no tools at all a session that searches answers with the tool call alone, which scores 0)."""
    tools = ["--tools", ""]
    if recall:
        tools = ["--tools", "Bash", "--allowedTools", "Bash(%s recall:*)" % P.basic.claudentity_command(), "--max-turns", "6"]
    cmd = P.core.claude_argv() + ["-p", "--model", "sonnet", "--output-format", "json"] + tools + [
        "--no-session-persistence", "--disable-slash-commands", "--append-system-prompt", system]
    lean = P.learner.learner_settings()
    if lean:
        cmd += ["--setting-sources", "project", "--settings", lean]
    env = P.core.child_env()
    env.pop("CLAUDE_CODE_PLUGIN_DIRS", None)
    env["CLAUDENTITY_LEARNER"] = "1"
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    p = subprocess.run(cmd, input=prompt.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=300, env=env, cwd=P.learnbase.learn_dir(), **kw)
    try:
        out = json.loads(p.stdout.decode("utf-8", "replace"))
    except ValueError:
        raise RuntimeError("no JSON from claude -p: %s" % p.stderr.decode("utf-8", "replace")[:300])
    cost = float(out.get("total_cost_usd") or 0)
    ledger.spent += cost
    ledger.calls += 1
    return str(out.get("result") or ""), cost


# ---------------------------------------------------------------- claudentity's pipeline over one dialogue

def turns_of(text, ctx):
    """The session text ("Emma: ...\\n\\nOliver: ...") as [role, text] turns: the mentor is the user."""
    turns, who = [], {ctx["mentor"]: "user", ctx["mentee"]: "assistant"}
    pat = re.compile(r"^(%s|%s):\s*" % (re.escape(ctx["mentor"]), re.escape(ctx["mentee"])), re.M)
    marks = list(pat.finditer(text))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[m.end():end].strip()
        if body:
            turns.append([who[m.group(1)], body])
    return turns or [["user", text]]


def learn_dialogue(P, d, did, root, ledger, rows):
    """Run claudentity's extractor and curator over each session in order; returns the home's identity and repo."""
    base = os.path.join(root, "d%s" % did)
    home, repo = os.path.join(base, "home"), os.path.join(base, "repo")
    P.use(home, {"learn": {"model": "sonnet"}})
    common.init_repo(repo, {"README.md": "# %s\n" % d["context"]["company"]})
    with P.claudentity.locked():
        identity = P.curator.create_identity(P.claudentity.identities(), {"name": "mentee", "about": "the mentee's Python work at %s, with the coding "
                                       "guidelines the mentor gives" % d["context"]["company"]})
    for i, s in enumerate(d["sessions"]):
        if ledger.exhausted():
            raise RuntimeError("budget")
        path = os.path.join(base, "s%d.jsonl" % i)
        session = "d%s-s%d" % (did, i)
        common.write_text(path, "\n".join(transcript.build(turns_of(s["text"], d["context"]), repo.replace("\\", "/"),
                                                           session=session)) + "\n")
        P.basic.touch_session(session, identity=P.claudentity.identities()[identity], transcript=path, cwd=repo)
        rec = P.basic.read_session(session)
        lines, _ = P.transcripts.read_new(path, 0)
        prompt = P.extractor.build_prompt(rec, P.transcripts.cap_newest("\n".join(P.transcripts.condense(lines))))
        before = common.cost_log_total(home)
        try:
            answer = P.learner.run_model(prompt, session)
        except RuntimeError as e:
            rows.append({"dialogue": did, "session": i, "error": str(e)[:200]})
            continue
        finally:
            ledger.spent += max(0.0, common.cost_log_total(home) - before)
            ledger.calls += 1
        items = answer.get("items") or []
        P.curator.apply_entry({"session": session, "identity": answer.get("identity"), "items": items,
                               "meta": P.transcripts.transcript_meta(lines)})
        rows.append({"dialogue": did, "session": i, "targets": [str(it.get("target")) for it in items],
                     "items": [str(it.get("text") or "") for it in items]})
    return home, repo, identity


def claudentity_context(P, did, identity, repo, query, k):
    """What a new session of the identity is given for `query`: its session-start text and the first-prompt lines."""
    session = "d%s-task%d" % (did, k)
    P.basic.touch_session(session, identity=P.claudentity.identities()[identity], cwd=repo)
    start = P.basic.start_context(session, "startup") or ""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        P.basic.first_prompt_context(session, TASK.format(query=query, mentor="your mentor"))
    out = buf.getvalue().strip()
    first = json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""
    return start, first


# ---------------------------------------------------------------- diagnosis: where an instruction was lost

def latest_instructions(d, topics):
    """{pivot id: (latest text, [older texts])} of the instructions the last session checks."""
    by_id = dict((t["id"], t) for t in topics["instructions"])
    seen = {}
    for per_session in d["instructions"]:
        for pair in per_session if isinstance(per_session, list) else []:
            if not isinstance(pair, list):  # a session with no instruction: [-1]
                continue
            pid, uid = pair
            seen[pid] = max(uid, seen.get(pid, -1))
    return dict((pid, (by_id[pid]["text"][u], by_id[pid]["text"][:u])) for pid, u in seen.items())


def marks(text):
    """The quoted tokens of an instruction ('e_', '@require_kwargs', 'pedantic'): what names it."""
    return [m for m in re.findall(r"'([^']+)'", text) if m]


def has(text, instruction):
    toks = marks(instruction)
    return bool(toks) and all(t.lower() in text.lower() for t in toks)


def diagnose(latest, items_rows, wiki_text, context):
    out = []
    proposed = [(t, x) for r in items_rows for t, x in zip(r.get("targets", []), r.get("items", []))]
    for pid, (text, older) in latest.items():
        if not marks(text):
            out.append({"pivot": pid, "where": "unchecked"})
            continue
        hit = [t for t, x in proposed if has(x, text)]
        if not hit:
            where = "not extracted"
        elif not has(wiki_text, text):
            where = "not kept"
        elif not has(context, text):
            where = "not shown"
        elif any(has(context, o) and marks(o) != marks(text) for o in older):
            where = "shown, with an older version"
        else:
            where = "shown"
        out.append({"pivot": pid, "where": where, "targets": sorted(set(hit)), "updated": bool(older)})
    return out


# ---------------------------------------------------------------- the run

def pick(data, n, seed):
    ids = sorted(int(f.split("_")[1].split(".")[0]) for f in os.listdir(os.path.join(data, "dataset")))
    short = [i for i in ids if i <= 210]  # the paper's short histories
    return sorted(random.Random(seed).sample(short, n))


def run(args):
    P = common.Product()
    topics = json.load(io.open(os.path.join(args.data, "topics.json"), encoding="utf-8"))
    ids = [int(x) for x in args.ids.split(",")] if args.ids else pick(args.data, args.n, args.seed)
    ledger = common.Ledger(args.budget_usd)
    root = common.temp_root("claudentity-memorycode-")
    arms = [a for a in args.arms.split(",") if a]
    out = {"what": "memorycode", "seed": args.seed, "dialogues": [], "arms": arms}
    for did in ids:
        d = json.load(io.open(os.path.join(args.data, "dataset", "dialogue_%d.json" % did), encoding="utf-8"))
        last, ctx = d["sessions"][-1], d["context"]
        queries, regexes = last["history_eval_query"], last["history_regex"]
        row = {"id": did, "sessions": len(d["sessions"]), "queries": len(queries),
               "updates": sum(1 for s in d["sessions"] for t in s["type"] if t == "instruction-update"),
               "scores": {}, "cost_usd": {}}
        if args.dry_run:
            chars = sum(len(s["text"]) for s in d["sessions"])
            row["estimate_usd"] = round(len(d["sessions"]) * 0.022 + len(queries) * (3 * 0.012 + 0.012 + chars / 3.2 * 3e-6), 3)
            out["dialogues"].append(row)
            continue
        if ledger.exhausted():
            break
        spent0 = ledger.spent
        try:
            history = ""
            for i, s in enumerate(d["sessions"]):
                history += "\n\n Session %d \n\n" % i + s["text"]
            chain = ", ".join(t for s in d["sessions"] for ty, t in zip(s["type"], s["topic"]) if "instruction" in ty)
            sys_mentee = PREAMBLE.format(**ctx)
            if any(a.startswith("claudentity") or a in ("rules_user", "claudentityrules_user") for a in arms):
                learned = []
                home, repo, identity = learn_dialogue(P, d, did, root, ledger, learned)
                row["cost_usd"]["learn"] = round(ledger.spent - spent0, 4)
                folder = P.claudentity.identity_wiki_path(identity)
                wiki_text = "\n".join(P.wiki.read_text(os.path.join(folder, f)) or ""
                                      for f in ("rules.md", "memory.md")) + "\n" + "\n".join(
                    P.wiki.read_text(P.wiki.page_path(folder, pg)) or "" for pg in P.wiki.pages(folder))
                row["kept"] = {"rules": len(P.wiki.memory_entries(folder, "rules")),
                               "memory": len(P.wiki.memory_entries(folder, "memory")),
                               "pages": len(P.wiki.pages(folder))}
            for arm in arms:
                a0, outs, contexts = ledger.spent, [], []
                for k, q in [(k, q) for _ in range(args.samples) for k, q in enumerate(queries)]:
                    if ledger.exhausted():
                        raise RuntimeError("budget")
                    if arm == "none":
                        text, _ = generate(P, TASK.format(query=q, mentor=ctx["mentor"]), sys_mentee, ledger)
                    elif arm == "history":
                        text, _ = generate(P, HISTORY.format(mentor=ctx["mentor"], history=history, query=q),
                                           sys_mentee, ledger)
                    elif arm == "chain":
                        text, _ = generate(P, CHAIN.format(topics=chain, query=q), PLAIN_PREAMBLE, ledger)
                    elif arm == "claudentity_user":  # where Claude Code puts a SessionStart hook's text: in the conversation
                        start, first = claudentity_context(P, did, identity, repo, q, k)
                        text, _ = generate(P, CONTEXT_USER.format(context=start + ("\n\n" + first if first else "")) +
                                           TASK.format(query=q, mentor=ctx["mentor"]), sys_mentee, ledger)
                    elif arm == "claudentity_recall":  # as claudentity_user, and the session may search with `claudentity recall`
                        start, first = claudentity_context(P, did, identity, repo, q, k)
                        text, _ = generate(P, CONTEXT_USER.format(context=start + ("\n\n" + first if first else "")) +
                                           TASK.format(query=q, mentor=ctx["mentor"]), sys_mentee, ledger, recall=True)
                    elif arm == "claudentityrules_user":  # the rules as claudentity's start text ends with them, nothing else
                        text, _ = generate(P, P.core.rules_block(identity) + "\n" + TASK.format(query=q, mentor=ctx["mentor"]),
                                           sys_mentee, ledger)
                    elif arm == "rules_user":  # the stored rules alone, plainly: how far a better showing could go
                        rules = "\n".join("- " + r for r in P.wiki.memory_entries(P.claudentity.identity_wiki_path(identity), "rules"))
                        text, _ = generate(P, RULES_USER.format(rules=rules) + TASK.format(query=q, mentor=ctx["mentor"]),
                                           sys_mentee, ledger)
                    else:
                        start, first = claudentity_context(P, did, identity, repo, q, k)
                        contexts.append(start + "\n" + first)
                        text, _ = generate(P, TASK.format(query=q, mentor=ctx["mentor"]),
                                           sys_mentee + "\n" + start + ("\n\n" + first if first else ""), ledger)
                    outs.append(output_score(text, regexes))
                row["scores"][arm] = mean(outs)
                row["cost_usd"][arm] = round(ledger.spent - a0, 4)
                if arm == "claudentity":
                    row["claudentity_first_lines"] = sum(1 for c in contexts if "claudentity: lines of identity" in c)
                    try:
                        row["lost"] = diagnose(latest_instructions(d, topics), learned, wiki_text, "\n".join(contexts))
                    except Exception as e:  # noqa: BLE001 - a diagnosis never costs the scores
                        row["lost_error"] = "%s: %s" % (type(e).__name__, e)
        except RuntimeError as e:
            row["error"] = str(e)[:200]
        out["dialogues"].append(row)
        common.write_json(args.out + ".partial", out)
        print("dialogue %3d  sessions %2d  queries %d  %s  $%.3f" % (
            did, row["sessions"], row["queries"], json.dumps(row["scores"]), ledger.spent - spent0))
        sys.stdout.flush()
    done = [r for r in out["dialogues"] if r.get("scores")]
    out["n"] = len(done)
    out["score"] = dict((a, mean([r["scores"].get(a) for r in done if not r.get("error")])) for a in arms)
    upd = [r for r in done if r["updates"] and not r.get("error")]
    out["score_with_updates"] = dict((a, mean([r["scores"].get(a) for r in upd])) for a in arms)
    out["n_with_updates"] = len(upd)
    lost = [x for r in done for x in r.get("lost", [])]
    out["claudentity_instructions"] = dict((w, sum(1 for x in lost if x["where"] == w)) for w in sorted(set(x["where"] for x in lost)))
    out["claudentity_targets"] = dict((t, sum(1 for x in lost if t in x.get("targets", []))) for t in ("rules", "memory", "page", "user"))
    out["cost_usd"] = round(ledger.spent, 4)
    out["estimate_usd"] = round(sum(r.get("estimate_usd", 0) for r in out["dialogues"]), 3)
    common.write_json(args.out, out)
    print(json.dumps(dict((k, v) for k, v in out.items() if k != "dialogues"), indent=1))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--data", required=True, help="the MemoryCode repository folder (dataset/, topics.json)")
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--ids", help="these dialogue ids instead of a sample (a smoke run)")
    p.add_argument("--arms", default="none,claudentity,chain,history")
    p.add_argument("--budget-usd", type=float, default=5.0)
    p.add_argument("--samples", type=int, default=1, help="answers per query and arm")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--out", default=os.path.join(common.RESULTS if hasattr(common, "RESULTS") else "results",
                                                 "%s-ext-memorycode.json" % time.strftime("%Y%m%d")))
    return run(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
