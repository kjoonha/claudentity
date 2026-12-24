"""The facts of a team's wiki as data: read, written, and two sides merged. Nothing here touches the network or a lock."""
import json
import os
import re

import files
import prov
import wiki

# ---------------------------------------------------------------- reading and writing

# facts = {"memory": [entry], "pages": {name: text}, "lines": {line key: record}, "forgotten": [{"tag", "text", "rel",
# "time", "by"}]}: what the facts branch holds, and what is here of it
VERSION = 1  # of the team's format (team.json's `version`) this claudentity reads and writes
MAX_FILE = 1024 * 1024  # bytes of one file of the team that are read
MAX_PAGES = 200
DEVICE = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)\.md")  # Windows opens a device for these names, in any folder
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")  # wiki.stamp's
LINE_KEY = re.compile(r"(?:memory\.md|pages/[a-z0-9-]+\.md)#[0-9a-f]{12}")


def _empty():
    return {"memory": [], "pages": {}, "lines": {}, "forgotten": []}


def _page_name(name):
    return bool(wiki.PAGE.fullmatch(name)) and name not in wiki.TOP and not DEVICE.fullmatch(name)


def _bullet(entry):
    return "- " + entry


def _rows(facts):
    """{file: its lines} of facts."""
    out = {"memory.md": [_bullet(e) for e in facts["memory"]]}
    out.update(("pages/" + n, facts["pages"][n].rstrip("\n").split("\n")) for n in sorted(facts["pages"]))
    return out


def _keys(facts):
    """{key: line} of the lines of facts that get a record."""
    return dict((prov.key(rel, l), l) for rel, rows in _rows(facts).items() for l in rows if prov.eligible(rel, l))


def _rel(key):
    return key.split("#", 1)[0]


def _json(text):
    try:
        return json.loads(text or "")
    except (ValueError, RecursionError):
        return None


def _entries(text):
    return list(dict.fromkeys(" ".join(e.split()) for e in wiki.entries_of(text)))


def _forgotten(data):
    """The well-formed entries of a forgotten.json's value, one for each tag; None when it is no list."""
    if not isinstance(data, list):
        return None
    out = {}
    for e in data:
        try:
            got = prov._plain_fields(e, {"tag": 8, "text": 2000, "rel": 60, "time": 20, "by": 80})
        except (AttributeError, TypeError):
            continue
        rel = got.get("rel") or ""
        if re.fullmatch(r"[0-9a-f]{8}", got.get("tag") or "") and STAMP.fullmatch(got.get("time") or ""):
            out[got["tag"]] = {"tag": got["tag"], "text": got.get("text") or None,
                               "rel": rel if rel == "memory.md" or rel.startswith("pages/") and _page_name(rel[6:]) else None,
                               "time": got["time"], "by": got.get("by") or None}
    return list(out.values())


def _facts_in(read, names):
    """The facts in the files `read(rel)` gives (a text, None: no such file), with the pages `names`. `lines` holds the
    records as they stand there; `forgotten` is None when its file is missing or broken."""
    pages = dict((n, (read("pages/" + n) or "").strip("\n")) for n in names)
    facts = {"memory": _entries(read("memory.md")), "pages": dict((n, t + "\n") for n, t in pages.items() if t.strip()),
             "forgotten": _forgotten(_json(read("forgotten.json")))}
    meta = _json(read(".meta.json"))
    records = meta.get("lines") if isinstance(meta, dict) else None
    records = records if isinstance(records, dict) else {}
    facts["lines"] = dict((k, records[k]) for k in _keys(facts) if isinstance(records.get(k), dict))
    return facts


def load(folder, base=None):
    """The facts in the team's wiki `folder`. A file that is missing was not emptied by anybody (every sync writes them
    all): what it held is taken from `base`. One that cannot be read raises OSError, so it never counts as empty."""
    def read(rel):
        path = os.path.join(folder, *rel.split("/"))
        return wiki.CONTROL.sub("", files.read_text(path, errors="replace")) if os.path.exists(path) else None
    there = os.path.join(folder, "pages")
    facts = _facts_in(read, [n for n in sorted(os.listdir(there)) if _page_name(n)] if os.path.isdir(there) else [])
    base = base or _empty()
    if read("memory.md") is None:
        facts["memory"] = list(base["memory"])
    if not os.path.isdir(there):
        facts["pages"] = dict(base["pages"])
    if facts["forgotten"] is None:
        facts["forgotten"] = list(base["forgotten"])
    for k in _keys(facts):
        if k not in facts["lines"] and k in base["lines"]:
            facts["lines"][k] = base["lines"][k]
    return facts


# ---------------------------------------------------------------- merging

def _said(record):
    return str((record or {}).get("said") or (record or {}).get("learned") or "")


def _three(base, mine, theirs):
    """What is left of one value two sides may have changed, mine when both did; None is a value that is not there."""
    return theirs if mine == base else mine


def _merge_list(base, mine, theirs):
    was, have, there = set(base), set(mine), set(theirs)
    return [x for x in theirs if x in have or x not in was] + [x for x in mine if x not in was and x not in there]


# the line that starts a code block, and the one that ends it (of the same kind, as long or longer)
FENCE = re.compile(r"\s*(?:[-*+]\s+)?(`{3,}(?=[^`]*$)|~{3,})")
FENCE_END = re.compile(r"\s*(?:[-*+]\s+)?(`{3,}|~{3,})\s*$")


def _units(rows):
    """[(the blank lines before it, its lines)] of the units of a page's lines `rows`: a line, or a whole code block."""
    out, blank, block, mark = [], [], [], None
    for l in rows:
        if mark:
            block.append(l)
            end = FENCE_END.match(l)
            if end and end.group(1).startswith(mark):
                out.append((blank, tuple(block)))
                blank, mark = [], None
        elif not l.strip():
            blank.append(l)
        else:
            start = FENCE.match(l)
            if start:
                block, mark = [l], start.group(1)
            else:
                out.append((blank, (l,)))
                blank = []
    return out + [(blank, tuple(block))] if mark else out


def _pieces(rel, rows):
    """The lines `rows` of file `rel` as [(line,)], with each code block of a page in one piece, its lines together."""
    if rel == "memory.md":
        return [(l,) for l in rows]
    out, n = [], 0
    for blank, unit in _units(rows):
        out += [(l,) for l in blank] + [unit]
        n += len(blank) + len(unit)
    return out + [(l,) for l in rows[n:]]  # blank lines at its end


def _lines(pieces):
    return [l for piece in pieces for l in piece]


def _content(unit):
    """The lines of a unit that say something: not a code block's blank lines, nor the marks around it."""
    return [l for l in unit[1:] if l.strip() and not FENCE_END.match(l)] if FENCE.match(unit[0]) else list(unit)


class _Side(object):
    """One version of a page: {(unit, number): the blank lines before it}, in order, and the lines of content that
    stand there. The numbers tell copies of a unit apart: a copy that stands in `base` too has the same one there."""

    def __init__(self, rows, base=None):
        units = _units(rows)
        self.lines = set(l for _, unit in units for l in _content(unit))
        self.row = [unit for _, unit in units]
        numbers = _numbers(self.row, base.row if base else [])
        self.units = dict(((unit, n), blank) for (blank, unit), n in zip(units, numbers))


def _numbers(row, base):
    """The number of each unit of `row` among its copies: that of its copy in `base`, or one no unit there has. With as
    many copies on both sides they go by their order, else by what stands before and after them."""
    def numbered(units):
        seen, out = {}, []
        for u in units:
            out.append(seen.get(u, 0))
            seen[u] = out[-1] + 1
        return out, seen
    (out, here), (theirs, there) = numbered(row), numbered(base)
    open_here = [i for i, u in enumerate(row) if u in there and here[u] != there[u]]
    open_there = [i for i, u in enumerate(base) if u in here and here[u] != there[u]]
    for i in open_here:
        out[i] = None

    def around(units, i, before, after):
        return (units[i], units[i - 1] if before and i else None, units[i + 1] if after and i + 1 < len(units) else None)
    for how in ((True, True), (True, False), (False, True), (False, False)):
        places = {}
        for i in reversed(open_there):
            places.setdefault(around(base, i, *how), []).append(i)
        taken = set()
        for i in open_here:
            same = places.get(around(row, i, *how))
            if same:
                taken.add(same[-1])
                out[i] = theirs[same.pop()]
        open_here = [i for i in open_here if out[i] is None]
        open_there = [i for i in open_there if i not in taken]
    for i in open_here:  # more copies than the base has
        out[i] = there[row[i]]
        there[row[i]] += 1
    return out


def _merge_rows(base, mine, theirs):
    """(the merged lines of three versions of a page, the lines of mine it leaves out). Theirs without what I took out, and
    each thing I added after what it follows in mine; what both added at one place: theirs, then mine. Not by `git
    merge-file`: that takes a line I moved for a new one, and so brings back what they took out. Here a line counts as
    the same wherever it stands, and a code block is one thing: it stays, goes or is left out whole. A line of the base
    that one side took out does not come back with the other's changes, except in a block that is new in theirs: that one
    is on the branch already. Left out is what I put in place of a line that they changed or took out too, and a block of
    mine with a line they took out. The time it takes grows with the lines only: others choose how many they are."""
    if base == theirs or mine == theirs:
        return mine, []
    if base == mine:
        return theirs, []
    old = _Side(base)
    my, their = _Side(mine, old), _Side(theirs, old)
    order = list(old.units)
    place = dict((key, i) for i, key in enumerate(order))
    # theirs, without what I took out
    gone = old.lines - my.lines
    rows, kept = [], []  # kept: the units of theirs that stay
    for (unit, n), blank in their.units.items():
        key = unit, n
        if key in place:
            if key not in my.units:
                unit = None
            elif old.units[key] == blank:
                blank = my.units[key]
        elif len(unit) == 1 and unit[0] in gone:
            unit = None
        rows.append(blank + list(unit) if unit else [])
        kept.append(key)
    # where in theirs a thing goes that follows the base's line `i` in mine
    at = dict((key, j) for j, key in enumerate(kept))
    last, after = [0] * (len(kept) + 1), {}  # last[j]: the end of what they added from j on
    for j in range(len(kept), -1, -1):
        last[j] = last[j + 1] if j < len(kept) and kept[j] not in place else j

    def spot(i, near):  # near: the nearest line of the base up to there in mine that they still have
        j = at[order[near]] + 1 if near >= 0 else 0
        if near == i and i + 1 < len(order) and order[i + 1] not in at:
            return j  # what they have there stands for the base's next line, which comes after this
        return last[j]
    both, i = set(), -1  # the base's lines that I kept and after which both sides took one out
    for j, key in enumerate(order):
        if key in my.units:
            i = j
        elif key not in at:
            both.add(i)
    gone = old.lines - their.lines
    have, had, lost, i = set(u for u, _ in kept), set(u for u, _ in order), [], -1
    near = -1
    for (unit, n), blank in my.units.items():
        if (unit, n) in place:
            i = place[unit, n]
            near = i if (unit, n) in at else near
        elif unit in have:
            continue  # it says nothing new
        elif i in both or unit in had or any(l in gone for l in _content(unit)):
            lost += [l for l in unit if l.strip()]
        else:
            have.add(unit)
            after.setdefault(spot(i, near), []).extend(blank + list(unit))
    out = []
    for j in range(len(rows) + 1):
        out += after.get(j, []) + (rows[j] if j < len(rows) else [])
    return out, lost


def _merge_page(base, mine, theirs):
    """(the page's text or None, the lines of mine it leaves out)."""
    if mine == theirs or mine == base:
        return theirs, []
    if theirs == base:
        return mine, []
    (was, old), (head, rows), (their, there) = (_head(t) for t in (base, mine, theirs))
    if not theirs:  # they took the page out: what I changed in it is left out
        known = set(unit for _, unit in _units(old))
        new = [l for _, unit in _units(rows) if unit not in known for l in unit if l.strip()]
        return None, ([head] if head and head != was else []) + new
    head = head if mine else was  # a page I took out: what they added since stays
    lost = [head] if head and head not in (was, their) and their != was else []
    rows, left_out = _merge_rows(old, rows, there)
    head = [h for h in [_three(was, head, their) if not lost else their] if h]
    return "\n".join(head + rows) + "\n" if any(l.strip() for l in rows) else None, lost + left_out


def _head(text):
    """(the `when:` line of a page, its other lines)."""
    rows = text.rstrip("\n").split("\n") if text else []
    return (rows[0], rows[1:]) if rows and wiki.WHEN.match(rows[0].strip()) else (None, rows)


def _loose(facts):
    """_keys of the lines that stand outside code blocks."""
    return dict((prov.key(rel, p[0]), p[0]) for rel, rows in _rows(facts).items() for p in _pieces(rel, rows)
                if len(p) == 1 and prov.eligible(rel, p[0]))


def _without(facts, rel, drop):
    """Take the lines of file `rel` whose key is in `drop` out of facts, none out of a code block; a page left without
    content goes."""
    if rel == "memory.md":
        facts["memory"] = [e for e in facts["memory"] if prov.key(rel, _bullet(e)) not in drop]
    elif rel[6:] in facts["pages"]:
        pieces = _pieces(rel, _rows(facts)[rel])
        _set_page(facts, rel[6:], _lines(p for p in pieces if len(p) > 1 or prov.key(rel, p[0]) not in drop))


def _set_page(facts, name, rows):
    if [l for l in rows if l.strip() and not wiki.WHEN.match(l.strip())]:
        facts["pages"][name] = "\n".join(rows) + "\n"
    else:
        facts["pages"].pop(name, None)


def _whose(facts, k):
    """What tells one person's learning of the line with key `k` from another's."""
    rec = facts["lines"].get(k) or {}
    return rec.get("by"), rec.get("said"), rec.get("learned")


def _learned_there(base, mine, theirs):
    """`mine` with the lines taken out here (by an undo, say) that somebody else has learned too since `base`: their
    record took the place of the one that was there. Not one that a line here replaced; a forgotten one goes again in
    merge, unless it was said after that."""
    old, now, replaced = _keys(base), _keys(mine), set(rec.get("was") for rec in mine["lines"].values())
    back = set(k for k in _keys(theirs) if k in old and k not in now and k not in replaced
               and theirs["lines"].get(k) and _whose(theirs, k) != _whose(base, k))
    if not back:
        return mine
    out, have = dict(mine, pages=dict(mine["pages"])), _rows(mine)
    for rel, rows in _rows(theirs).items():
        there, here = _pieces(rel, rows), _pieces(rel, have.get(rel, []))
        inside = set(l for p in here if len(p) > 1 for l in _content(p))
        numbers = set(i for i, p in enumerate(there) if _key_set(rel, p) & back
                      and not (len(p) > 1 and inside & set(_content(p))))  # a block that was changed here is not gone
        if not numbers:
            continue
        if not here and wiki.WHEN.match(there[0][0].strip()):
            numbers.add(0)
        rows = _lines(_put_back(here, there, numbers))
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in rows]
        else:
            _set_page(out, rel[6:], rows)
    return out


def merge(base, mine, theirs):
    """(the facts both sides' changes since `base` make, [(page, [my changes of lines that they changed too])]). Pure: it
    reads and changes nothing but its arguments' copies."""
    out, lost = _empty(), []
    mine = _learned_there(base, mine, theirs)
    out["memory"] = _merge_list(base["memory"], mine["memory"], theirs["memory"])
    for name in sorted(set(mine["pages"]) | set(theirs["pages"])):
        text, left_out = _merge_page(*(side["pages"].get(name) for side in (base, mine, theirs)))
        if text is not None:
            out["pages"][name] = text
        if left_out:
            lost.append((name, left_out))

    def record(k):
        """A record is no change of its own: one side's is kept when the other has none. The side that left it as it
        was gives way: two members whose own records of one line differ would else push them in turn for ever."""
        old, my, their = (side["lines"].get(k) for side in (base, mine, theirs))
        return _three(old, my, their) if my and their else my or their

    # one line reworded on both sides: the wording said later
    new = {}
    for side, other in ((mine, theirs), (theirs, mine)):
        known = set(base["memory"]) | set(other["memory"])
        for e in side["memory"]:
            was = (side["lines"].get(prov.key("memory.md", _bullet(e))) or {}).get("was")
            if was and e not in known:
                new.setdefault(was, {}).setdefault(side is mine, []).append(prov.key("memory.md", _bullet(e)))
    drop = set()
    for both in new.values():
        if len(both) == 2:
            when = dict((k, max(_said(record(x)) for x in both[k])) for k in both)
            drop.update(both[when[True] <= when[False]])
    _without(out, "memory.md", drop)

    tags = [dict((e["tag"], e) for e in side["forgotten"]) for side in (base, mine, theirs)]
    for tag in _merge_list(*(list(t) for t in tags)):
        old, my, their = (t.get(tag) for t in tags)
        both = my and their and my != old and their != old
        out["forgotten"].append(max((their, my), key=lambda e: e["time"]) if both else _three(old, my, their) if my and their
                                else my or their)
    # a forgotten line that is there again: the later of the two, what was said or the forgetting
    if out["forgotten"]:
        when, again, drop = dict((e["tag"], e["time"]) for e in out["forgotten"]), set(), {}
        for k in _loose(out):  # a code block stays whole, whatever was forgotten of it
            tag = prov.key_tag(k)
            if tag in when and _said(record(k)) > when[tag]:
                again.add(tag)
            elif tag in when:
                drop.setdefault(_rel(k), set()).add(k)
        for rel, keys in drop.items():
            _without(out, rel, keys)
        out["forgotten"] = [e for e in out["forgotten"] if e["tag"] not in again]
        newest = sorted((e["time"] for e in out["forgotten"]), reverse=True)[:KEEP_FORGOTTEN]
        out["forgotten"] = [e for e in out["forgotten"] if e["time"] >= newest[-1]] if newest else []
    out["lines"] = dict((k, record(k)) for k in _keys(out) if record(k))
    return out, lost


def _level(base, here, came):
    """The facts the wiki `here` is level with when nobody knows how far `came` got: the team's facts that a sync was
    writing here when it stopped, or those of a push without an answer. `base`: what it was level with before. What two of
    the three hold: so nothing that came counts as added here, and nothing that was not written yet as taken out here."""
    out, old, now, new = _empty(), _rows(base), _rows(here), _rows(came)
    for rel in sorted(set(old) | set(new)):
        was, have, there = (side.get(rel, []) for side in (old, now, new))
        in_was, in_have, in_there = set(was), set(have), set(there)
        news = in_there - in_was
        if news and not news & in_have:  # a file is written whole: this one was not yet
            rows = was
        else:
            rows = _put_back([l for l in there if l in in_was or l in in_have], was,
                             set(i for i, l in enumerate(was) if l in in_have and l not in in_there))
        if rel == "memory.md":
            out["memory"] = [l[2:] for l in rows]
        else:
            _set_page(out, rel[6:], rows)

    def pick(was, have, there):  # a record or an entry that all may have: came's once it is written
        return there if there and (not was or have == there) else was or there
    for k, line in _keys(out).items():
        rec = here["lines"].get(k)
        rec = pick(base["lines"].get(k), rec and _clean_record(rec, prov.norm(line)), came["lines"].get(k))
        if rec:
            out["lines"][k] = rec
    tags = [dict((e["tag"], e) for e in side["forgotten"]) for side in (base, here, came)]
    out["forgotten"] = [pick(*(t.get(tag) for t in tags)) for tag in dict.fromkeys(list(tags[0]) + list(tags[2]))
                        if sum(tag in t for t in tags) > 1]
    return out


KEEP_FORGOTTEN = 200  # forgotten facts a team keeps (more only when they were forgotten in one second)


def _clean_record(record, text):
    got = prov._team_record(record, text)
    if got is not None:
        del got["text"]  # the line says it
    return got


def _put_back(rows, theirs, numbers):
    """`rows` (lines, or _pieces) with those of `theirs` numbered `numbers`, each after the one it follows there. In one
    pass: others choose how long these are."""
    places, at, after = {}, 0, {}
    for i in range(len(rows) - 1, -1, -1):
        places.setdefault(rows[i], []).append(i)  # the next place is the last of its list
    have = set(rows)
    for i, l in enumerate(theirs):
        if i in numbers:
            if l not in have:
                after.setdefault(at, []).append(l)
            continue
        left = places.get(l, [])
        while left and left[-1] < at:
            left.pop()
        if left:
            at = left.pop() + 1
    out = []
    for i in range(len(rows) + 1):
        out += after.get(i, []) + rows[i:i + 1]
    return out


def pieces(rel, text):
    """The _pieces of the text of file `rel` (None: no file)."""
    return _pieces(rel, text.rstrip("\n").split("\n")) if text else []


def _key_set(rel, piece):
    return set(prov.key(rel, l) for l in piece if prov.eligible(rel, l))
