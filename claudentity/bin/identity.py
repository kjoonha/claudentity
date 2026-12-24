"""The identities and their wikis by hand: `claudentity identity add|soul|list|rename|remove|export|import` and
`claudentity wiki read|write|patch|memory|status|prune|archive|pin`."""
import io
import json
import os
import sys
import time

import core
import prov
import wiki

FOLDER_FREE_WAIT = 30  # seconds: Windows lets go of a folder a process just closed some seconds later


def rename_when_free(src, dst):
    """os.rename `src` to `dst`, tried again while Windows says a process holds it. Never a copy and delete: one
    that fails halfway leaves it twice."""
    end = time.time() + FOLDER_FREE_WAIT
    while True:
        try:
            return os.rename(src, dst)
        except PermissionError:
            if time.time() >= end:
                raise
            time.sleep(0.5)


def has_learned(name):
    """Has identity `name` learned anything: a line in its memory or a page in its wiki (its soul line is no
    knowledge)?"""
    return any(wiki._rows(wiki._lines(path, "memory")) or wiki.pages(path) for path in core.identity_folders(name))


def list_identities():
    """`identity list`: every identity, with what it knows, as JSON."""
    ids = core.identities(strict=True)
    try:
        import learnlog  # only some commands need it: not loaded at the top
        learned = learnlog.newest_learned(3)
    except Exception as e:  # noqa: BLE001 - the list shows without it
        core.log_crash("identity list's learned lines", e)
        learned = {}
    out = []
    for name in sorted(ids):
        out.append({"name": name, "about": wiki.soul_about(core.identity_wiki_path(name)),
                    "wiki": core.identity_wiki_path(name).replace("\\", "/"),
                    "memory_lines": len(wiki.memory_entries(core.identity_wiki_path(name), "memory")),
                    # false: the identity learned nothing yet
                    "knows": has_learned(name),
                    "learned": learned.get(ids[name], [])})
        team = core.team_wiki(name)
        if team:  # `wiki` and `memory_lines` are then the user's own notes
            out[-1]["team"] = {"wiki": team.replace("\\", "/"), "memory_lines": len(wiki.memory_entries(team, "memory"))}
    print(json.dumps(out, ensure_ascii=False))
    return 0


def add_identity(args):
    """`identity add`, under the records lock."""
    problem = core.identity_name_problem(args.name)
    if problem:
        return core.fail(problem)
    if os.path.exists(core.identity_wiki_path(args.name)):
        return core.fail("identity %s exists already" % args.name)
    problem = core.about_problem(args.about)
    if problem:
        return core.fail(problem)
    try:
        wiki.scan(args.about)  # before the folder is made: a refused soul leaves none
        core.new_identity(args.name)
        about = wiki.write_soul(core.identity_wiki_path(args.name), args.name, args.about)
    except wiki.WikiError as e:
        return core.fail(str(e))
    out = {"name": args.name, "about": about, "wiki": core.identity_wiki_path(args.name).replace("\\", "/")}
    print(json.dumps(out, ensure_ascii=False))
    return 0


def set_soul(args, folder):
    """`identity soul` of an identity of the user's own (its wiki `folder`), under the records lock."""
    problem = core.about_problem(args.about)
    if problem:
        return core.fail(problem)
    try:
        about = wiki.write_soul(folder, args.name, args.about)
    except wiki.WikiError as e:
        return core.fail(str(e))
    wiki.log(folder, "user", "soul.md: " + about)
    # a running session keeps the one it started with
    print(json.dumps({"name": args.name, "about": about}, ensure_ascii=False))
    return 0


def rename_identity(args, ids, old):
    """`identity rename` of the one with wiki folder `old`, under the records lock."""
    problem = core.identity_name_problem(args.new)
    if problem:
        return core.fail(problem)
    new = core.identity_wiki_path(args.new)
    if os.path.exists(new):
        return core.fail("identity %s exists already" % args.new if args.new in ids
                         else "%s exists already" % new.replace("\\", "/"))
    # the folder is the name: one move, done or not. Everything else names the identity's id, kept in it
    try:
        rename_when_free(old, new)
    except OSError as e:
        return core.fail("identity %s was not renamed, nothing changed: %s. Close what holds its wiki folder "
                         "and run this again" % (args.name, e))
    out = {"name": args.new, "wiki": new.replace("\\", "/")}
    try:
        wiki.rename_soul(new, args.new)  # its heading names the identity, for people: nothing reads it
    except (IOError, OSError) as e:
        out["soul_not_renamed"] = "soul.md still names %s in its heading: %s" % (args.name, e)
    print(json.dumps(out, ensure_ascii=False))
    return 0


def remove_identity(args, old):
    """`identity remove`, under the records lock: the wiki folder `old` goes aside with its id: a new identity of this name
    gets a new id and shares nothing with it, and moving the folder back puts this one back whole."""
    gone = stamp = old + ".removed-" + time.strftime("%Y%m%d-%H%M%S")
    n = 1
    while os.path.exists(gone):  # one of this name was removed this second already
        n += 1
        gone = "%s-%d" % (stamp, n)
    try:
        rename_when_free(old, gone)
    except OSError as e:
        return core.fail("identity %s was not removed, nothing changed: %s. Close what holds its wiki folder and "
                         "run this again" % (args.name, e))
    print(json.dumps({"removed": args.name, "wiki_kept_at": gone.replace("\\", "/")}, ensure_ascii=False))
    return 0


def cmd_identity(args):
    if args.action == "list":
        return list_identities()
    if args.action in ("export", "import"):
        import bundles  # only some commands need it: not loaded at the top
        return (bundles.cmd_export if args.action == "export" else bundles.cmd_import)(args)
    if args.action == "soul" and core.team_link(args.name):  # the team's: it changes through a pull request
        import teamcmd
        return teamcmd.cmd_team_soul(args)
    with core.locked():
        ids = core.identities(strict=True)
        if args.action == "add":
            return add_identity(args)
        if args.name not in ids:
            return core.fail("no identity %s" % args.name)
        folder = core.identity_wiki_path(args.name)
        if args.action == "soul":
            return set_soul(args, folder)
        if args.action == "rename":
            return rename_identity(args, ids, folder)
        return remove_identity(args, folder)


def cmd_wiki(args):
    if args.action == "read":
        return wiki_locked(args)
    with core.locked():  # .meta.json is read-modify-write
        return wiki_locked(args)


def wiki_locked(args):
    name = args.wiki
    shared = name == "shared"
    if not shared and name not in core.identities():
        return core.fail("no identity %s (a wiki is `shared` or an identity's name)" % name)
    where = core.shared_wiki() if shared else core.identity_wiki_path(name)
    label = "claudentity"
    try:
        if args.action == "read":
            out = wiki.read(where, args.page)
            team = None if shared or args.page in wiki.TOP else core.team_wiki(name)
            theirs = dict(wiki.read(team, args.page), team=True) if team else {}
            found = [out]
            if theirs.get("text") is not None:  # a page both have: the own one first, each saying whose it is
                found = [theirs] if out["text"] is None else [dict(out, team=False), theirs]
            for out in found:
                text = out.pop("text")
                print(json.dumps(out))
                if text:
                    sys.stdout.write(text if text.endswith("\n") else text + "\n")
            return 0
        if args.action == "write":
            with io.open(args.source, encoding="utf-8-sig") as f:
                text = f.read()
            print(json.dumps(wiki.write(where, args.page, text, args.base, label, args.note, args.dup_ok,
                                        merging=args.merging or ())))
            return 0
        if args.action == "patch":
            print(json.dumps(wiki.patch(where, args.page, args.old, args.new, label, args.note, args.dup_ok)))
            return 0
        if args.action == "memory":
            if args.op == "add":
                if args.text is None:
                    return core.fail("memory add needs --text")
                out = wiki.memory_add(where, args.target, args.text, label, args.dup_ok)
            elif args.op == "patch":
                if args.old is None or args.text is None:
                    return core.fail("memory patch needs --old (a piece of the entry) and --text (the new entry)")
                out = wiki.memory_patch(where, args.target, args.old, args.text, label, args.dup_ok)
            else:
                if args.old is None:
                    return core.fail("memory remove needs --old (a piece of the entry)")
                out = wiki.memory_remove(where, args.target, args.old, label)
            if args.op in ("add", "patch") and not out.get("duplicate"):
                import learnlog
                learnlog.unforget([prov.fact_tag(args.target + ".md", args.text)])  # taught again: no longer forgotten
            print(json.dumps(out, ensure_ascii=False))
            return 0
        if args.action == "status":
            print(json.dumps(wiki.status(where), ensure_ascii=False, indent=1))
            return 0
        if args.action == "prune":
            print(json.dumps({"archived" if args.apply else "due": wiki.prune(where, args.apply)}))
            return 0
        if args.action == "archive":
            wiki.archive(where, args.page, args.reason, label)
            return 0
        wiki.pin(where, args.page, True)  # the action left
        return 0
    except (wiki.WikiError, IOError, OSError) as e:
        return core.fail(str(e))


def add_parser(sub):
    wk = sub.add_parser("wiki", help="read and write a wiki (shared, or an identity's) by hand: memory entries, "
                        "pages with a `when:` line, caps, read before write, a log line per change")
    wk_sub = wk.add_subparsers(dest="action")
    wk_sub.required = True
    for name in ("read", "write", "patch", "memory", "status", "prune", "archive", "pin"):
        p = wk_sub.add_parser(name)
        if name == "memory":
            p.add_argument("op", choices=["add", "patch", "remove"])
        elif name in ("read", "write", "patch", "archive", "pin"):
            p.add_argument("page", help="a page name such as build.md (read: also memory.md, user.md, soul.md, "
                                        "index.md, log.md)")
        p.add_argument("--wiki", required=True, help="`shared`, or an identity's name")
        if name == "memory":
            p.add_argument("--target", required=True, choices=["memory", "rules", "user"],
                           help="memory.md, rules.md, or user.md (only in the shared wiki)")
            p.add_argument("--text", help="add: the entry; patch: the new entry")
            p.add_argument("--old", help="patch, remove: a piece of text only that entry holds")
        if name == "write":
            p.add_argument("--from", dest="source", required=True, help="a file holding the whole new page")
            p.add_argument("--base", required=True, help="the base `claudentity wiki read` printed (new for a new page)")
            p.add_argument("--note", required=True, help="what changed, for log.md")
            p.add_argument("--merging", action="append", help="a page merged into this one (archived next)")
        if name == "patch":
            p.add_argument("--old", required=True, help="text that stands once in the page")
            p.add_argument("--new", required=True, help="what replaces it")
            p.add_argument("--note", help="what changed, for log.md")
        if name in ("write", "patch", "memory"):
            p.add_argument("--dup-ok", action="store_true", help="lines that only look like ones the wiki holds")
        if name == "prune":
            p.description = "the pages nobody wrote for %d days (pinned ones never) go to .archive/" % wiki.ARCHIVE_DAYS
            p.add_argument("--apply", action="store_true", help="move them; without it only list them")
        if name == "archive":
            p.add_argument("--reason", required=True)
    wk.set_defaults(func=cmd_wiki)

    ident = sub.add_parser("identity", help="the identities: each a name with its own soul and wiki")
    id_sub = ident.add_subparsers(dest="action")
    id_sub.required = True
    pa = id_sub.add_parser("add")
    pa.add_argument("name")
    pa.add_argument("--about", required=True,
                    help="what this identity is for, in the user's words (at most 200 characters): its soul.md")
    ps = id_sub.add_parser("soul", help="change an identity's soul.md (only when the user asks)")
    ps.add_argument("name")
    ps.add_argument("--about", required=True)
    id_sub.add_parser("list")
    p = id_sub.add_parser("rename")
    p.add_argument("name")
    p.add_argument("new")
    p = id_sub.add_parser("export", help="write an identity's soul, memory and pages as one JSON bundle")
    p.add_argument("name")
    p.add_argument("-o", "--output", metavar="FILE", help="write the bundle here, not to stdout")
    p.add_argument("--no-provenance", action="store_true", help="leave out where each line came from")
    p.add_argument("--agents-md", action="store_true",
                   help="write AGENTS.md-style markdown (for Codex, Cursor and other agents), not a bundle")
    p = id_sub.add_parser("import", help="make or extend an identity from a bundle, or seed one from notes with --from")
    p.add_argument("file", nargs="?", help="a bundle from `identity export` (- is stdin)")
    p.add_argument("--from", dest="from_path", metavar="PATH",
                   help="a CLAUDE.md, an AGENTS.md or a Claude Code memory folder: a model keeps the durable facts")
    p.add_argument("--from-git", dest="from_git", metavar="REPO",
                   help="a git repository: a model keeps the durable facts its commit messages state (no diffs)")
    p.add_argument("--since", help="with --from-git: commits since this (git's --since, default '180 days ago')")
    p.add_argument("--as", dest="as_name", metavar="NAME",
                   help="the identity to make or extend (default: the bundle's name, or the model's pick)")
    p.add_argument("--about", help="with --from: the soul of an identity made now (at most 200 characters)")
    p.add_argument("--dry-run", action="store_true", help="with --from: print what the model kept, write nothing")
    p.add_argument("--keep-rules", action="store_true",
                   help="with a bundle: its rules stay rules every session must follow (your own bundle); "
                        "without it they are kept as facts")
    p = id_sub.add_parser("remove")
    p.add_argument("name")
    ident.set_defaults(func=cmd_identity)
