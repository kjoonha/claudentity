"""eval.py gitseed: how much of what claudentity learned about a repository in real sessions an identity seeded from that
repository's commit messages (`claudentity identity import --from-git`) already holds.

The truth is an identity of the user's own claudentity home: the lines its sessions taught it (records with source "extract",
from that repository). The seed runs over a scratch CLAUDENTITY_HOME; a model call then judges, for each true line, whether
the seeded lines state it. The result file keeps counts only, never a line of either side: the truth is the user's.
"""

import json
import os

import common

JUDGE = """Below are FACTS a coding agent learned about a software project while working in it, and SEEDED lines
another system wrote about the same project from its git commit messages alone.

For each fact, say whether the seeded lines state it or something that would lead an agent to the same action (the
same command, the same file, the same rule). A seeded line about the same topic that does not give the fact does not
count.

Answer with JSON only: {"covered": [<the numbers of the facts the seeded lines give>]}

FACTS
%s

SEEDED
%s
"""


def truth(P, identity, repo_root):
    """The lines of the user's identity `identity` its sessions learned in the repository at `repo_root`."""
    folder = P.claudentity.identity_wiki_path(identity)
    recs = P.prov.lines(folder)
    want = os.path.normcase(os.path.abspath(repo_root))
    out = []
    for where, line in P.wiki.known_lines(folder, short=True):
        rec = recs.get(P.prov.key(where, line))
        if not isinstance(rec, dict) or rec.get("source") != "extract":
            continue
        repo = rec.get("repo") or {}
        root = repo.get("main_root") or repo.get("root") or ""
        if root and os.path.normcase(os.path.abspath(root)) == want:
            out.append(line)
    return out


def cmd_gitseed(args, save):
    P = common.Product()
    identity, repo = args.gitseed_identity, args.gitseed_repo
    if not identity or not repo:
        raise SystemExit("gitseed needs --gitseed-identity <an identity of your claudentity home> and --gitseed-repo <its repository>")
    real_home = os.environ.pop("CLAUDENTITY_HOME", None)
    facts = truth(P, identity, repo)
    if real_home is not None:
        os.environ["CLAUDENTITY_HOME"] = real_home
    if not facts:
        raise SystemExit("identity %s holds no line its sessions learned in %s" % (identity, repo))
    home = os.path.join(common.temp_root("claudentity-gitseed-"), "home")
    ledger = common.Ledger(args.budget_usd)
    P.use(home)
    code = P.claudentity.main(["identity", "import", "--from-git", repo, "--as", "seeded", "--about", "the project in " + repo])
    ledger.settle(home)
    if code:
        raise SystemExit("identity import --from-git failed")
    seeded = [l for _, l in P.wiki.known_lines(P.claudentity.identity_wiki_path("seeded"), short=True)]
    covered = []
    if seeded:
        prompt = JUDGE % ("\n".join("%d. %s" % (i + 1, f) for i, f in enumerate(facts)),
                          "\n".join("- " + s for s in seeded))
        answer = P.learner.run_model(prompt)
        ledger.settle(home)
        covered = sorted(set(int(n) for n in answer.get("covered") or [] if str(n).isdigit() and 0 < int(n) <= len(facts)))
    data = {"what": "gitseed", "facts": len(facts), "seeded_lines": len(seeded), "covered": len(covered),
            "coverage": round(len(covered) / float(len(facts)), 4), "cost_usd": round(ledger.spent, 4)}
    print(json.dumps(data))
    save(args, "gitseed", data)
    return 0
