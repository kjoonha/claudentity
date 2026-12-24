"""The gate between the team's repository and this machine: what comes in is cleaned, and what may not go out is held."""
import json
import re

import core
import prov
import share
import teamfacts
import teamgit
import wiki


def readable(text):
    """Whether a session may be shown `text` somebody else wrote."""
    try:
        wiki.scan(text)
        return True
    except wiki.WikiError:
        return False


def visible(facts):
    """(`facts` as they may be shown here, {file: the numbers of its hidden pieces_of}). What wiki.scan refuses is hidden, a
    code block with such a line whole: it is not written here, and a push leaves it there (with_hidden)."""
    out, hidden = teamfacts.empty(), {}
    for rel, rows in teamfacts.rows_of(facts).items():
        pieces = teamfacts.pieces_of(rel, rows)
        bad = set(i for i, p in enumerate(pieces) if not all(readable(l) for l in p))
        left = teamfacts.lines_of(p for i, p in enumerate(pieces) if i not in bad)
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in left]
        elif readable("\n".join(left)):
            teamfacts.set_page(out, rel[6:], left)
        if rel != "memory.md" and rel[6:] not in out["pages"]:  # refused as a whole, or nothing else in it
            bad = set(range(len(pieces)))
        hidden[rel] = bad
    out["lines"] = dict((k, facts["lines"][k]) for k in teamfacts.keys_of(out) if k in facts["lines"] and
                        readable("\n".join(_strings(facts["lines"][k]))))
    out["forgotten"] = [_shown_entry(e) for e in facts["forgotten"]]
    return out, hidden


def _strings(value):
    """Every text in a record."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def _shown_entry(e):
    return dict(e, text=e["text"] if readable(e["text"]) else None, by=e["by"] if readable(e["by"]) else None)


def with_hidden(facts, theirs, hidden):
    """What to push for `facts`: with what visible hid of `theirs`."""
    out, rows, there = dict(facts, pages=dict(facts["pages"])), teamfacts.rows_of(facts), teamfacts.rows_of(theirs)
    for rel, bad in hidden.items():
        if not bad:
            continue
        full = teamfacts.lines_of(teamfacts.put_back(
            teamfacts.pieces_of(rel, rows.get(rel, [])), teamfacts.pieces_of(rel, there[rel]), bad))
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in full]
        else:
            out["pages"][rel[6:]] = "\n".join(full) + "\n"
    out["lines"] = dict((k, facts["lines"].get(k) or theirs["lines"][k]) for k in teamfacts.keys_of(out)
                        if k in facts["lines"] or k in theirs["lines"])
    full = dict((e["tag"], e) for e in theirs["forgotten"])
    out["forgotten"] = [full[e["tag"]] if e["tag"] in full and _shown_entry(full[e["tag"]]) == e else e
                        for e in facts["forgotten"]]
    return out


def fetch_facts(remote, base):
    """(the facts branch's facts, its pages that are not read: too large, too many, a name Windows cannot have). What is
    not read or broken there counts as unchanged: it is as in `base`, the facts of the last sync."""
    commit = remote.facts_commit()
    there = remote.listing(commit) if commit else {}
    listed = sorted(p for p in there if p.startswith("pages/") and p.count("/") == 1)
    names = [p[6:] for p in listed if teamfacts.page_name(p[6:]) and there[p][1] <= teamfacts.MAX_FILE][:teamfacts.MAX_PAGES]
    if "memory.md" in there and there["memory.md"][1] > teamfacts.MAX_FILE:
        raise teamgit.TeamError("the memory.md on the branch %s is over %d bytes: nothing was received or sent. Shorten it there"
                                % (teamgit.BRANCH, teamfacts.MAX_FILE))
    want = [p for p in ("memory.md", ".meta.json", "forgotten.json") if p in there and there[p][1] <= teamfacts.MAX_FILE]
    want += ["pages/" + n for n in names]
    texts = dict(zip(want, remote.contents([there[p][0] for p in want]))) if want else {}

    def read(rel):  # as files.read_text and wiki._read read it once it is here
        if rel in texts:
            text = texts[rel].decode("utf-8", "replace")
            return wiki.CONTROL.sub("", text[text.startswith(u"\ufeff"):].replace("\r\n", "\n").replace("\r", "\n"))
    facts = teamfacts.facts_in(read, names)
    lines = teamfacts.keys_of(facts)
    records = dict((k, teamfacts.clean_record(r, prov.norm(lines[k]))) for k, r in facts["lines"].items())
    now = wiki.stamp()  # nobody said, learned or forgot anything later: such a time would win for ever
    facts["lines"] = dict((k, dict((f, v) for f, v in r.items() if f not in ("said", "learned") or v <= now))
                          for k, r in records.items() if r is not None)
    unread = set(p[6:] for p in listed) - set(names)
    facts["pages"].update((n, base["pages"][n]) for n in unread if n in base["pages"])
    facts["lines"].update((k, r) for k, r in base["lines"].items() if teamfacts.rel_of(k)[6:] in unread)
    if facts["forgotten"] is None:
        facts["forgotten"] = base["forgotten"]
    first = dict((e["tag"], e["time"]) for e in base["forgotten"])  # the time it came: the same at every later sync
    facts["forgotten"] = [e if e["time"] <= now else dict(e, time=first.get(e["tag"], now)) for e in facts["forgotten"]]
    return facts, unread


def fetch_default(remote, link, cache):
    """{"soul": the description, "rules": [entry]} of the default branch's .claudentity/, only what is there: no soul or
    rules come from anywhere else. TeamError when its team.json says this claudentity must leave the team's data alone.
    `cache`: the file that keeps the texts of the commit read last, as each takes a git or two to read."""
    commit, folder = remote.default_commit(), teamgit.POINTER.split("/")[0]
    texts = core.user_json(cache)
    if commit is None:
        texts = {}
    elif texts.get("commit") != commit:
        got = remote.read_some(commit, ["%s/%s" % (folder, n) for n in ("team.json", "soul.md", "rules.md")])
        texts = dict((rel.split("/")[1], wiki.CONTROL.sub("", data.decode("utf-8-sig", "replace")))
                     for rel, data in got.items() if len(data) <= teamfacts.MAX_FILE)
        core.write_json_atomic(cache, dict(texts, commit=commit))
    data, out = teamfacts.parse_json(texts.get("team.json")), {}
    ours = isinstance(data, dict) and data.get("format") == teamgit.FORMAT and type(data.get("version")) is int
    if ours and data["version"] > teamfacts.VERSION:
        raise teamgit.TeamError("the team's data has a newer format (%d) than this claudentity knows: update claudentity. "
                                "Until then nothing is received or sent" % data["version"])
    if ours and data.get("id") != link["team"]:
        raise teamgit.TeamError("the repository belongs to another team now: nothing was received or sent")
    if ours and "public" in data:
        out["public"] = data["public"]
    if "soul.md" in texts:
        out["soul"] = " ".join(" ".join(l for l in texts["soul.md"].splitlines() if not l.startswith("#")).split())
    if "rules.md" in texts or ours:  # a team without a rules.md has no rules; without a team.json nothing is known
        out["rules"], size = [], 0
        for e in teamfacts.entries(texts.get("rules.md")):
            size += len(e) + 3
            if size <= wiki.RULES_CHARS and readable(e):
                out["rules"].append(e)
            else:
                core.log_feedback("team", "a rule of the team is left out here: refused by the check, or over the %d "
                                  "characters of rules a session is shown" % wiki.RULES_CHARS)
    return out


# ---------------------------------------------------------------- what goes out

def screen(facts, theirs, shown, approved, env):
    """(`facts` without what may not leave this machine, [(file, line, why)] of the lines taken out, [(file, why)] of the
    pages whose name may not go: all their lines stay). Checked is all that `theirs` (the remote's facts; `shown`: those
    visible here) does not hold, and each line and name passes or is `approved` by itself; a code block with a line that
    does not is taken out whole. What had replaced something of the team's leaves that in its place (_Replaced)."""
    out, held, names = dict(facts, pages=dict(facts["pages"])), [], []
    there, seen = teamfacts.rows_of(theirs), teamfacts.rows_of(shown)

    def refused(rel, line, text=None):
        """Why `line` (a page's name: `text` is what it says) may not go, or None."""
        got = share.check(line, env) if text is None else share.check_name(text, env)
        return got[0] if got and (got[0] == "secret" or prov.fact_tag(rel, line) not in approved) else None

    for rel, rows in teamfacts.rows_of(facts).items():
        old = there.get(rel, [])
        known = set(prov.norm(l) for l in old)
        added = [i for i, l in enumerate(rows) if l.strip() and prov.norm(l) not in known]
        why = dict((i, refused(rel, rows[i])) for i in added)
        if rel != "memory.md" and added:
            why = screen_page(rows, added, why)
            for first, last in share.logins("\n".join(rows)):  # a command over lines, of which none tells it alone
                why.update((i, "word") for i in range(first, last + 1) if i in why and not why[i] and first < last
                           and prov.fact_tag(rel, rows[i]) not in approved)
            name = None if rel in there else refused(rel, rel[6:], rel[6:-3])
            if name:
                names.append((rel, name))
                why = dict((i, why[i] or name) for i in added)
        if not any(why.values()):
            continue
        why = with_whole_blocks(rel, rows, why)
        left, i, replaced = [], 0, _Replaced(rel, seen.get(rel, []), rows)
        for piece in teamfacts.pieces_of(rel, rows):
            l, at, i = piece[0], i, i + len(piece)
            if not why.get(at):
                left += piece
                continue
            held += [(rel, x, why[at + n]) for n, x in enumerate(piece) if x.strip()]
            if at == 0 and rel != "memory.md" and wiki.WHEN.match(l.strip()):
                # the team's as it is shown here, never one that is hidden
                left += [o for o in seen.get(rel, [])[:1] if wiki.WHEN.match(o.strip())] or [wiki.default_when(rel[6:])]
                continue
            left += replaced.by(piece, [(facts["lines"].get(prov.key(rel, x)) or {}).get("was") for x in piece])
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in left]
        else:
            teamfacts.set_page(out, rel[6:], left)
    out["lines"] = {}
    for k in teamfacts.keys_of(out):
        rec = facts["lines"].get(k) or shown["lines"].get(k)
        if rec:
            out["lines"][k] = rec if rec == shown["lines"].get(k) else _screen_record(rec, env)
    entries = dict((e["tag"], e) for e in shown["forgotten"])
    out["forgotten"] = []
    for e in facts["forgotten"]:
        if e != entries.get(e["tag"]):
            rel = e["rel"] or ""
            if rel.startswith("pages/") and rel not in there and refused(rel, rel[6:], rel[6:-3]):
                e = dict(e, text=None, rel=None)
            got = share.check(e["text"], env)
            if got and (got[0] == "secret" or e["tag"] not in approved):
                e = dict(e, text=None)
        out["forgotten"].append(e)
    return out, held, names


def with_whole_blocks(rel, rows, why):
    """`why` ({number of a line of `rows`: why it stays, or None}) with all lines of a code block that holds a refused one:
    "secret" when one is, as the block is not kept without it."""
    out, at = dict(why), 0
    for piece in teamfacts.pieces_of(rel, rows):
        there = range(at, at + len(piece))
        at += len(piece)
        got = [why[i] for i in there if why.get(i)]
        if got and len(piece) > 1:
            out.update((i, "secret" if "secret" in got else why.get(i) or got[0]) for i in there)
    return out


class _Replaced(object):
    """What of the team's lines `seen` of file `rel` is not in mine, `rows`, as something of mine took its place."""

    def __init__(self, rel, seen, rows):
        self.pieces, self.have = teamfacts.pieces_of(rel, seen), set(teamfacts.pieces_of(rel, rows))
        self.of_key, self.of_line = {}, {}  # {a line's key: its piece's number}, {a line of code blocks: their numbers}
        for i, piece in enumerate(self.pieces):
            self.of_key.update((prov.key(rel, l), i) for l in piece if prov.eligible(rel, l))
            for l in set(teamfacts.content(piece)) if len(piece) > 1 else ():
                self.of_line.setdefault(l, []).append(i)

    def by(self, piece, was):
        """The lines that `piece` replaced, each piece given once: those with the keys `was`; else, for a code block, the
        block that shares the most lines with it."""
        hits = list(dict.fromkeys(self.of_key[k] for k in was if k in self.of_key))
        if not hits and len(piece) > 1:
            shared = {}
            for l in set(teamfacts.content(piece)):
                for i in self.of_line.get(l, ()):
                    if self.pieces[i] not in self.have:
                        shared[i] = shared.get(i, 0) + 1
            hits = [max(sorted(shared), key=shared.get)] if shared else []
        hits = [self.pieces[i] for i in hits if self.pieces[i] not in self.have]
        self.have.update(hits)
        return teamfacts.lines_of(hits)


def screen_page(rows, added, why):
    """`why` ({number of an added line: why it stays, or None}) with the secrets only a page's lines together show."""
    import transcripts
    starts, text = [], ""
    for i in added:
        starts.append((len(text), i))
        text += rows[i] + "\n"
    for block in transcripts.PEM_KEY.finditer(text):  # a key's inner lines have no form of their own
        why.update((i, "secret") for at, i in starts if at + len(rows[i]) > block.start() and at < block.end())
    rest = [i for i in added if not why[i]]
    old = set(range(len(rows))) - set(added)  # a command may have begun on a line the team has already
    if wiki.secret_problem("\n".join(rows[i] for i in rest)) or rest and old and wiki.secret_problem(
            "\n".join(rows[i] for i in sorted(old | set(rest)))) and not wiki.secret_problem("\n".join(rows[i] for i in sorted(old))):
        why.update((i, "secret") for i in rest)  # split over lines: which of them it is cannot be told
    return why


_HASH = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")  # of a commit or a file, whole: a shorter one may be a key
_SHAPES = {"source": re.compile("|".join(prov.SOURCES)), "evidence": re.compile("|".join(prov.EVIDENCE)),
           "learned": teamfacts.STAMP, "said": teamfacts.STAMP, "was": teamfacts.LINE_KEY}  # what these fields of a record may say


def slug_passes(slug):
    """Whether a repository's slug may stand in a record: one may be called `acme/token-service`, so words are no reason."""
    return len(slug) <= prov.TEAM_REPO["slug"] and not wiki.secret_problem(slug) and not share.KEY_NAME.search(slug)


def _screen_record(record, env):
    """`record` without the paths, symbols and names in it that fail the check, and without the fields that are not what
    claudentity writes there (`by` is who shares it: not checked)."""
    def ok(text):
        return not share.check_name(text, env)
    out = dict((k, v) for k, v in record.items() if k not in _SHAPES or _SHAPES[k].fullmatch(v))
    if "repo" in out:
        out["repo"] = dict((k, v) for k, v in out["repo"].items() if (
            _HASH.fullmatch(v) if k == "commit" else
            k == "slug" and slug_passes(v) or ok(v)))
    if "files" in out:
        out["files"] = [dict(((k, v) for k, v in x.items() if k != "sha1" or _HASH.fullmatch(v)),
                             symbols=[s for s in x.get("symbols") or [] if ok(s)]) for x in out["files"]
                        if ok(x["path"]) and not prov.OUTSIDE.search(x["path"])]
    return out


def blobs(facts):
    """{path: content} of the files of the facts branch."""
    def js(value):
        return json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    out = dict(("pages/" + n, text) for n, text in facts["pages"].items())
    out.update({"memory.md": "".join(teamfacts.bullet(e) + "\n" for e in facts["memory"]), "forgotten.json": js(facts["forgotten"]),
                ".meta.json": js({"version": teamfacts.VERSION, "lines": facts["lines"]})})
    return dict((p, text.encode("utf-8", "replace")) for p, text in out.items())
