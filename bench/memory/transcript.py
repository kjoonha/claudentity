# -*- coding: utf-8 -*-
"""Compact turns -> Claude Code transcript JSONL (the shape transcripts.condense reads; see test_learn.line())."""
import json
import random

TIME = "2026-12-04T09:00:00.000Z"


def _record(kind, content, cwd, branch, session):
    return json.dumps({"type": kind, "message": {"role": kind, "content": content}, "cwd": cwd, "gitBranch": branch,
                       "sessionId": session, "timestamp": TIME}, ensure_ascii=False)


def _sub(value, repo):
    if isinstance(value, str):
        return value.replace("{repo}", repo)
    if isinstance(value, dict):
        return dict((k, _sub(v, repo)) for k, v in value.items())
    if isinstance(value, list):
        return [_sub(v, repo) for v in value]
    return value


def noise_turns(seed, count):
    """`count` filler turns (status chatter, reads, greps) for a long transcript; deterministic."""
    rng = random.Random(seed)
    names = ["cart", "orders", "catalog", "billing", "shipping", "inventory", "reviews", "coupons"]
    turns = []
    for i in range(count):
        n = rng.choice(names)
        kind = rng.randint(0, 3)
        if kind == 0:
            turns.append(["assistant", "Looking at src/shop/%s.py around line %d to see how %s is wired; nothing to change yet, "
                                       "the helper there only forwards its arguments." % (n, rng.randint(10, 400), n)])
        elif kind == 1:
            turns.append(["tool", "Read", {"file_path": "{repo}/src/shop/%s.py" % n}])
        elif kind == 2:
            turns.append(["tool", "Grep", {"pattern": "def %s_%d" % (n, rng.randint(1, 9))}])
        else:
            turns.append(["user", "ok, continue with the %s part and tell me what you find" % n])
    return turns


def build(turns, repo, branch="main", session="s-eval"):
    """The JSONL lines (strings) of `turns`. A turn is ["user"|"assistant", text] or
    ["tool", name, input, result] where result is {"error": "..."} (a failed call) or omitted/{"output": ...}.
    `{repo}` in any text or input is the temp repo's path."""
    lines, n = [], 0
    for turn in _sub(turns, repo):
        kind = turn[0]
        if kind in ("user", "assistant"):
            lines.append(_record(kind, turn[1], repo, branch, session))
            continue
        n += 1
        tid = "toolu_%04d" % n
        lines.append(_record("assistant", [{"type": "tool_use", "id": tid, "name": turn[1], "input": turn[2] if len(turn) > 2 else {}}],
                             repo, branch, session))
        result = turn[3] if len(turn) > 3 and isinstance(turn[3], dict) else {}
        block = {"type": "tool_result", "tool_use_id": tid, "content": result.get("error") or result.get("output") or "ok"}
        if result.get("error"):
            block["is_error"] = True
        lines.append(_record("user", [block], repo, branch, session))
    return lines
