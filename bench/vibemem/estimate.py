"""What a real run would cost, from the trial's rows: python estimate.py sizes.json files.json

Learning: one line per learner, usd = a + b * MB of the trajectory file, fitted on the trial's calls, summed over every target's own
earlier trajectories (files.json: [path, bytes] of the dataset). Targets of one repository can share a chain: learn once in
order and copy the memory at each target's cut, which `shared` counts. Solving: the trial's mean per session, too few
sessions to be sure of. Sizes 20 and 50: the mean and the 10 to 90 % range of 2,000 random draws (seeded), and the cheapest."""
import json
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_MB = 64  # the harness skips a larger trajectory
FLAT_MB = 1.6  # over it a file is mostly output the agent never saw: 90 sampled files, converted, stop growing here (about 0.6 MB)
LEARNERS = ("memorymd", "claudentity")


def fit(points):
    n = float(len(points))
    mx, my = sum(x for x, _ in points) / n, sum(y for _, y in points) / n
    b = sum((x - mx) * (y - my) for x, y in points) / sum((x - mx) ** 2 for x, _ in points)
    a = my - b * mx
    r2 = 1 - sum((y - a - b * x) ** 2 for x, y in points) / sum((y - my) ** 2 for _, y in points)
    return a, b, r2


def main(sizes, files):
    with open(os.path.join(HERE, "results", "rows.jsonl"), encoding="utf-8") as f:
        rows = [json.loads(l) for l in f]
    number = lambda i: int(i.rsplit("-", 1)[1])  # noqa: E731
    size = {}  # history id -> MB
    for path, n in json.load(open(files)):
        m = re.match(r"history/[^/]+/[^/]+/([^/]+)/", path)
        if m:
            size[m.group(1)] = n / 1e6
    lines = {}
    for arm in LEARNERS:
        for what in ("usd", "wall_s"):
            lines[arm, what] = fit([(min(size[r["history"]], FLAT_MB), r[what]) for r in rows if r["kind"] == "learn" and r["arm"] == arm and r["ended"] != "refusal"])
            print("%-11s %-6s = %.4f + %.4f * MB  (r2 %.2f)" % ((arm, what) + lines[arm, what]))
    solves = [r for r in rows if r["kind"] == "solve"]
    solve_usd = sum(r["usd"] for r in solves) / len(solves)
    solve_s = sum(r["wall_s"] + r["eval_s"] for r in solves) / len(solves)
    print("solve: mean $%.3f, %.0f s with its scoring, over %d sessions" % (solve_usd, solve_s, len(solves)))

    def cost(ids, what):
        return sum(lines[a, what][0] + lines[a, what][1] * min(size[h], FLAT_MB) for a in LEARNERS for h in ids if size[h] <= SKIP_MB)
    targets = []
    for t in json.load(open(sizes)):
        prefix = {h.rsplit("-", 1)[0] for h in size if h.lower() == t["id"].lower()}
        repo = prefix.pop() if prefix else t["id"].rsplit("-", 1)[0]
        earlier = [h for h in size if h.rsplit("-", 1)[0] == repo and number(h) < number(t["id"])]
        if len(earlier) != t["n_hist"]:
            print("history of %s: %d by name, %d in sizes.json" % (t["id"], len(earlier), t["n_hist"]))
        targets.append(dict(t, repo=repo, earlier=earlier, usd=cost(earlier, "usd"), s=cost(earlier, "wall_s")))

    def total(some, runs):
        longest = {}
        for t in some:
            if len(t["earlier"]) > len(longest.get(t["repo"], ())):
                longest[t["repo"]] = t["earlier"]
        k = 3 * runs * len(some)
        return (sum(t["usd"] for t in some) + k * solve_usd, sum(cost(e, "usd") for e in longest.values()) + k * solve_usd,
                (sum(cost(e, "wall_s") for e in longest.values()) + k * solve_s) / 2 / 3600)
    for arm in LEARNERS:
        a, b = lines[arm, "usd"][:2]
        print("learning alone, all 111, each on its own: %-11s $%.0f" % (arm, sum(a + b * min(size[h], FLAT_MB) for t in targets
                                                                                 for h in t["earlier"] if size[h] <= SKIP_MB)))
    rng = random.Random(20261224)
    print("\n%-22s %-24s %-24s %s" % ("three arms", "USD, each on its own", "USD, chains shared", "hours at 2 sessions (shared)"))
    for runs in (1, 4):
        for n in (20, 50):
            draws = [total(rng.sample(targets, n), runs) for _ in range(2000)]
            cells = []
            for i in range(3):
                v = sorted(d[i] for d in draws)
                cells.append("%.0f (%.0f to %.0f)" % (sum(v) / len(v), v[200], v[1800]) if i < 2 else "%.1f" % (sum(v) / len(v)))
            print("%-22s %-24s %-24s %s" % (("%d random, %d run%s" % (n, runs, "s" * (runs > 1)),) + tuple(cells)))
            print("%-22s %-24s %-24s %s" % (("%d shortest, %d run%s" % (n, runs, "s" * (runs > 1)),) + tuple(
                "%.0f" % x if i < 2 else "%.1f" % x for i, x in enumerate(total(sorted(targets, key=lambda t: t["usd"])[:n], runs)))))
        print("%-22s %-24s %-24s %s" % (("all 111, %d run%s" % (runs, "s" * (runs > 1)),) + tuple(
            "%.0f" % x if i < 2 else "%.1f" % x for i, x in enumerate(total(targets, runs)))))


if __name__ == "__main__":
    main(*sys.argv[1:3])
