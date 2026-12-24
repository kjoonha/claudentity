"""The commands about a team: `claudentity team create|join|decline|leave|sync|status|held`, `share`, `restore`, and
`rules add|remove --team` and `identity soul` of a linked identity, which propose a change of the team's rules and soul as a
pull request. Claude runs them for the user: each prints one JSON line that says all there is to tell, with "error" and exit
code 1 when it did not do what was asked. team.py is imported only by a command that needs it."""
import json
import os
import re
import shutil
import subprocess
import tempfile

import core
import files
import prov
import wiki


class Stop(Exception):
    """A command ends here: the text is its "error", `more` are further fields of its JSON."""

    def __init__(self, message, **more):
        Exception.__init__(self, message)
        self.more = more


def say(out, code=0):
    print(json.dumps(out, ensure_ascii=False))
    return code


def command(work):
    """The function of a command: `work(args)` returns its JSON, or raises."""
    def run(args):
        more = {}
        try:
            return say(work(args))
        except Stop as e:
            message, more = str(e), e.more
        except (core.StateError, wiki.WikiError) as e:
            message = str(e)
        except OSError as e:
            message = "cannot read or write a file: %s" % e
        except Exception as e:  # noqa: BLE001 - the text of an unknown one may hold a fact: only its kind is told
            import team
            import teamgit
            message = str(e) if isinstance(e, teamgit.TeamError) else "it failed: %s in %s" % (type(e).__name__, team.crash_site(e))
        core.fail(message)
        return say(dict({"error": message}, **more), 1)
    return run


def linked(name):
    """(the name, id and link of the linked identity `name`; with None: of the only one there is)."""
    ids = core.identities()
    if name and name not in ids:
        raise Stop("no identity %s" % name)
    names = [n for n in ([name] if name else sorted(ids)) if core.team_link(n)]
    if len(names) != 1:
        raise Stop("identity %s is not linked to a team" % name if name else "give --identity: the linked identities are %s"
                   % ", ".join(names) if names else "no identity is linked to a team")
    return names[0], ids[names[0]], core.team_link(names[0])


def still(name, ident, link):
    """Stop unless identity `name` is what it was before the records lock was taken (`link` None: without a team)."""
    now = core.team_link(name)
    if core.identities().get(name) != ident or (now and now["team"]) != (link and link["team"]):
        raise Stop("identity %s was renamed, removed or linked otherwise meanwhile" % name)


def the_copy(ident):
    """Stop unless the team's facts are here whole, so that they may be changed."""
    import teamstate
    if not teamstate.whole(ident):
        raise Stop("the team's facts are not on this machine yet: run `claudentity team sync` first. Nothing changed")


def where(args):
    return os.path.abspath(core.native_path(args.cwd or os.getcwd()))


# ---------------------------------------------------------------- gh, and the links a host prints

GH_LIMIT = 30  # seconds one gh may take
GH_REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z0-9.-]+(?:/[A-Za-z0-9_][A-Za-z0-9._-]*){2}")  # host/owner/repository


def gh(url, *args):
    """What `gh <args>` printed, REPO in them being the repository at `url`; None without gh, when it fails (no login, not its
    kind of host), or after GH_LIMIT. It never asks, and it runs in claudentity's own folder."""
    import teamgit
    repo, found = teamgit.slug(url), shutil.which("gh")
    if not GH_REPO.fullmatch(repo) or not found or not os.path.isabs(found):  # not absolute: one that lies in this folder
        return None
    env = dict(teamgit.git_env(), GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", NO_COLOR="1")
    env.pop("GH_REPO", None)
    try:
        p = core.run_timed([found] + [repo if a == "REPO" else a for a in args], GH_LIMIT, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=core.claudentity_home(), env=env)
    except OSError:
        return None
    return p.stdout.decode("utf-8", "replace") if p.returncode == 0 and not core.timed_out(p) else None


def visibility(url):
    """Whether everybody can read the repository at `url`; None when nobody here can tell."""
    try:
        got = json.loads(gh(url, "repo", "view", "REPO", "--json", "visibility") or "")["visibility"]
    except (ValueError, KeyError, TypeError):
        return None
    return {"PUBLIC": True, "PRIVATE": False, "INTERNAL": False}.get(str(got).upper())


def link_in(said, url):
    """The first line of `said`, the words of a remote or of gh, that is a https URL on the host of the repository at `url`,
    or None."""
    import teamgit
    host = teamgit.parse_url(url)[1]
    form = re.compile(r"https://%s(?::\d+)?/[!-~]{1,500}" % re.escape(host or "/"), re.I)
    return next((l.strip() for l in (said or "").splitlines() if form.fullmatch(l.strip()) and "@" not in l), None)


# ---------------------------------------------------------------- proposals: pull requests to the default branch

FOLDER = ".claudentity/"
RULES, SOUL = FOLDER + "rules.md", FOLDER + "soul.md"
PREFIX = "claudentity-rules/"
# fixed words: neither a branch, a commit message nor a pull request repeats what a rule says
TITLES = {"add": "claudentity: add a rule of the team", "remove": "claudentity: take out a rule of the team",
          "soul": "claudentity: change what the identity is for", "create": "claudentity: make a team of this repository"}
BODY = ("Proposed with claudentity. The files in .claudentity/ on the default branch bind the sessions of every teammate who "
        "joined: merge it if the team agrees.")


def checked(old, new, approved, env):
    """Stop when a line of the files `new` ({path: bytes}) that `old` has not may not be shared. `approved`: the tags
    (teamnotes.tag_of, of `rules.md` and `soul.md`) of what the user let pass. The pointer holds no words of the user's."""
    import share
    import teamnotes
    for path, data in new.items():
        rel, text = path[len(FOLDER):], data.decode("utf-8", "replace")
        have = set(l.strip() for l in (old.get(path) or b"").decode("utf-8", "replace").splitlines())
        added = [l for l in text.splitlines() if l.strip() and l.strip() not in have]
        for l in added + ["\n".join(added)]:
            found = share.check(l, env)
            if found and (found[0] == "secret" or "\n" not in l and rel != "team.json" and teamnotes.tag_of(rel, l) not in approved):
                raise Stop("%s of the proposal holds %s: nothing was proposed" % (rel, found[1]), why=found[0])


def send(remote, changes, title, approved=(), branch=None):
    """Propose `changes` ({path in the repository: its new bytes, or a function that makes them of those there now, None for
    no file}) to the team at `remote`: a branch from the default branch's last commit, and a pull request when gh can make
    one. {"branch", "url"}: the pull request's URL, or the one the host gave to make it, or None; None in place of both when
    the default branch says it all already. For a caller that holds the team's lock and fetched the remote."""
    import share
    commit = remote.default_commit()
    if commit is None:
        raise Stop("the repository's default branch has no commit: there is nothing to propose a change to")
    old, new = remote.read_some(commit, list(changes)), {}
    for path, data in changes.items():
        data = data(old.get(path)) if callable(data) else data
        if data is not None and data != old.get(path):
            new[path] = data
    if not new:
        return None
    checked(old, new, approved, share.machine())
    branch = branch or PREFIX + os.urandom(4).hex()
    said = remote.push(remote.commit(new, commit, True, title), branch)
    made = gh(remote.url, "pr", "create", "--repo", "REPO", "--head", branch, "--title", title, "--body", BODY)
    return {"branch": branch, "url": link_in(made, remote.url) or link_in(said, remote.url)}


def at(ident, url, cwd):
    """The team's repository, through the copy here of the identity with id `ident`; the user of `cwd` signs."""
    import teamgit
    import teamstate
    return teamgit.Remote(teamstate.state_path(ident, "repo"), url, teamgit.user_name(cwd or core.claudentity_home()))


def rules_in(data):
    """The rules in the bytes of a rules.md, as a session is shown them."""
    return [" ".join(e.split()) for e in wiki.entries_of(wiki.CONTROL.sub("", data.decode("utf-8-sig", "replace")))]


def with_rule(text):
    def change(data):
        data = data or b""
        if text in rules_in(data):
            return data
        end = b"\r\n" if b"\r\n" in data else b"\n"
        return data + (end if data and not data.endswith(b"\n") else b"") + ("- " + text).encode("utf-8") + end
    return change


def without_rule(text):
    return lambda data: b"".join(l for l in data.splitlines(True) if text not in rules_in(l)) if data else data


def with_soul(about, name):
    """The description in soul.md becomes `about`; its headings stay."""
    def change(data):
        if not data:
            return ("# %s\n\n%s\n" % (name, about)).encode("utf-8")
        out, done = [], False
        for l in data.splitlines(True):
            if not l.strip() or l.startswith(b"#"):
                out.append(l)
            elif not done:
                out.append(about.encode("utf-8") + l[len(l.rstrip(b"\r\n")):])
                done = True
        return b"".join(out) if done else data + (b"" if data.endswith(b"\n") else b"\n") + about.encode("utf-8") + b"\n"
    return change


# proposals.json of a team, only on this machine: [{"kind": "add", "remove" or "soul", "text", "state", "branch", "url", "time",
# "session" (it was spoken there), "error"}]. state: "waiting" (nothing was pushed), "open" (nobody knows whether the push of
# `branch` arrived), "sent", "refused" (by the remote or the check: not tried again by itself)

def proposals(ident):
    import teamstate
    return [r for r in core.user_list(teamstate.state_path(ident, "proposals.json"), dict)
            if r.get("kind") in TITLES and isinstance(r.get("text"), str)]


def keep(ident, rows):
    import teamstate
    core.write_json_atomic(teamstate.state_path(ident, "proposals.json"), rows)


def same(row, kind, text):
    return (row["kind"], row["text"]) == (kind, text)


def want(ident, kind, text, session=None, state="waiting", again=False):
    """Note that a change of the team's rules or soul is to be proposed (`state` "review": when the user asks for it);
    whether it is new, or waits still. One thing is proposed once: again when a command asks for one that was refused or
    waits for review, or (`again`) for one whose pull request was closed. For a caller that holds the records lock."""
    rows = proposals(ident)
    for r in rows:
        if same(r, kind, text) and not again and (session or r.get("state") not in ("refused", "review")):
            return r.get("state") in ("waiting", "open")
    rows = [r for r in rows if not same(r, kind, text)]
    keep(ident, rows + [{"kind": kind, "text": text, "state": state, "branch": None, "url": None, "time": wiki.stamp(),
                         "session": session}])
    return state == "waiting"


def update(ident, row, **fields):
    """Change what proposals.json says of `row`, and `row` itself."""
    row.update(fields)
    with core.locked():
        keep(ident, [row if same(r, row["kind"], row["text"]) else r for r in proposals(ident)])


def drop(ident, row):
    with core.locked():
        keep(ident, [r for r in proposals(ident) if not same(r, row["kind"], row["text"])])


def send_row(name, ident, remote, row):
    """Propose what `row` of proposals.json says, with the team's lock held and the remote fetched. The row has the branch's
    name before the push: after a stop, the remote tells whether it arrived."""
    import teamgit
    import teamnotes
    kind, text = row["kind"], row["text"]
    if row.get("state") == "open" and remote.has_branch(str(row.get("branch"))):
        return update(ident, row, state="sent", error=None)
    path, change = (SOUL, with_soul(text, name)) if kind == "soul" else (
        RULES, with_rule(text) if kind == "add" else without_rule(text))
    # a rule spoken in a session passed the whole check; one that the user gave to a command may name a word or a place
    passed = [] if row.get("session") else [teamnotes.tag_of(path[len(FOLDER):], l) for l in ("- " + text, text, "# " + name)]
    update(ident, row, state="open", branch=PREFIX + os.urandom(4).hex())
    try:
        got = send(remote, {path: change}, TITLES[kind], passed, row["branch"])
    except teamgit.TeamError as e:
        update(ident, row, state="waiting" if e.unsent else "open", error=str(e))
        raise
    except Exception:
        update(ident, row, state="waiting")  # it stopped before the push
        raise
    if got is None:  # the default branch says it already
        return drop(ident, row)
    update(ident, row, state="sent", url=got["url"], error=None)


def rules_came(name, default):
    """The default branch's rules and soul came (`default`: teamgate.fetch_default's; one it has not is not known). A line
    of the user's own rules.md that is now a rule of the team and that this user proposed (an "add" row of proposals:
    from a session, `rules add --team` or `team create`) leaves their own rules.md, whether or not they had it before
    they proposed it; a line they never proposed stays theirs. What is merged leaves the list. For a caller that holds
    the records lock."""
    import curator
    import learnbase
    own, ident = core.identity_wiki_path(name), core.identities()[name]
    rules, soul, rows = default.get("rules"), default.get("soul"), proposals(ident)
    mine = set(r["text"] for r in rows if r["kind"] == "add")

    def tidy():
        lines = wiki._lines(own, "rules")
        left = [l for l in lines if not (l.startswith("- ") and prov.norm(l) in rules and prov.norm(l) in mine)]
        if left != lines:
            wiki._save_memory(own, "rules", lines, left, "team", "now a rule of the team: %d" % (len(lines) - len(left)))
    if rules is not None and mine:
        learnbase.aside("taking out an own rule that is the team's now", curator.tracked, own, None, tidy)

    def merged(r):
        if r["kind"] == "soul":
            return soul is not None and r["text"] == soul
        return rules is not None and (r["text"] in rules) == (r["kind"] == "add")
    left = [r for r in rows if not merged(r)]
    if left != rows:
        learnbase.aside("the list of proposals", keep, ident, left)


def send_waiting(name, ident, link, cwd):
    """Propose what waits for it, at the end of a sync that worked, and tell the session that a rule came from. With the
    team's lock held. Never raises: what did not go waits for the next sync, unless the remote refuses it."""
    import learnbase
    import teamgit
    rows = [r for r in proposals(ident) if r.get("state") in ("waiting", "open")]
    if not rows:
        return
    try:
        remote = at(ident, link["url"], cwd)
        remote.fetch()
        for row in rows:
            session = row.get("session")
            if session and row["kind"] == "add" and row["text"] not in wiki.memory_entries(core.identity_wiki_path(name), "rules"):
                drop(ident, row)  # the user took it back
                continue
            try:
                send_row(name, ident, remote, row)
            except (teamgit.TeamError, Stop) as e:
                core.log_feedback("team", "a proposal to the team of %s did not go: %s" % (name, e))
                if isinstance(e, teamgit.AuthError):  # access may come back: it waits, and the session is told once
                    if session and not row.get("told"):
                        update(ident, row, told=True)
                        learnbase.tell(session, "proposing the change of the rules to the team failed, as the repository refuses "
                                                "this user; the next sync tries again (claudentity team status)")
                elif isinstance(e, Stop) or e.unsent and not isinstance(e, teamgit.Rejected):
                    update(ident, row, state="refused", error=str(e))
                    if session:
                        learnbase.tell(session, "%sproposing it to the team failed (claudentity team status)" % (
                            "the rule holds for you; " if row["kind"] == "add" else ""))
                continue
            if session and row["state"] == "sent":
                learnbase.tell(session, "proposed the change of the rules to the team: %s" % (row["url"] or "branch " + row["branch"]))
    except (teamgit.TeamError, core.StateError, OSError, wiki.WikiError) as e:
        core.log_feedback("team", "proposals to the team of %s wait: %s" % (name, e))


PROPOSED = ("The team's rules and soul change when the pull request is merged into the default branch. When `url` is null, "
            "the user makes it from the branch on the repository's site.")


def propose_now(name, ident, link, kind, text, again=False):
    """Propose one thing for a command: {"branch", "url"}, with "already" when that was done before; None when the default
    branch says it already. `again`: anew, as its pull request was closed."""
    import teamstate

    def row_now():
        return next((r for r in proposals(ident) if same(r, kind, text)), None)
    with core.locked():
        still(name, ident, link)
        want(ident, kind, text, again=again)
    with core.locked("team-" + ident, teamstate.LOCK_WAIT):
        remote = at(ident, link["url"], os.getcwd())
        remote.fetch()
        with core.locked():
            row = row_now()  # a sync or another command may have sent it meanwhile
        if row is None:  # the default branch had it: done
            return None
        if row["state"] == "sent":
            return {"branch": row["branch"], "url": row["url"], "already": True}
        update(ident, row, session=None)  # now the user asks for it
        send_row(name, ident, remote, row)
    return {"branch": row["branch"], "url": row["url"]} if row["state"] == "sent" else None


def not_proposed(e, **more):
    """The Stop for a proposal that failed (`e`) after the rest was done: `more` says what was."""
    if isinstance(e, Stop):
        return Stop(str(e), **dict(more, **e.more))
    return Stop("%s. It was not proposed yet: the next sync tries again, and so does this command" % str(e).rstrip("."), **more)


def team_rule(args):
    """`claudentity rules add|remove <text> --team`."""
    import curator
    import teamgit
    name, ident, link = linked(args.identity)
    text = " ".join(" ".join(args.text).split())
    if args.action not in ("add", "remove") or not text:
        raise Stop("say the rule: claudentity rules add|remove \"<text>\" --team")
    the_copy(ident)
    rules, own = wiki.memory_entries(core.team_wiki(name), "rules"), core.identity_wiki_path(name)
    out = {"identity": name, "note": PROPOSED}
    if args.action == "remove":
        hits = [r for r in rules if r == text] or [r for r in rules if text in r]
        if len(hits) != 1:
            raise Stop("%d rules of the team hold that text. Nothing changed" % len(hits), rules=hits or rules)
        text = hits[0]
        out["holds"] = "the rule holds, for you too, until the pull request is merged"
    elif text in rules:
        return {"identity": name, "rule": text, "already": True, "holds": "it is a rule of the team already"}
    else:
        wiki.scan(text)
        with core.locked():
            still(name, ident, link)
            curator.tracked(own, {"source": "extract", "evidence": "user"},
                            lambda: wiki.memory_add(own, "rules", text, "user", dup_ok=True))
        out["holds"] = "the rule holds for you now, and for the team when the pull request is merged"
    out["rule"] = text
    try:
        out["proposed"] = propose_now(name, ident, link, args.action, text, args.again)
    except (teamgit.TeamError, core.StateError, Stop) as e:
        raise not_proposed(e, rule=text, holds=out["holds"])
    return out


def team_soul(args):
    """`claudentity identity soul <name> --about <text>` of a linked identity."""
    import teamgit
    name, ident, link = linked(args.name)
    about, own = " ".join((args.about or "").split()), core.identity_wiki_path(name)
    problem = core.about_problem(about)
    if problem:
        raise Stop(problem)
    wiki.scan(about)
    out = {"name": name, "about": wiki.soul_about(own), "asked": about,
           "holds": "the soul is the team's: the one there is holds, for you too, until the pull request is merged"}
    if about == out["about"]:
        return dict(out, already=True)
    try:
        return dict(out, proposed=propose_now(name, ident, link, "soul", about), note=PROPOSED)
    except (teamgit.TeamError, core.StateError, Stop) as e:
        raise not_proposed(e, **out)


# ---------------------------------------------------------------- team create

NOTES = {
    "history": "What is shared stays in the repository's git history: `forget` takes a fact out of the team's knowledge, not "
               "out of the history.",
    "public": "Everybody can read this repository, and so what is shared. Nothing is shared by itself: `claudentity team held` "
              "shows what waits, `claudentity share` sends it.",
    "unknown": "Nobody here can tell whether the repository is public. If it is, everybody can read what is shared: ask the "
               "user.",
    "auto": "From now on facts learned in a checkout of the team are shared by themselves, with the user's git name; lines that "
            "name a secret or this machine stay here.",
    "approval": "Unless the host protects the default branch, approval is only a promise: whoever may push there can change the "
                "team's rules.",
    "merge": "Teammates can join once the pull request is merged: it brings the file .claudentity/team.json.",
    "soul": "The team's soul.md takes the place of the identity's own while it is linked; `claudentity team leave` puts its own "
            "back.",
    "pointer": "Put the file in `pointer` into the project's default branch (claudentity does not touch the checkout): it is "
               "what offers teammates to join."}


def pointer_at(remote):
    """What the default branch's team.json says at the last fetch: a dict, {} when it is broken, None when there is none."""
    import teamfacts
    import teamgit
    commit = remote.default_commit()
    data = remote.read(commit, teamgit.POINTER) if commit else None
    if data is None:
        return None
    got = teamfacts.parse_json(data.decode("utf-8-sig", "replace"))
    return got if isinstance(got, dict) else {}


def making(ident):
    """What an unfinished `team create` of the identity left: creating.json {"team", "url", "commits" (of the facts it pushed),
    "tags", "rules", "soul", "public", "branch" (of its pull request)}, or {}."""
    import teamstate
    got = core.user_json(teamstate.state_path(ident, "creating.json"))
    ok = isinstance(got.get("team"), str) and core.ID.match(got["team"]) and isinstance(got.get("commits"), list)
    return got if ok else {}


def free(remote, state):
    """Stop when the repository, fetched, has a team that an unfinished run of ours (`state`) did not make."""
    import teamgit
    there, facts = pointer_at(remote), remote.facts_commit()
    if there is not None and there.get("id") != state.get("team"):
        raise Stop("the repository has a team already: join it (`claudentity team join` in a checkout of the project)", join=True)
    if facts and facts not in state.get("commits", ()):
        raise Stop("the repository has a branch %s already: a team was made there. When its pull request is merged, join it "
                   "(`claudentity team join` in a checkout of the project)" % teamgit.BRANCH, join=True)


def own_rules(name, env):
    import share
    import teamnotes
    out = []
    for l in ["- " + " ".join(e.split()) for e in wiki.memory_entries(core.identity_wiki_path(name), "rules")]:
        found = share.check(l, env)
        out.append(teamnotes.entry("rules.md", l, found and found[0], env))
    return out


def own_soul(name, env):
    import share
    import teamnotes
    about = wiki.soul_about(core.identity_wiki_path(name))
    found = share.check(about, env) if about else None
    return teamnotes.entry("soul.md", about, found and found[0], env) if about else None


def asked_public(args, url):
    """Whether the repository is public: what gh says and the user says."""
    known, said = visibility(url), True if args.public else False if args.private else None
    if known is True and said is False:
        raise Stop("the repository is public: everybody could read what is shared. Run it with --public if the user wants that",
                   public=True)
    if known is not False and said is None:
        what, flags = ("the repository is public", "--public") if known else (
            "nobody here can tell whether the repository is public", "--public or --private")
        raise Stop("%s: in a public one everybody can read what is shared. Ask the user, then run it with %s" % (what, flags),
                   public=known)
    return bool(said or known)


def create(args):
    """`claudentity team create`. The facts go to the remote first, then the copy here is written and the identity linked,
    then the moved lines leave the own notes, then the pull request: a run that stops is finished by running it again."""
    import teamgit
    import teamstate
    import teamnotes
    ids = core.identities()
    name, cwd = args.identity, where(args)
    if name not in ids:
        raise Stop("no identity %s" % name)
    ident, info = ids[name], prov.git_info(cwd)
    link, state = core.team_link(name), making(ident)
    path = os.path.join(core.identity_wiki_path(name), core.TEAM_FILE)
    if link is None and os.path.exists(path):
        raise Stop("the link of identity %s in %s cannot be read: repair or delete it first" % (name, prov.fwd(path)))
    if link and state.get("team") != link["team"]:
        raise Stop("identity %s is linked to a team already (%s)" % (name, link["url"]))
    said = teamgit.run_git(["-C", info["root"], "config", "--get", "remote.origin.url"], teamgit.git_env()).stdout if info else b""
    origin = said.decode("utf-8", "replace").strip()
    if not args.repo and not origin:
        raise Stop("the checkout has no remote `origin`: give --repo <git URL>" if info else
                   "no repository: run it in the project's checkout, or give --repo <git URL>")
    url = teamgit.clean_url(args.repo or origin)
    if wiki.secret_problem(url):
        raise Stop("the repository's URL holds %s" % wiki.secret_problem(url))
    if state and state.get("url") != url:
        if link:
            raise Stop("identity %s is linked to the team it began to make at %s: run this with --repo of that one"
                       % (name, link["url"]))
        state = {}
    there = teamgit.pointer(cwd)
    if there and there["id"] != state.get("team"):
        raise Stop("this project has a team already: join it (`claudentity team join`)", join=True, url=there["url"])
    if args.plan:
        return plan(name, url, state)
    if not link:
        public = asked_public(args, url)
        with core.locked("team-" + ident, teamstate.LOCK_WAIT):
            if not state:
                teamnotes.drop_folder(core.team_dir(ident))  # of a team that the identity left
            try:
                link, state = make(args, name, ident, url, public, teamgit.user_name(cwd), info, state)
            finally:
                if not making(ident) and not core.team_link(name):
                    teamnotes.drop_folder(core.team_dir(ident))
    return finish(name, ident, link, state, cwd, origin)


def plan(name, url, state):
    """What `team create` would share. Writes nothing: the look at the repository goes through a folder that is deleted."""
    import share
    import teamgit
    import teamnotes
    env, tmp = share.machine(), tempfile.mkdtemp(prefix="claudentity-team-")
    try:
        remote = teamgit.Remote(os.path.join(tmp, "repo"), url, None)
        remote.fetch()
        free(remote, state)
    finally:
        teamnotes.drop_folder(tmp)
    rows = teamnotes.listed(teamnotes.facts_of(core.identity_wiki_path(name)), env)
    public = visibility(url)
    seen = {True: ["public"], False: ["auto"], None: ["unknown"]}[public]
    return {"identity": name, "url": url, "public": public, "share": [r for r in rows if "why" not in r],
            "keep": [r for r in rows if "why" in r], "rules": own_rules(name, env), "soul": own_soul(name, env),
            "notes": [NOTES[n] for n in ["history"] + seen + ["approval"]]}


def chosen(args, name, env):
    """(the tags, [the rules' texts], the soul or None) that the user chose, checked. The soul goes along unless the check
    holds it: then only when it is named."""
    import teamfacts
    import teamnotes
    tags = set(t.lower() for t in (args.tags or []) + (args.rules or []))
    notes = teamnotes.facts_of(core.identity_wiki_path(name))
    rows, rules, soul = teamnotes.listed(notes, env), own_rules(name, env), own_soul(name, env)
    every = rows + rules + [soul] * bool(soul)
    unknown = sorted(tags - set(r["tag"] for r in every))
    if unknown:
        raise Stop("no line of identity %s has the tag %s: run it with --plan again. Nothing was shared" % (name, ", ".join(unknown)))
    # a page's `when:` line that is a secret is replaced: teamnotes.pick
    whens = set(teamnotes.tag_of(rel, ls[0]) for rel, ls in teamfacts.rows_of(notes).items() if rel != "memory.md" and teamnotes.is_when(ls[0]))
    secret = [r for r in every if r["tag"] in tags - whens and r.get("why") == "secret"]
    if secret:
        raise Stop("a secret is never shared: %s. Nothing was shared" % secret[0]["what"], secret=secret)
    return (tags, [r["text"] for r in rules if r["tag"] in tags],
            soul["text"] if soul and ("why" not in soul or soul["tag"] in tags) else None)


def make(args, name, ident, url, public, author, info, state):
    """Push the first facts, then write the copy here and link the identity: (its link, creating.json)."""
    import share
    import teamfacts
    import teamgit
    import teamstate
    import teamnotes
    env = share.machine()
    remote = teamgit.Remote(teamstate.state_path(ident, "repo"), url, author)
    remote.fetch()
    free(remote, state)
    tags, rules, soul = chosen(args, name, env)
    notes = teamnotes.facts_of(core.identity_wiki_path(name))
    rows, also = teamnotes.pick(notes, tags, teamfacts.empty(), env, vague=True)
    if also:
        raise needs(also, env)
    facts, roots, bad = teamnotes.first_facts(notes, rows, tags, author, env)
    if bad:
        raise held_back(teamnotes.Refused(bad), env)
    state = {"team": state.get("team") or os.urandom(6).hex(), "url": url, "commits": state.get("commits") or [],
             "tags": sorted(tags), "rules": rules, "soul": soul, "public": public, "branch": None}

    def note(commit=None):
        state["commits"] += [commit] if commit else []
        core.write_json_atomic(teamstate.state_path(ident, "creating.json"), state)
    note()
    if remote.default_commit() is None:
        if not remote.empty():
            raise Stop("the repository's default branch has no commit, but it has other branches: push the default branch first")
        # before the facts: the first branch of an empty repository becomes the host's default one
        new = dict((path, data(None)) for path, data in three_files(name, state).items())
        checked({}, new, approved_files(name, state), env)
        remote.push(remote.commit(new, None, False, TITLES["create"]), remote.first_branch())
        remote.fetch()
        if pointer_at(remote) is None:
            raise Stop("the repository does not show the pushed branch as its default one: set its default branch, then run this again")
    commit = teamnotes.push_first(remote, facts, note)
    link = {"team": state["team"], "url": url, "name": name, "auto": not public, "roots": [info["root"]] if info else []}
    with core.locked():
        still(name, ident, None)
        teamnotes.settle(name, ident, link, commit, facts, roots, tags)
    return link, state


def three_files(name, state):
    """{path: the function that makes it} of the files that make a repository a team's. What somebody has there stays."""
    import teamgit

    def rules(data):
        for text in state["rules"]:
            data = with_rule(text)(data)
        return data or b""

    def soul(data):
        return data if data is not None else with_soul(state["soul"], name)(None)
    out = {teamgit.POINTER: lambda data: pointer_text(name, state).encode("utf-8"), RULES: rules}
    return dict(out, **({SOUL: soul} if state["soul"] else {}))


def approved_files(name, state):
    """The tags of the lines of soul.md and rules.md that go into the pull request."""
    import teamnotes
    return [teamnotes.tag_of("rules.md", "- " + t) for t in state["rules"]] + [
        teamnotes.tag_of("soul.md", l) for l in (state["soul"] or "", "# " + name)]


def pointer_text(name, state):
    import teamfacts
    import teamgit
    return json.dumps({"format": teamgit.FORMAT, "version": teamfacts.VERSION, "id": state["team"], "name": name, "url": state["url"],
                       "public": state["public"]}, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def finish(name, ident, link, state, cwd, origin):
    """The rest of `team create` once the identity is linked: the lines that moved leave the own notes, and the three files are
    proposed."""
    import share
    import teamfacts
    import teamgit
    import teamstate
    import teamnotes
    own, env = core.identity_wiki_path(name), share.machine()
    with core.locked():
        still(name, ident, link)
        there = teamfacts.load(teamstate.state_path(ident, "wiki"))
        rows, _ = teamnotes.pick(teamnotes.facts_of(own), set(state["tags"]), teamfacts.empty(), env, vague=True)
        have = dict((rel, set(prov.norm(l) for l in lines)) for rel, lines in teamfacts.rows_of(there).items())
        teamnotes.take_out(own, dict((rel, [l for l in lines if not l.strip() or prov.norm(l) in have.get(rel, ())])
                                     for rel, lines in rows.items()))
        left = len([r for r in teamnotes.listed(teamnotes.facts_of(own), env) if not r.get("name")])
    shared = len(teamfacts.keys_of(there))
    out = {"identity": name, "team": link["team"], "url": link["url"], "public": state["public"], "auto": link["auto"],
           "shared": shared, "kept": left, "rules": len(state["rules"]), "soul": bool(state["soul"])}
    try:
        with core.locked("team-" + ident, teamstate.LOCK_WAIT):
            remote = at(ident, link["url"], cwd)
            remote.fetch()
            base = remote.default_commit()  # a soul the repository has stays, and is not proposed
            had_soul = base is not None and SOUL in remote.read_some(base, [SOUL])
            if state.get("branch") and remote.has_branch(state["branch"]):
                out["proposed"] = {"branch": state["branch"], "url": None}  # an earlier run's, which stopped behind its push
            else:
                state["branch"] = PREFIX + os.urandom(4).hex()
                core.write_json_atomic(teamstate.state_path(ident, "creating.json"), state)
                out["proposed"] = send(remote, three_files(name, state), TITLES["create"], approved_files(name, state),
                                       state["branch"])  # None: they are on the default branch
            # None: the files went straight to the default branch of an empty repository; the next sync tidies then
            note_made(ident, state, out["proposed"] or {"branch": None, "url": None}, had_soul)
            os.remove(teamstate.state_path(ident, "creating.json"))
    except (teamgit.TeamError, core.StateError, Stop) as e:
        raise Stop("the team is made and %d facts are shared, but the files that let teammates join are not proposed yet: %s. "
                   "Run the same command again" % (shared, str(e).rstrip(".")), **out)
    notes = ["history", "public" if state["public"] else "auto", "approval"] + ["merge"] * bool(out["proposed"])
    if not origin or teamgit.address(origin) != teamgit.address(link["url"]):
        out["pointer"] = {"path": teamgit.POINTER, "text": pointer_text(name, state)}
        notes.append("pointer")
    return dict(out, notes=[NOTES[n] for n in notes])


def note_made(ident, state, proposed, had_soul):
    """Note in proposals.json the rules and soul that `team create` proposed (`proposed`: its branch and pull request),
    as sent: the merge then takes the user's own copies of those rules out, and `team status` lists them while they
    wait. No soul when the repository had one (`had_soul`): create keeps that, so there is nothing to merge."""
    kinds = [("add", text) for text in state["rules"]]
    kinds += [("soul", state["soul"])] if state["soul"] and not had_soul else []
    with core.locked():
        rows = [r for r in proposals(ident) if not any(same(r, kind, text) for kind, text in kinds)]
        keep(ident, rows + [{"kind": kind, "text": text, "state": "sent", "branch": proposed["branch"],
                             "url": proposed.get("url"), "time": wiki.stamp(), "session": None, "error": None}
                            for kind, text in kinds])


# ---------------------------------------------------------------- team join, decline, leave

def declined():
    """The ids of the teams that the user does not want to join, or cannot see."""
    return core.user_list(os.path.join(core.claudentity_home(), "team", "declined.json"), str)


def set_declined(ident, yes=True):
    """Put the team with id `ident` on that list, or take it off. For a caller that holds the records lock."""
    old = declined()
    new = [t for t in old if t != ident] + [ident] * yes
    if new != old:
        core.write_json_atomic(os.path.join(core.claudentity_home(), "team", "declined.json"), new)


def the_pointer(cwd):
    import teamgit
    got = teamgit.pointer(cwd)
    if not got:
        raise Stop("no team here: %s is in no checkout with a .claudentity/team.json that claudentity can read" % prov.fwd(cwd))
    return got


def not_borrowed(there):
    """Stop when an identity is linked to the team that the pointer `there` names by its id, in another repository: a pointer
    that anybody may have written does not stand for that team."""
    import teamgit
    for name in sorted(core.identities()):
        link = core.team_link(name)
        if link and link["team"] == there["id"] and teamgit.address(link["url"]) != teamgit.address(there["url"]):
            raise Stop("this project's .claudentity/team.json names the team of identity %s by its id, but another repository "
                       "(%s, not %s): it is not that team. Nothing changed" % (name, there["url"], link["url"]))


def decline(args):
    """`claudentity team decline`."""
    there = the_pointer(where(args))
    not_borrowed(there)
    with core.locked():
        set_declined(there["id"])
    return {"declined": there["id"], "name": there["name"], "url": there["url"],
            "note": "It is not offered again. `claudentity team join` in the project links it any time."}


def join(args):
    """`claudentity team join`. Nothing is made or linked before the repository was read and says that the team is its own: the
    pointer file comes from a checkout that anybody may have written."""
    import team
    import teamfacts
    import teamstate
    import teamnotes
    cwd = where(args)
    there, ids = the_pointer(cwd), core.identities(strict=True)
    if there["version"] > teamfacts.VERSION:
        raise Stop("the team's data has a newer format (%d) than this claudentity knows: update claudentity" % there["version"])
    not_borrowed(there)
    mine = [n for n in sorted(ids) if (core.team_link(n) or {}).get("team") == there["id"]]
    if mine:
        return {"identity": mine[0], "team": there["id"], "url": there["url"], "already": True}
    if args.into and args.as_name:
        raise Stop("give --as or --into, not both")
    name = args.into or args.as_name or there["name"]
    problem = core.identity_name_problem(name)
    if problem:
        raise Stop(problem)
    if args.into and name not in ids:
        raise Stop("no identity %s" % name)
    if args.into and os.path.exists(os.path.join(core.identity_wiki_path(name), core.TEAM_FILE)):
        raise Stop("identity %s is linked to a team already: choose another one" % name)
    if not args.into and os.path.exists(core.identity_wiki_path(name)):
        raise Stop("identity %s exists already: ask the user whether it becomes their own notes of this team (--into %s; its facts "
                   "stay on this machine), or the team gets another name here (--as <name>)" % (name, name), taken=name, url=there["url"])
    ident = ids[name] if args.into else os.urandom(6).hex()
    with core.locked("team-" + ident, teamstate.LOCK_WAIT):
        try:
            teamnotes.drop_folder(core.team_dir(ident))  # of a team that the identity left
            link, soul = look(there, ident, cwd)
            with core.locked():
                enter(name, ident, link, soul, args.into)
                set_declined(there["id"], False)
        finally:
            if not core.team_link(name) or core.identities().get(name) != ident:
                teamnotes.drop_folder(core.team_dir(ident))
    got, folder = team.sync(name, cwd), core.team_wiki(name)
    here = folder and os.path.isdir(folder)
    out = {"identity": name, "made": not args.into, "team": there["id"], "url": there["url"], "auto": link["auto"],
           "facts": len(teamfacts.keys_of(teamnotes.facts_of(folder))) if here else 0,
           "rules": wiki.memory_entries(folder, "rules") if here else [],
           "own": len(teamfacts.keys_of(teamnotes.facts_of(core.identity_wiki_path(name)))),
           "notes": [NOTES["auto" if link["auto"] else "public" if there.get("public") else "unknown"], NOTES["history"],
                     "The team's rules hold in the sessions of this identity. Its own notes stay on this machine."] + [
                         NOTES["soul"]] * bool(args.into)}
    if got["error"]:
        raise Stop("identity %s is linked, but its first sync did not end: %s. The next one goes on" % (name, got["error"]), **out)
    return out


def look(there, ident, cwd):
    """Read the repository that the pointer `there` names for the first time: (the link to write, the team's soul or None)."""
    import teamgate
    import teamgit
    import teamstate
    remote = at(ident, there["url"], cwd)
    try:
        remote.fetch()
        default = teamgate.fetch_default(remote, {"team": there["id"]}, teamstate.state_path(ident, "default.json"))
        if (pointer_at(remote) or {}).get("id") != there["id"]:
            raise Stop("the repository %s does not say yet that this team is its own: the pull request with .claudentity/team.json is "
                       "not merged there. Nothing was linked" % there["url"], url=there["url"])
    except teamgit.AuthError as e:
        core.log_feedback("team", "join: %s" % e)
        with core.locked():
            set_declined(there["id"])
        raise Stop("you have no access to the team's repository %s, or it is gone: nothing was linked, and it is not offered again. "
                   "With access, run `claudentity team join`" % there["url"], declined=there["id"], url=there["url"])
    auto = there.get("public") is False and visibility(there["url"]) is not True
    return {"team": there["id"], "url": there["url"], "name": there["name"], "auto": auto, "roots": []}, default.get("soul")


def enter(name, ident, link, soul, into):
    """Link identity `name`, made first unless `into`: whole, or not at all. Under the records lock."""
    folder = core.identity_wiki_path(name)
    if into:
        still(name, ident, None)
        mine = wiki.soul_about(folder)  # the team's soul takes its place while linked: leave puts it back
        return core.write_json_atomic(os.path.join(folder, core.TEAM_FILE), dict(link, soul_before=mine) if mine else link)
    if os.path.exists(folder):
        raise Stop("identity %s exists already" % name, taken=name)
    new = "%s.joining-%s" % (folder, ident)  # no identity's name: nobody reads it before it is whole
    try:
        os.makedirs(new)
        core.folder_id(new, ident)
        try:
            wiki.write_soul(new, name, soul)
        except wiki.WikiError:
            wiki.write_soul(new, name, "the project %s, with its team" % name)
        core.write_json_atomic(os.path.join(new, core.TEAM_FILE), link)
        files.replace_file(new, folder)
    finally:
        shutil.rmtree(new, ignore_errors=True)


def leave(args):
    """`claudentity team leave`. First what would be lost goes to the own notes, then the link, then the copy here; nothing is
    sent."""
    import teamfacts
    import teamgit
    import teamstate
    import teamnotes
    ids = core.identities()
    ident = ids.get(args.identity)
    state = making(ident) if ident else {}
    if state:  # its facts are at the remote: leaving would strand them there
        raise Stop("a `claudentity team create` of identity %s did not end: run the same command again to finish it. To give the "
                   "team up instead, delete the branch %s%s of %s at its host, then the folder %s" % (
                       args.identity, teamgit.BRANCH, " and the branch " + state["branch"] if state.get("branch") else "",
                       state.get("url"), prov.fwd(core.team_dir(ident))))
    if ident and not core.team_link(args.identity) and os.path.isdir(core.team_dir(ident)):
        with core.locked("team-" + ident, teamstate.LOCK_WAIT):  # an earlier run, or a `team create`, stopped
            return {"identity": args.identity, "left": None, "copy_deleted": teamnotes.drop_folder(core.team_dir(ident))}
    name, ident, link = linked(args.identity)
    own, out = core.identity_wiki_path(name), {"identity": name, "left": link["url"]}
    with core.locked("team-" + ident, teamstate.LOCK_WAIT):
        with core.locked():
            still(name, ident, link)
            folder = teamstate.state_path(ident, "wiki")
            here = os.path.isdir(folder)
            facts = teamfacts.load(folder) if here else teamfacts.empty()
            rules = wiki.memory_entries(folder, "rules") if here else []
            try:
                rows, taken = teamnotes.unsent(ident)
            except teamgit.TeamError:  # base.json is damaged: what was sent cannot be told
                out["unsent_unknown"] = True
                rows, taken = teamfacts.rows_of(facts), 0
            out.update(unsent=count(rows), removals_not_sent=taken)
            if args.keep:
                rows = teamfacts.rows_of(facts)
                out.update(kept=len(teamfacts.keys_of(facts)), rules_kept=keep_rules(own, rules))
            else:
                out["rules_gone"] = rules
            lost = teamnotes.to_own(name, rows, facts)
            if lost:
                out["refused"] = [teamnotes.entry(rel, l, "secret") for rel, l in lost]
            set_declined(link["team"])  # opening the project does not ask at once whether to join
            out["soul_restored"] = own_soul_back(name, own, link)
            os.remove(os.path.join(own, core.TEAM_FILE))
        out["copy_deleted"] = teamnotes.drop_folder(core.team_dir(ident))
    out.update(own=len(teamfacts.keys_of(teamnotes.facts_of(own))), declined=link["team"])
    out["note"] = ("The identity is the user's alone again: nothing is shared or received. What was shared stays with the team. "
                   "The `unsent` lines were never sent; they are in the own notes now. The team is not offered again when the "
                   "project is opened: `claudentity team join` in a checkout of it joins it again.") + (
        " Its own soul.md, which the team's had taken the place of, is back." if out["soul_restored"] else "")
    return out


def own_soul_back(name, own, link):
    """Put back the soul identity `name` had before `team join --into` (the link's `soul_before`); whether it did."""
    before = link.get("soul_before")
    if not isinstance(before, str) or not before.strip() or before == wiki.soul_about(own):
        return False
    try:
        wiki.write_soul(own, name, before)
    except wiki.WikiError as e:
        core.log_feedback("team", "leave: the soul of %s from before the team is not put back: %s" % (name, e))
        return False
    return True


def count(rows):
    """How many lines `rows` ({file: lines}) has, blank ones not counted."""
    return len([l for lines in rows.values() for l in lines if l.strip()])


def keep_rules(own, rules):
    """Put the team's `rules` into the own rules.md, or into memory.md when that is full; how many are kept."""
    import curator
    n = 0
    for text in rules:
        for target in ("rules", "memory"):
            try:
                curator.tracked(own, {"source": "extract"}, lambda: wiki.memory_add(own, target, text, "team", dup_ok=True))
                n += 1
                break
            except wiki.WikiError:
                pass
    return n


# ---------------------------------------------------------------- team sync, status, held

def cmd_sync(args):
    """Sync the identity, or every identity with a team; print {identity: team.sync's counts and error} as one line."""
    ids = core.identities()
    problem = "no identity %s" % args.identity if args.identity and args.identity not in ids else None
    names = [n for n in ([args.identity] if args.identity else sorted(ids)) if not problem and core.team_link(n)]
    if not names:
        problem = problem or ("identity %s is not linked to a team" % args.identity if args.identity
                              else "no identity is linked to a team")
        core.fail(problem)
        return say({"error": problem}, 1)
    import team  # only for a linked identity
    out = dict((n, team.sync(n, args.cwd or os.getcwd())) for n in names)
    return say(out, 1 if any(got["error"] for got in out.values()) else 0)


def status(args):
    """`claudentity team status`: {identity: what there is to say of its team}. Asks no remote."""
    out, ids = {}, core.identities()
    for name in [n for n in sorted(ids) if core.team_link(n)]:
        import teamgit
        import teamstate
        import teamnotes
        link, ident = core.team_link(name), ids[name]
        last = core.user_json(teamstate.state_path(ident, "status.json"))
        out[name] = {"team": link["team"], "url": link["url"], "auto": link.get("auto") is True, "synced": last.get("synced"),
                     "error": last.get("error"), "held": len(held_of(name, ident)["held"]), "unfinished": bool(making(ident)),
                     "proposals": [dict((k, r.get(k)) for k in ("kind", "text", "state", "branch", "url", "error"))
                                   for r in proposals(ident)]}
        try:
            rows, taken = teamnotes.unsent(ident)
            out[name]["unsent"] = count(rows) + taken
        except teamgit.TeamError as e:
            out[name].update(unsent=None, error=out[name]["error"] or str(e))
    return out


def held_of(name, ident):
    """{"held": [an entry with why for each line of the own notes that held.json names], "secret": how many lines are in no
    wiki, as they hold one}. A line that is gone from the notes is not offered."""
    import share
    import teamfacts
    import teamstate
    import teamnotes
    env, own = share.machine(), core.identity_wiki_path(name)
    rows = teamfacts.rows_of(teamnotes.facts_of(own))
    rows["rules.md"] = ["- " + e for e in wiki.memory_entries(own, "rules")]
    by_text = {}
    for rel, lines in rows.items():
        for l in lines:
            if l.strip():
                by_text.setdefault(prov.norm(l), []).append((rel, l))
    found, secret = {}, 0
    for h in core.user_list(teamstate.state_path(ident, "held.json"), dict):
        rel, text, why = str(h.get("rel")), h.get("text"), h.get("why")
        if why == "secret" or not isinstance(text, str):
            secret += 1
            continue
        hits = [(rel, text)] if text == rel[6:] and rel in rows else by_text.get(text, [])
        hits = [x for x in hits if x[0] == rel] or hits
        if hits:
            got = teamnotes.entry(hits[0][0], hits[0][1], why if why in ("word", "env") else None, env)
            found[got["tag"]] = dict(got, why=why)
    return {"held": list(found.values()), "secret": secret}


def held(args):
    """`claudentity team held`: {identity: held_of's}."""
    ids = core.identities()
    names = [linked(args.identity)[0]] if args.identity else [n for n in sorted(ids) if core.team_link(n)]
    return dict((n, held_of(n, ids[n])) for n in names)


# ---------------------------------------------------------------- share and restore

def needs(also, env):
    """The Stop for lines that have to go with what the user named: [(file, line or page name, reason)]."""
    import share
    import teamnotes
    rows = []
    for rel, l, reason in also:
        found = share.check_name(l[:-3], env) if rel[6:] == l else share.check(l, env)
        rows.append(dict(teamnotes.entry(rel, l, found and found[0], env), reason=reason))
    return Stop("more has to go with it: show the user the lines in `also`, and name their tags too (--tags) if the user agrees. "
                "Nothing was shared", also=rows)


def held_back(e, env):
    """The Stop for a teamnotes.Refused."""
    import teamnotes
    if e.secret:
        secret = [teamnotes.entry(rel, l, why, env) for rel, l, why in e.rows if why == "secret"]
        return Stop("a secret is never shared: %s. Nothing was shared" % secret[0]["what"], secret=secret)
    return needs([(rel, l, "the check holds it: it names a secret, a login or this machine") for rel, l, _ in e.rows], env)


def held_kind(line, env):
    """The kind of share.check that holds `line` back, or None. A word or env line passes when it is named; a secret never."""
    import share
    found = share.check(line, env)
    return found and found[0]


def candidates(lines, env):
    """An entry for each of the `lines` [(file, line)], to choose from."""
    import share
    import teamnotes
    out = {}
    for rel, l in lines:
        found = share.check(l, env)
        out.setdefault(teamnotes.tag_of(rel, l), teamnotes.entry(rel, l, found and found[0], env))
    return list(out.values())


A_RULE = "that is a rule: `claudentity rules add \"<text>\" --team` proposes it. Nothing was shared"


def named(args, notes, rules, env):
    """The tags of the lines of the own `notes` that the user names; Stop, with the candidates, when that is not clear."""
    import lookup
    import recall
    import teamfacts
    import teamnotes
    lines = [(rel, l) for rel, rows in teamfacts.rows_of(notes).items() for l in rows if l.strip()]
    if args.tags:
        tags = set(t.lower() for t in args.tags)
        unknown = sorted(tags - set(teamnotes.tag_of(rel, l) for rel, l in lines + [(r, r[6:]) for r, _ in lines if r != "memory.md"]))
        if set(unknown) & set(teamnotes.tag_of("rules.md", l) for l in rules):
            raise Stop(A_RULE)
        if unknown:
            raise Stop("no line of the own notes has the tag %s: see `claudentity team held`. Nothing was shared" % ", ".join(unknown))
        return tags
    piece = " ".join(args.text.split())
    whole = [x for x in lines if prov.norm(x[1]) == piece]
    hits = whole or [x for x in lines if piece in prov.norm(x[1])]
    tags = set(teamnotes.tag_of(*x) for x in hits)
    if len(tags) == 1 and (whole or not any(held_kind(l, env) in ("word", "env") for _, l in hits)):
        return tags
    if len(tags) == 1:  # naming it lets it pass the check: by its tag or all its words, never by a piece of them
        raise Stop("that line is held back from the team (see `what`): name it by its tag (--tags) or give all of its text, once "
                   "the user has read it. Nothing was shared", candidates=candidates(hits, env))
    if not hits and any(piece in l for l in rules):
        raise Stop(A_RULE)
    docs = [recall.Doc(str(i), "own", prov.norm(l), "") for i, (_, l) in enumerate(lines)] if not hits else []
    near = hits or [lines[i] for i, _ in lookup.rank_docs(docs, piece, 5)]
    raise Stop("%s: name one by its tag (--tags). Nothing was shared" % (
        "%d lines of the own notes hold that text" % len(tags) if hits else "no line of the own notes holds that text"),
        candidates=candidates(near, env))


def share_lines(args):
    """`claudentity share <text> | --tags T...`: the own lines that the user names move to the team's wiki, and are sent."""
    import undolog
    import share
    import teamfacts
    import teamstate
    import teamnotes
    name, ident, link = linked(args.identity)
    the_copy(ident)
    if bool((args.text or "").strip()) == bool(args.tags):
        raise Stop("share what? Give the text of one line, or --tags")
    env, own = share.machine(), core.identity_wiki_path(name)
    with core.locked():
        still(name, ident, link)
        notes = teamnotes.facts_of(own)
        tags = named(args, notes, ["- " + e for e in wiki.memory_entries(own, "rules")], env)
        there = teamfacts.load(teamstate.state_path(ident, "wiki"), (teamstate.read_base(ident) or {}).get("facts"))
        rows, also = teamnotes.pick(notes, tags, there, env)
        secret = [(rel, l, "secret") for rel, ls in rows.items() for l in ls if (share.check(l, env) or [None])[0] == "secret"]
        if secret:
            raise held_back(teamnotes.Refused(secret), env)
        if also:
            raise needs(also, env)
        if not rows:
            raise Stop("only a page's name or its `when:` line is named: name the lines of the page too. Nothing was shared")
        before = undolog.own_texts(name)
        try:
            teamnotes.into_team(ident, rows, notes["lines"], tags, env)
        except teamnotes.Refused as e:
            raise held_back(e, env)
        teamnotes.take_out(own, rows)
        undolog.drop_held(ident, undolog.held_gone(name, before))
    moved = [teamnotes.entry(rel, l) for rel, ls in rows.items() for l in ls if l.strip()]
    out = {"identity": name, "shared": moved}
    return dict(out, note=NOTES["history"], **sent(name, ident, rows, out, "the lines are in the team's facts on this machine, and "
                                                   "no more in the own notes"))


def sent(name, ident, rows, out, done):
    """Sync, and {"sent": True} when the lines `rows` are at the remote; a Stop that says what is `done`, with the fields
    `out`, when they are not yet."""
    import team
    import teamfacts
    import teamgit
    import teamstate
    got = team.sync(name, os.getcwd())
    try:
        facts = (teamstate.read_base(ident) or {}).get("facts") or teamfacts.empty()
    except teamgit.TeamError:
        facts = teamfacts.empty()
    there = dict((rel, set(prov.norm(l) for l in ls)) for rel, ls in teamfacts.rows_of(facts).items())
    if all(prov.norm(l) in there.get(rel, ()) for rel, ls in rows.items() for l in ls
           if l.strip() and not (rel != "memory.md" and wiki.WHEN.match(l.strip()))):
        return {"sent": True}
    raise Stop("not sent yet: %s. But %s: the next sync sends them" % (
        str(got["error"] or "the sync left them out, see `claudentity team held`").rstrip("."), done), **dict(out, sent=False))


def restore(args):
    """`claudentity restore <text>`: a forgotten fact of the team's list, or of the own one, comes back."""
    import learnbase
    import learnlog
    ids, name, piece = core.identities(), args.identity, " ".join(args.text.split())
    if not name and len(ids) == 1:
        name = list(ids)[0]
    if name != learnbase.SHARED and name not in ids:
        raise Stop("no identity %s" % name if name else "give --identity: the identities are %s" % (", ".join(sorted(ids)) or "(none yet)"))
    if not piece:
        raise Stop("restore what?")
    ident = learnbase.record_id(name)
    link = core.team_link(name) if name != learnbase.SHARED else None
    rows = [(o, e) for o in ([learnbase.team_owner(ident)] if link else []) + [ident] for e in learnlog.forgotten(o)
            if isinstance(e, dict) and isinstance(e.get("tag"), str)]
    texts = [(o, e) for o, e in rows if isinstance(e.get("text"), str) and e["text"]]
    hits = [x for x in texts if piece in (x[1]["text"], x[1]["tag"])] or [x for x in texts if piece in x[1]["text"]]
    if not hits:
        if any(not e.get("text") and e["tag"] in (piece, prov.fact_tag(e.get("rel") or "memory.md", piece)) for _, e in rows):
            raise Stop("that fact cannot be restored: its text was left out of the list, as the check before sharing held it. Say the "
                       "fact again in a session")
        raise Stop("no forgotten fact holds that text", forgotten=[as_forgotten(x) for x in texts[-10:]],
                   without_text=len(rows) - len(texts))
    if len(set((e["text"], e.get("rel")) for _, e in hits)) > 1:
        raise Stop("%d forgotten facts hold that text: name one by its tag, or give more of it" % len(hits),
                   forgotten=[as_forgotten(x) for x in hits])
    owner, e = hits[0]  # the team's, when it is on both lists
    if learnlog.team_forgotten_path(owner):
        if piece not in (e["text"], e["tag"]) and held_kind(e["text"], None) in ("word", "env"):  # naming it lets it pass: never a piece of it
            import share
            found = share.check(e["text"])
            raise Stop("that fact is held back from the team (see `what`): give its tag or all of its text, once the user has read "
                       "it. Nothing was restored", candidates=[dict(as_forgotten(hits[0]), why=found[0], what=found[1])])
        return restore_team(name, ident, link, owner, e)
    return restore_own(name, ident, owner, e)


def as_forgotten(row):
    owner, e = row
    return {"tag": e["tag"], "text": e["text"], "rel": e.get("rel"), "by": e.get("by"), "time": e.get("time"),
            "team": owner.startswith("team:")}


def restore_own(name, ident, owner, e):
    """restore's work on the own or the shared wiki."""
    import curator
    import learnbase
    import learnlog
    import undolog
    text, folder = e["text"], core.shared_wiki() if name == learnbase.SHARED else core.identity_wiki_path(name)
    rel = e.get("rel") or next((r for r in prov.rels(folder) if prov.fact_tag(r, text) == e["tag"]), "memory.md")
    key = prov.key(rel, text)
    rec = undolog.undone_record(ident, key)

    def put():
        if not rel.startswith("pages/"):
            return wiki.memory_add(folder, rel[:-3], text, "restore", dup_ok=True)
        cur = wiki.read(folder, rel[6:])
        head = (cur["text"] or wiki.default_when(rel[6:])).rstrip("\n")
        return wiki.write(folder, rel[6:], "%s\n- %s\n" % (head, text), cur["base"], "restore", "restored a line", dup_ok=True)
    with core.locked():
        if learnbase.record_id(name) != ident:
            raise Stop("no identity %s" % name)
        already = key in prov.lines_of(rel, prov.texts(folder).get(rel))
        if not already:
            curator.tracked(folder, {"source": "extract", "evidence": "user"}, put)
            if rec:
                wiki.meta_update(folder, lambda meta: meta["lines"].update({key: rec}))
        learnlog.set_forgotten([(owner, e, False)])
    return {"identity": name, "restored": text, "rel": rel, "team": False, "already": already}


def restore_team(name, ident, link, owner, e):
    """restore's work on the team's wiki: the line is there again, off the team's list, and sent."""
    import learnlog
    import undolog
    import share
    import teamstate
    import teamnotes
    the_copy(ident)
    text, rel, env = e["text"], e.get("rel") or "memory.md", share.machine()
    line, key = "- " + text, prov.key(rel, text)
    found = share.check(line, env)
    if found and found[0] == "secret":
        raise Stop("a secret is never shared: %s. Nothing was restored" % found[1])
    rec = undolog.undone_record(ident, key) or teamnotes.team_record(ident, key, link)
    with core.locked():
        still(name, ident, link)
        if not any(isinstance(x, dict) and x.get("tag") == e["tag"] for x in learnlog.forgotten(owner)):
            raise Stop("a sync took that fact off the list meanwhile: it is the team's again")
        page = rel != "memory.md"
        there = prov.texts(teamstate.state_path(ident, "wiki")).get(rel)
        already = key in prov.lines_of(rel, there)
        rows = {rel: ([wiki.default_when(rel[6:])] if page and there is None else []) + [line]}
        # the user read this text and asks for it; the page's name was the team's before
        tags = [e["tag"]] + ([teamnotes.tag_of(rel, rel[6:])] if page else [])
        try:
            teamnotes.into_team(ident, rows, {key: rec} if rec else {}, tags, env)
        except teamnotes.Refused as x:
            raise held_back(x, env)
    out = {"identity": name, "restored": text, "rel": rel, "team": True, "already": already}
    return dict(out, **sent(name, ident, {rel: [line]}, out, "the fact is back in the team's facts on this machine"))


# ---------------------------------------------------------------- the command line

cmd_team_rule, cmd_team_soul = command(team_rule), command(team_soul)


def add_parser(sub):
    team = sub.add_parser("team", help="identities shared with a team through its git repository")
    ts = team.add_subparsers(dest="action")
    ts.required = True
    cr = ts.add_parser("create", help="make a team of an identity: share the facts you choose, propose its rules")
    cr.add_argument("identity")
    cr.add_argument("--repo", metavar="URL", help="the team's git repository (default: the project's own, its remote origin)")
    cr.add_argument("--plan", action="store_true", help="only show what can be shared, and what stays and why")
    who = cr.add_mutually_exclusive_group()
    who.add_argument("--public", action="store_true", help="everybody can read the repository: facts are shared only by `share`")
    who.add_argument("--private", action="store_true", help="only the team can read the repository")
    cr.add_argument("--tags", nargs="*", metavar="T", help="the lines and page names to share, by their tags in the plan")
    cr.add_argument("--rules", nargs="*", metavar="T", help="the rules to propose, by their tags in the plan")
    cr.set_defaults(func=command(create))
    jo = ts.add_parser("join", help="link to the team that the project's .claudentity/team.json names")
    jo.add_argument("--as", dest="as_name", metavar="NAME", help="make a new identity of this name for it")
    jo.add_argument("--into", metavar="NAME", help="link this identity; what it knows stays on this machine")
    jo.set_defaults(func=command(join))
    de = ts.add_parser("decline", help="do not offer the project's team again")
    de.set_defaults(func=command(decline))
    le = ts.add_parser("leave", help="end the link to the team and delete the copy of its facts here")
    le.add_argument("identity")
    le.add_argument("--keep", action="store_true", help="first copy the team's facts and rules into the own notes")
    le.set_defaults(func=command(leave))
    sy = ts.add_parser("sync", help="bring what the team learned here, and what was learned here to the team")
    sy.add_argument("identity", nargs="?", help="default: every identity linked to a team")
    sy.set_defaults(func=lambda args: cmd_sync(args))
    for p in (cr, jo, de, sy):
        p.add_argument("--cwd", help="the folder the user works in (default: the current one)")
    ts.add_parser("status", help="the linked identities: their last sync and what waits").set_defaults(func=command(status))
    he = ts.add_parser("held", help="the lines that stayed in the own notes, and why")
    he.add_argument("identity", nargs="?", help="default: every identity linked to a team")
    he.set_defaults(func=command(held))
    sh = sub.add_parser("share", help="move a line of the own notes to the team")
    sh.add_argument("text", nargs="?")
    sh.add_argument("--tags", nargs="+", metavar="T", help="the lines by their tags, as `team held` shows them")
    sh.add_argument("--identity", help="the identity; the only linked one when there is just one")
    sh.set_defaults(func=command(share_lines))
    back = sub.add_parser("restore", help="bring back a forgotten fact, the team's or your own")
    back.add_argument("text", help="a piece of it, or its tag")
    back.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    back.set_defaults(func=command(restore))
