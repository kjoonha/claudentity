"""The commands of the learning: `claudentity learn pause|resume|exclude|status` and `claudentity rules`, and the arguments of
those its parts run: extractor.py, catchup.py, curator.py, learnlog.py, undolog.py, forget.py and lookup.py."""
import json
import os

import basic
import catchup
import core
import curator
import extractor
import files
import forget
import learnbase
import learnlog
import lookup
import prov
import undolog
from learnbase import SHARED


def cmd_rules(args):
    """`claudentity rules [add <text> | remove <piece>] [--identity <identity>]`: the rules every session of the identity is shown whole
    (`--identity shared`: the shared wiki's, for every identity). `--team`: teamcmd.cmd_team_rule."""
    if args.team:
        import teamcmd
        return teamcmd.cmd_team_rule(args)
    identity = learnbase.pick_identity(args.identity)
    if not identity:
        return 1
    folder = undolog.wiki_folder(identity, "rules")
    w = core.wiki
    if args.action in ("add", "remove"):
        text = " ".join(" ".join(args.text).split())
        if not text:
            return core.fail("say the rule: claudentity rules %s \"<text>\"" % args.action)
        try:
            with core.locked():
                if learnbase.record_id(identity) is None:
                    return core.fail("no identity %s" % identity)
                if args.action == "add":
                    done = curator.tracked(folder, {"source": "extract", "evidence": "user"},
                                           lambda: w.memory_add(folder, "rules", text, "user", dup_ok=True))
                else:
                    gone = w.entry_holding(folder, "rules", text)
                    done = curator.tracked(folder, None, lambda: w.memory_remove(folder, "rules", text, "user"))
                    # an earlier session that is read later must not bring it back; `rules add` takes it off the list
                    fact = {"text": gone, "tag": prov.fact_tag("rules.md", gone), "rel": "rules.md"}
                    learnlog.set_forgotten([(learnbase.record_id(identity), fact, True)])
        except w.WikiError as e:
            theirs = core.team_wiki(identity) if identity != SHARED else None
            if args.action == "remove" and e.kind == "no_match" and theirs and any(text in r for r in w.memory_entries(theirs, "rules")):
                return core.fail("that is a rule of the team: `claudentity rules remove \"<text>\" --team` proposes to take it "
                                 "out, and it holds until that is merged. Nothing changed")
            return core.fail(str(e))
        if args.action == "add" and done.get("duplicate"):
            print("that rule is there already")
    entries = w.memory_entries(folder, "rules")
    size = len(w.read_text(w.memory_path(folder, "rules")) or "")
    out = {"identity": identity, "rules": entries, "chars": size, "cap": w.RULES_CHARS}
    if identity != SHARED and core.team_wiki(identity):  # `rules` are then the user's own
        out["team_rules"] = w.memory_entries(core.team_wiki(identity), "rules")
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_learn_set(action, folder):
    """`claudentity learn pause|resume|exclude|status`: the `learn` keys of config.json, the user's other keys kept."""
    path = core.config_path()
    config, unread = core.read_config()
    if unread == core.BLANK:
        return core.fail("config.json %s: try again in a minute" % unread)
    mistake = unread or learnbase.value_problem(config)
    if unread or mistake and action != "status":  # written over it, the user's own text would be lost
        return core.fail("config.json %s: fix it by hand first" % mistake)
    learn = config.get("learn") if isinstance(config.get("learn"), dict) else {}
    tops = learnbase.exclude_list(learn.get("exclude"))  # a single path written by hand is kept
    if action != "status":
        if action == "resume" and learn.get("enabled") is False:
            catchup.mark_unlearned()
        if action == "pause":
            if learn.get("enabled") is not False:
                files.write_text_atomic(catchup.paused_path(), core.wiki.stamp())
            learn["enabled"] = False
        elif action == "resume":
            learn.pop("enabled", None)
        else:
            top = os.path.abspath(os.path.expanduser(core.native_path(folder))).replace("\\", "/")
            key = basic.folder_key(top)
            tops = [t for t in tops if not (isinstance(t, str) and basic.folder_key(t) == key)]
            if action == "exclude":
                tops.append(top)
            elif learnbase.excluded(top):
                catchup.mark_unlearned(top)
            learn["exclude"] = tops
            if not tops:
                learn.pop("exclude")
        config["learn"] = learn
        if not learn:
            config.pop("learn")
        core.write_json_atomic(path, config)
    cfg = learnbase.settings()
    out = {"enabled": cfg.get("enabled") is not False, "exclude": cfg.get("exclude") or [],
           "model": cfg.get("model"), "daily_usd": cfg.get("daily_usd"), "cost_today": learnbase.cost_today()}
    if mistake:  # nothing is learned while it is so
        out["config_error"] = "config.json %s" % mistake
    if learnbase.last_failure():  # the newest extraction failed: learning may be failing every time
        out["last_error"] = learnbase.last_failure()
    if catchup.catch_up_stopped():
        out["catch_up"] = catchup.catch_up_stopped()
    print(json.dumps(out, ensure_ascii=False))
    return 0


def add_parser(sub):
    un = sub.add_parser("undo", help="put back what the identity's newest extraction wrote")
    un.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    un.set_defaults(func=lambda args: undolog.cmd_undo(args))
    fg = sub.add_parser("forget", help="remove the one memory entry or page line holding this text")
    fg.add_argument("text", nargs="?")
    fg.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    fg.add_argument("--journal", nargs="+", metavar="REF", help="take out these journal lines (refs from forget's candidates)")
    fg.set_defaults(func=lambda args: forget.cmd_forget(args))
    wy = sub.add_parser("why", help="where a memory entry or page line came from and whether it still holds")
    wy.add_argument("text")
    wy.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    wy.add_argument("--json", action="store_true", help="print the record and its freshness as JSON")
    wy.set_defaults(func=lambda args: lookup.cmd_why(args))
    rc = sub.add_parser("recall", help="search the identities' memory, pages and journal for these words, read-only")
    rc.add_argument("query", nargs="*")
    rc.add_argument("--since", help="only what was learned or done since: 7d, 12h or a date (YYYY-MM-DD)")
    rc.add_argument("--until", help="only before: 7d, 12h or a date (that day included)")
    rc.add_argument("--identity", help="only this identity's (and the shared wiki's)")
    rc.add_argument("--no-journal", action="store_true", help="the wikis only, not the sessions' journal")
    rc.add_argument("--limit", type=int, help="at most N lines (default %d)" % lookup.RECALL_LIMIT)
    rc.add_argument("--json", action="store_true", help='print {"query", "hits": [{"where", "text", "score"}]}')
    rc.set_defaults(func=lambda args: lookup.cmd_recall(args))
    lr = sub.add_parser("learned", help="what sessions learned into the wikis, newest last")
    lr.add_argument("--identity", help="only this identity's")
    lr.add_argument("--session", type=basic.session_id, help="only the identity this session is bound to")
    lr.add_argument("--since", help="only from this UTC time on (ISO, like the log's)")
    lr.add_argument("--limit", type=int, help="only the newest N")
    lr.add_argument("--json", action="store_true", help='print {"identity", "today", "lines"}')
    lr.set_defaults(func=lambda args: learnlog.cmd_learned(args))
    learn = sub.add_parser("learn", help="what sessions learned into the wikis")
    ls = learn.add_subparsers(dest="action")
    ls.required = True
    ex = ls.add_parser("extract", help="ask a small model what a session learned, then apply it")
    ex.add_argument("--session", type=basic.session_id, required=True)
    ex.set_defaults(func=lambda args: extractor.cmd_extract(args))
    cu = ls.add_parser("catch-up", help="extract what earlier sessions left unread (a session start runs it)")
    cu.add_argument("--session", type=basic.session_id, required=True, help="the session that starts: its own hooks read it")
    cu.set_defaults(func=lambda args: catchup.cmd_catch_up(args))
    ap = ls.add_parser("apply", help="the curator: write the queued extractions into the wikis")
    ap.set_defaults(func=lambda args: extractor.cmd_apply())
    ls.add_parser("pause", help="learn nothing from any session until `claudentity learn resume`") \
        .set_defaults(func=lambda args: cmd_learn_set("pause", None))
    ls.add_parser("resume", help="learn again").set_defaults(func=lambda args: cmd_learn_set("resume", None))
    lx = ls.add_parser("exclude", help="never read sessions in this folder (and below); --remove takes it back")
    lx.add_argument("folder", nargs="?", default=".", help="default: the current folder")
    lx.add_argument("--remove", action="store_true")
    lx.set_defaults(func=lambda args: cmd_learn_set("include" if args.remove else "exclude", args.folder))
    ru = sub.add_parser("rules", help="the rules every session of an identity is shown whole: list, add, remove")
    ru.add_argument("action", nargs="?", choices=["list", "add", "remove"], default="list")
    ru.add_argument("text", nargs="*")
    ru.add_argument("--identity", help="the identity (`shared`: the rules for every identity); the only one when there is just one")
    ru.add_argument("--team", action="store_true", help="add, remove: propose it to the identity's team, as a pull request")
    ru.add_argument("--again", action="store_true", help="with --team: propose it anew, as its pull request was closed")
    ru.set_defaults(func=lambda args: cmd_rules(args))
    ls.add_parser("status", help="whether learning is on, the excluded folders and today's cost") \
        .set_defaults(func=lambda args: cmd_learn_set("status", None))
