# -*- coding: utf-8 -*-
"""The analysis of the two-session benchmark (twosession.py), written before the scored runs.

Main measure: session 2 passes the whole grade. A comparison of two arms is the mean over the tasks of the difference of
their pass rates, so each task is compared with itself. Its 95 % interval combines the Wilson intervals of the
rates of each task and arm (Newcombe's method, stratified by task): it holds for these five tasks and says how much the
repeats leave open; unlike a normal interval it does not shrink to nothing at 0/9 and 9/9. The second interval (t over the
tasks' differences, 4 degrees of freedom) treats the tasks as a sample of such tasks: it is the one to read for "a task like
these", and is wide with five. Python 3.8+, no dependency."""
import math

ARMS = ("none", "builtin", "builtin-asked", "claudentity", "claudentity-asked")
COMPARISONS = (("claudentity", "builtin"), ("claudentity-asked", "builtin-asked"), ("claudentity", "none"))
Z = 1.959964
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447}


def wilson(k, n):
    if not n:
        return 0.0, 1.0
    p, z2 = k / float(n), Z * Z
    mid, half = p + z2 / (2 * n), Z * math.sqrt(p * (1 - p) / n + z2 / (4.0 * n * n))
    return max(0.0, (mid - half) / (1 + z2 / n)), min(1.0, (mid + half) / (1 + z2 / n))


def task_ids(rows):
    out = []
    for r in rows:
        if r["task"] not in out:
            out.append(r["task"])
    return sorted(out)


def count(rows, task, arm, what=lambda r: r["passed"]):
    mine = [r for r in rows if r["arm"] == arm and (task is None or r["task"] == task)]
    return sum(1 for r in mine if what(r)), len(mine)


def compare(rows, a, b):
    """{difference, low, high, tasks: {id: difference}, t_low, t_high} of arm `a` minus arm `b`."""
    ids = [t for t in task_ids(rows) if count(rows, t, a)[1] and count(rows, t, b)[1]]
    if not ids:
        return None
    diffs, down, up = {}, 0.0, 0.0
    for t in ids:
        (ka, na), (kb, nb) = count(rows, t, a), count(rows, t, b)
        pa, pb = ka / float(na), kb / float(nb)
        (la, ua), (lb, ub) = wilson(ka, na), wilson(kb, nb)
        diffs[t] = pa - pb
        down += (pa - la) ** 2 + (ub - pb) ** 2
        up += (ua - pa) ** 2 + (pb - lb) ** 2
    m = len(ids)
    mean = sum(diffs.values()) / m
    out = {"a": a, "b": b, "difference": round(mean, 4), "tasks": diffs,
           "low": max(-1.0, mean - math.sqrt(down) / m), "high": min(1.0, mean + math.sqrt(up) / m)}
    if m > 1:
        sd = math.sqrt(sum((d - mean) ** 2 for d in diffs.values()) / (m - 1))
        half = T975.get(m - 1, 2.0) * sd / math.sqrt(m)
        out.update(t_low=max(-1.0, mean - half), t_high=min(1.0, mean + half))
    return out


def lost(row):
    """Where a failed run of a memory arm lost the thing; None for a pass. `other`: the thing was followed, or the memory
    was right and shown and something else failed."""
    if row["passed"]:
        return None
    if row["parts"].get("learned"):
        return "other"
    return "not learned" if not row["learned"] else "not shown" if not row["shown"] else "not followed"


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def num(x, form="%.1f"):
    return "-" if x is None else form % x


def cost_of(session):
    return None if not session else session["cost_usd"] + (session.get("learner_usd") or 0)


def table(head, body):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] +
                     ["| " + " | ".join(str(c) for c in line) + " |" for line in body])


def report(rows, ledger):
    arms = [a for a in ARMS if any(r["arm"] == a for r in rows)]
    ids = task_ids(rows)
    out = ["### Session 2 passes the whole grade", ""]
    out.append(table(["task"] + list(arms), [[t] + ["%d/%d" % count(rows, t, a) for a in arms] for t in ids] +
                     [["**all**"] + ["**%d/%d**" % count(rows, None, a) for a in arms]]))
    for part in ("suite", "behaviour", "learned"):
        out += ["", "%s part only:" % part, "", table(["task"] + list(arms), [
            [t] + ["%d/%d" % count(rows, t, a, lambda r: r["parts"].get(part)) for a in arms] for t in ids])]
    out += ["", "### Comparisons (points of pass rate)", "", table(
        ["comparison", "difference", "95 % interval (these tasks)", "95 % interval (tasks like these)", "by task"],
        [["%s - %s" % (a, b), "%+.0f" % (100 * c["difference"]), "%+.0f to %+.0f" % (100 * c["low"], 100 * c["high"]),
          "%+.0f to %+.0f" % (100 * c["t_low"], 100 * c["t_high"]) if "t_low" in c else "-",
          ", ".join("%s %+.0f" % (t, 100 * v) for t, v in sorted(c["tasks"].items()))]
         for a, b, c in ((a, b, compare(rows, a, b)) for a, b in COMPARISONS) if c])]
    body = []
    for a in arms:
        mine = [r for r in rows if r["arm"] == a]
        first = [r["first"] for r in mine if r["first"]]
        second = [r["second"] for r in mine]
        body.append([a, num(mean([cost_of(s) for s in first]), "%.3f"), num(mean([s.get("learner_usd") for s in first]), "%.3f"),
                     num(mean([cost_of(s) for s in second]), "%.3f"),
                     num(mean([s["turns"] for s in first])), num(mean([s["turns"] for s in second])),
                     num(mean([s["wall_s"] for s in first])), num(mean([s["wall_s"] for s in second]))])
    out += ["", "### Cost, turns, time (means per run; the learner's cost is in the session's)", "", table(
        ["arm", "session 1 $", "of it learner $", "session 2 $", "session 1 turns", "session 2 turns", "session 1 s",
         "session 2 s"], body)]
    kinds = ("not learned", "not shown", "not followed", "other")
    memory = [a for a in arms if a != "none"]
    out += ["", "### Where the memory was lost (failed runs)", "", table(["arm", "failed"] + list(kinds), [
        [a, sum(1 for r in rows if r["arm"] == a and not r["passed"])] +
        [sum(1 for r in rows if r["arm"] == a and lost(r) == k) for k in kinds] for a in memory])]
    out += ["", "### What the memory held after session 1 (all runs)", "", table(
        ["task"] + list(memory), [[t] + ["held %d, shown %d of %d" % (
            count(rows, t, a, lambda r: r["learned"])[0], count(rows, t, a, lambda r: r["shown"])[0], count(rows, t, a)[1])
            for a in memory] for t in ids])]
    body = []
    for a in memory:
        mine = [r for r in rows if r["arm"] == a]
        noted = [r for r in mine if r["first"]["repo_notes"]]
        body.append([a, "%d of %d" % (len(noted), len(mine)), sum(1 for r in noted if any(r["first"]["repo_notes"].values())),
                     sum(1 for r in mine if not r["memory"])])
    out += ["", "### Notes session 1 wrote inside the repository (they do not carry over)", "", table(
        ["arm", "wrote or changed a .md or .claude file", "of them holding the thing", "memory empty after session 1"], body)]
    void = [l for l in ledger if l.get("void")]
    out += ["", "Spent $%.2f in %d sessions, %d of them no result." % (sum(l["cost_usd"] for l in ledger), len(ledger), len(void))]
    return "\n".join(out)
