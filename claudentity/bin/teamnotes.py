"""Lines on their way between the user's own notes and the team's wiki: which of them may go, what has to go with them, and
the moving itself, for the commands `team create`, `team leave`, `share` and `restore`. Nothing here touches the network."""
import os
import shutil
import time

import core
import curator
import prov
import share
import team
import teamfacts
import teamgate
import teamgit
import teamstate
import wiki


def tag_of(rel, line):
    """The tag a person names a line of file `rel` by, or (line `x.md` of `pages/x.md`) a page's name."""
    return prov.fact_tag(rel, line)


def facts_of(folder):
    """The facts in the wiki `folder`, without a list of forgotten ones."""
    return dict(teamfacts.load(folder), forgotten=[])


def entry(rel, line, why=None, env=None):
    """{"tag", "rel", "text"} of a line, or of a page's name (then with "name"); with `why`, what keeps it here ("why", and
    "what" in words). A secret has no text."""
    name = rel.startswith("pages/") and line == rel[6:]
    out = {"tag": tag_of(rel, line), "rel": rel, "text": None if why == "secret" else line if name else prov.norm(line)}
    if name:
        out["name"] = True
    if why:
        found = share.check_name(line[:-3], env) if name else share.check(line, env)
        out.update(why=why, what=found[1] if found else "it stands together with something that is held back")
    return out


def listed(facts, env):
    """An `entry` for each page's name and each line of `facts`, which no team has yet, with `why` when the check holds it."""
    _, held, names = teamgate.screen(dict(facts, lines={}), teamfacts.empty(), teamfacts.empty(), set(), env)
    why = dict(((rel, l), w) for rel, l, w in held)
    why.update(((rel, rel[6:]), w) for rel, w in names)
    out = {}
    for rel, rows in teamfacts.rows_of(facts).items():
        for l in ([rel[6:]] if rel != "memory.md" else []) + rows:
            if l.strip():
                out.setdefault((rel, tag_of(rel, l)), entry(rel, l, why.get((rel, l)), env))
    return list(out.values())


def is_when(line):
    return bool(wiki.WHEN.match(line.strip()))


def pick(own, tags, there, env, vague=False):
    """What goes to the team when the user names `tags` of the facts `own`: ({file: its lines}, [(file, line, reason)] of what
    has to go with them and is not named). `there`: the team's facts. A page that is new there needs its name and its
    `when:` line; one that is a secret, or (`vague`) not named, is replaced by words that only repeat the name."""
    out, also = {}, []
    for rel, rows in teamfacts.rows_of(own).items():
        kept, after = [], False
        for piece in teamfacts.pieces_of(rel, rows):
            some = [l for l in piece if l.strip()]
            named = [l for l in some if tag_of(rel, l) in tags]
            if not some:
                kept += piece if after else ()
                continue
            after = bool(named) and not (len(piece) == 1 and rel != "memory.md" and is_when(piece[0]))
            if after:
                kept += piece
                also += [(rel, l, "the rest of the code block") for l in dict.fromkeys(some) if l not in named]
        if not kept:
            continue
        if rel != "memory.md" and rel[6:] not in there["pages"]:
            if tag_of(rel, rel[6:]) not in tags:
                also.append((rel, rel[6:], "the name of the page, which is new for the team"))
            first = rows[0] if is_when(rows[0]) else None
            found = share.check(first, env) if first else None
            if first and tag_of(rel, first) not in tags and not vague and not (found and found[0] == "secret"):
                also.append((rel, first, "the page's `when:` line"))
            if not first or tag_of(rel, first) not in tags or found and found[0] == "secret":
                first = wiki.default_when(rel[6:])
            kept = [first] + kept
        out[rel] = kept
    return out, also


def add(facts, rel, rows, records):
    """Put the lines `rows` of file `rel` into `facts`, each that is not there, with its record of `records` or a new one. A
    page that is there keeps its `when:` line. A line the team forgot leaves that list: it is said again."""
    if rel == "memory.md":
        have = set(facts["memory"])
        new = [l for l in dict.fromkeys(rows) if l[2:] not in have]
        facts["memory"] = facts["memory"] + [l[2:] for l in new]
    else:
        here = teamfacts.rows_of(facts).get(rel, [])
        blocks, have = set(teamfacts.pieces_of(rel, here)), set(prov.norm(l) for l in here if l.strip())
        new = [l for p in teamfacts.pieces_of(rel, rows) for l in p if not (
            p in blocks and p[0].strip() if len(p) > 1 else prov.norm(p[0]) in have or here and is_when(p[0]))]
        text = "\n".join(here + new).rstrip("\n") + "\n"
        if [l for l in new if l.strip()] and len(text) > wiki.PAGE_CHARS:
            raise wiki.WikiError("the team's page %s would be %d characters, over its cap of %d: nothing was moved"
                                 % (rel[6:], len(text), wiki.PAGE_CHARS))
        teamfacts.set_page(facts, rel[6:], text.rstrip("\n").split("\n"))
    for l in rows:
        k = prov.key(rel, l)
        if prov.eligible(rel, l) and not facts["lines"].get(k):
            facts["lines"][k] = records.get(k) or prov.record(prov.norm(l), {"source": "extract", "evidence": "user"})
    back = set(tag_of(rel, l) for l in rows)
    facts["forgotten"] = [e for e in facts["forgotten"] if e["tag"] not in back]


def refused(facts, there, approved, env):
    """[(file, line or page name, why)] of what the gate of a sync would hold of `facts`."""
    _, held, names = teamgate.screen(dict(facts, lines={}, forgotten=[]), there, there, approved, env)
    return held + [(rel, rel[6:], why) for rel, why in names]


def approve(ident, tags):
    """Note that the user let the lines and names `tags` pass. For a caller that holds the records lock."""
    have = teamstate.approved_tags(ident)
    if set(tags) - have:
        core.write_json_atomic(teamstate.state_path(ident, "approved.json"), sorted(have | set(tags)))


def take_out(own, rows):
    """Take the lines `rows` ({file: lines}) out of the user's own notes `own`, as the team's wiki has them now; a page with
    nothing left goes to the archive. For a caller that holds the records lock."""
    def clean(piece):
        return tuple(prov.norm(wiki.CONTROL.sub("", l)) if len(piece) == 1 else wiki.CONTROL.sub("", l) for l in piece)

    def go():
        for rel, lines in sorted(rows.items()):
            gone = set(clean(p) for p in teamfacts.pieces_of(rel, lines) if p[0].strip() and not (rel != "memory.md" and is_when(p[0])))
            if rel == "memory.md":
                old = wiki._lines(own, "memory")
                new = [l for l in old if not (l.startswith("- ") and clean((l,)) in gone)]
                if new != old:
                    wiki._save_memory(own, "memory", old, new, "team", "moved to the team: %d" % (len(old) - len(new)))
                continue
            text = wiki.read_text(wiki.page_path(own, rel[6:]))
            if text is None:
                continue
            left = [l for p in teamfacts.pieces_of(rel, text.rstrip("\n").split("\n")) for l in p if clean(p) not in gone]
            if not any(l.strip() and not is_when(l) for l in left):
                wiki.archive(own, rel[6:], "moved to the team", "team")
            elif "\n".join(left) != text.rstrip("\n"):
                wiki.saved(own, rel[6:], "\n".join(left).rstrip("\n") + "\n", "team", "lines moved to the team", None)
    curator.tracked(own, None, go)


# ---------------------------------------------------------------- a new team

def first_facts(own, rows, approved, author, env):
    """(the team's first facts: `rows` of the facts `own` as teammates get them, {repository slug: checkout}, what the gate
    refuses of them)."""
    facts, roots = teamfacts.empty(), {}
    for rel, lines in rows.items():
        add(facts, rel, lines, own["lines"])
        if rel != "memory.md":  # its first line may be one that only repeats the approved name
            approved = approved | (set([tag_of(rel, lines[0])]) if lines[0] == wiki.default_when(rel[6:]) else set())
    facts, held, names = teamgate.screen(teamstate.outgoing(facts, teamfacts.empty(), author, roots), teamfacts.empty(), teamfacts.empty(),
                                          approved, env)
    roots = dict((s, root) for s, root in roots.items() if teamgate.slug_passes(s))
    return facts, roots, held + [(rel, rel[6:], why) for rel, why in names]


def push_first(remote, facts, note):
    """Make the facts branch hold `facts`, and return its commit. `note(commit)` is called before a push: a later run tells
    by it that the branch is this user's."""
    files, now = teamgate.blobs(facts), remote.facts_commit()
    for rel, data in files.items():
        if len(data) > teamfacts.MAX_FILE:
            raise teamgit.TeamError("%s would be over %d bytes for the team: nothing was sent" % (rel, teamfacts.MAX_FILE))
    if now:  # of a run that stopped
        there = remote.listing(now)
        if sorted(there) == sorted(files) and remote.contents([there[r][0] for r in sorted(there)]) == [files[r] for r in sorted(files)]:
            return now
    sent = remote.commit(files, now, False, teamstate.MESSAGE)
    note(sent)
    remote.push(sent, teamgit.BRANCH)
    return sent


def settle(name, ident, link, commit, facts, roots, approved):
    """Write this machine's copy of the new team's facts, level with `commit`, and link the identity last: stopped before
    that it is as it was. For a caller that holds the records lock."""
    folder = teamstate.state_path(ident, "wiki")
    teamstate.write_wiki(folder, facts)
    if roots:
        core.write_json_atomic(os.path.join(folder, prov.ROOTS_FILE), roots)
    approve(ident, approved)
    teamstate.write_base(ident, commit, facts)
    core.write_json_atomic(os.path.join(core.identity_wiki_path(name), core.TEAM_FILE), link)


# ---------------------------------------------------------------- sharing and restoring

class Refused(Exception):
    """A line that may not go: `rows` are the entries of `refused`, `secret` whether one is a secret."""

    def __init__(self, rows):
        Exception.__init__(self, "refused")
        self.rows, self.secret = rows, any(why == "secret" for _, _, why in rows)


def into_team(ident, rows, records, tags, env):
    """Write the lines `rows` ({file: lines}) into the team's wiki here, the user having named `tags`; the next sync sends
    them. Refused, with nothing written, when its gate would hold one. For a caller that holds the records lock."""
    folder = teamstate.state_path(ident, "wiki")
    base = (teamstate.read_base(ident) or {}).get("facts") or teamfacts.empty()
    facts = teamfacts.load(folder, base)
    ours = set((rel, prov.norm(l)) for rel, lines in rows.items() for l in lines) | set((rel, rel[6:]) for rel in rows)
    tags = set(tags) | set(tag_of(rel, ls[0]) for rel, ls in rows.items() if rel != "memory.md" and ls[0] == wiki.default_when(rel[6:]))
    for rel, lines in rows.items():
        add(facts, rel, lines, records)
    bad = [(rel, l, why) for rel, l, why in refused(facts, base, teamstate.approved_tags(ident) | tags, env)
           if (rel, prov.norm(l)) in ours or (rel, l) in ours]
    if bad:
        raise Refused(bad)
    approve(ident, tags)
    teamstate.write_wiki(folder, facts)


def unsent(ident):
    """({file: lines} of the team's wiki here that were never sent, as far as is known, how many lines were taken out here
    and not there)."""
    folder = teamstate.state_path(ident, "wiki")
    if not os.path.isdir(folder):
        return {}, 0
    base = teamstate.read_base(ident) or {"facts": teamfacts.empty()}
    now = teamfacts.load(folder, base["facts"])
    came = base.get("incoming")
    old = teamfacts.level(base["facts"], now, came["facts"]) if came else base["facts"]
    was, out = teamfacts.rows_of(old), {}
    for rel, rows in teamfacts.rows_of(now).items():
        new = teamfacts.lines_of(team.beyond(teamfacts.pieces_of(rel, rows), teamfacts.pieces_of(rel, was.get(rel, []))))
        if new:
            out[rel] = new
    return out, len(team.changes_between(old, now)[1])


def to_own(name, rows, facts):
    """Write the lines `rows` ({file: lines}) of the team's `facts` to the user's own notes, and return the (file, line) of
    those that no wiki takes."""
    own = core.identity_wiki_path(name)
    for rel, lines in sorted(rows.items()):
        page = facts["pages"].get(rel[6:], "").split("\n")[0]
        teamstate.to_own(own, rel, lines, page if is_when(page) and len(page) <= wiki.WHEN_CHARS else None, facts["lines"])
    have = set(prov.norm(l) for text in prov.texts(own).values() for l in text.splitlines())
    return [(rel, l) for rel, lines in rows.items() for l in lines if l.strip() and prov.norm(l) not in have
            and not (rel != "memory.md" and is_when(l))]


def team_record(ident, key, link):
    """The record that the team's history here has of a forgotten line, by its key, or None. Runs git."""
    try:
        return teamgit.Remote(teamstate.state_path(ident, "repo"), link["url"], None).record_of(key)
    except teamgit.TeamError:
        return None


# ---------------------------------------------------------------- folders

def drop_folder(path):
    """Delete the folder `path`; whether it is gone. First aside, so that nothing reads half of it. git makes its objects
    read-only, and Windows deletes no such file."""
    if not os.path.isdir(path):
        return True
    aside = "%s.gone-%s" % (path, os.urandom(3).hex())
    try:
        os.rename(path, aside)
    except OSError:  # Windows: a process has a file of it open
        aside = path
    for _ in range(10):
        for root, _, names in os.walk(aside) if os.name == "nt" else ():
            for n in names:
                try:
                    os.chmod(os.path.join(root, n), 0o600)
                except OSError:
                    pass
        shutil.rmtree(aside, ignore_errors=True)
        if not os.path.exists(aside):
            return True
        time.sleep(0.1)
    return False
