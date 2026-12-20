"""Team identities from the command line: `claudentity team sync`."""
import json
import os

import core


def cmd_sync(args):
    """Sync the identity, or every identity with a team; print {identity: team.sync's counts and error} as one line."""
    ids = core.identities()
    if args.identity and args.identity not in ids:
        return core.fail("no identity %s" % args.identity)
    names = [n for n in ([args.identity] if args.identity else sorted(ids)) if core.team_link(n)]
    if not names:
        return core.fail("identity %s is not linked to a team" % args.identity if args.identity
                         else "no identity is linked to a team")
    import team  # only for a linked identity
    out = dict((n, team.sync(n, args.cwd or os.getcwd())) for n in names)
    print(json.dumps(out, ensure_ascii=False))
    return 1 if any(got["error"] for got in out.values()) else 0


def add_parser(sub):
    team = sub.add_parser("team", help="identities shared with a team through its git repository")
    ts = team.add_subparsers(dest="action")
    ts.required = True
    sy = ts.add_parser("sync", help="bring what the team learned here, and what was learned here to the team")
    sy.add_argument("identity", nargs="?", help="default: every identity linked to a team")
    sy.add_argument("--cwd", help="the folder the user works in (default: the current one)")
    sy.set_defaults(func=lambda args: cmd_sync(args))
