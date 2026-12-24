"""The journal: one to three lines per extraction of what a session did and left open, a file per identity and month."""
import hashlib
import io
import os
import re
import time

import core
import learnbase
from learnbase import BULLET, NL, SHARED


JOURNAL_LINE = 300  # characters of one journal line
JOURNAL_NONE = "_unbound"  # the journal folder of sessions bound to no identity


def journal_dir(ident=None):
    """The journal folder of the identity with id `ident` (None: of the sessions bound to no identity)."""
    return os.path.join(core.claudentity_home(), "journal", ident or JOURNAL_NONE)


def journal_days():
    try:
        return max(0, int(learnbase.settings().get("journal_days") or 0))
    except (TypeError, ValueError):
        return 0


TAG = re.compile(r"\s*\[f:([^\]\s]*)\]")
FACT_TAG = re.compile(r"^[0-9a-f]{8}$")


def journal_line(line, labels=None):
    """A journal line cut to JOURNAL_LINE characters, its tags kept at its end. With `labels` ({label: tag}, the
    extraction's own facts) a label becomes its fact's tag, and a tag that is neither a label nor 8 hex characters
    is dropped."""
    tags = []
    for x in TAG.findall(line):
        x = labels.get(x) if labels is not None and x in labels else x
        if x and (labels is None or FACT_TAG.match(x)) and x not in tags:
            tags.append(x)
    text = " ".join(TAG.sub(" ", line).split())[:JOURNAL_LINE]
    return text + "".join(" [f:%s]" % x for x in tags)


def line_tags(line):
    return set(TAG.findall(line))


def untagged(line):
    """A journal line as a session reads it: without its tags."""
    return TAG.sub("", line).rstrip()


def write_journal(ident, entry, now=None, labels=None):
    """The extraction's journal lines (what the session asked, did and left), under a heading with the local time,
    the session and the repository, at the end of `journal/<identity id>/<YYYY-MM>.md`. Not wiki: no session starts with it,
    `claudentity recall` finds it. A line keeps the tags of the facts it rests on (journal_line; `labels`: the
    extraction's own, {label: tag}). Text the wiki would refuse (an injection, a secret) is dropped; months older than
    `journals.journal_days` go. Returns the file written, or None."""
    lines = [l for l in entry.get("journal") or [] if isinstance(l, str) and l.strip()][:3]
    days = journal_days()
    if not lines or not days:
        return None
    body = NL.join("- " + journal_line(l, labels or {}) for l in lines)
    try:
        core.wiki.scan(NL.join(lines))  # before a line is cut: a piece of a secret has no form
    except core.wiki.WikiError as e:
        learnbase.note("journal of %s dropped: %s" % (entry.get("session"), learnbase.first_line(e)))
        return None
    now = time.time() if now is None else now
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    where = os.path.basename(str(meta.get("cwd") or "").replace("\\", "/").rstrip("/"))
    if where and meta.get("branch"):
        where += " (%s)" % meta["branch"]
    head = " · ".join(x for x in (time.strftime("%Y-%m-%d %H:%M", time.localtime(now)),
                                  "session %s" % str(entry.get("session") or "?")[:8], where) if x)
    folder = journal_dir(ident)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("%Y-%m", time.localtime(now)) + ".md")
    with io.open(path, "a", encoding="utf-8", newline="\n") as f:  # the heading is for people, `at` for recall
        f.write(u"## %s%s<!-- at: %s -->%s%s%s%s" % (head, NL, journal_stamp(now), NL, body, NL, NL))
    oldest = time.strftime("%Y-%m", time.localtime(now - days * 86400))
    for n in os.listdir(folder):
        if re.match(r"^\d{4}-\d{2}\.md$", n) and n[:7] < oldest:
            try:
                os.remove(os.path.join(folder, n))
            except OSError:
                pass
    return path


JOURNAL_AT = re.compile(r"^<!-- at: (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z) -->$")


def journal_stamp(now):
    """An entry's `at`: UTC to the millisecond, so two entries of one second still differ (undo finds its own)."""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".%03dZ" % (int(now * 1000) % 1000)


def journal_time(at):
    return learnbase.parse_stamp(re.sub(r"\.\d{3}Z$", "Z", at)) if at else None


def journal_entries(ident):
    """[(heading, text, time)] of the journal of the identity with id `ident` (None: the unbound sessions'), oldest
    first; time in seconds since the epoch from the entry's `<!-- at: ... -->` stamp (UTC), or None."""
    folder = journal_dir(ident)
    out = []
    try:
        names = sorted(n for n in os.listdir(folder) if re.match(r"^\d{4}-\d{2}\.md$", n))
    except OSError:
        return out
    for n in names:
        head, at, body = None, None, []
        for l in (core.wiki.read_text(os.path.join(folder, n)) or "").splitlines() + ["## "]:
            m = JOURNAL_AT.match(l.strip())
            if l.startswith("## "):
                if head and body:
                    out.append((head, NL.join(body), journal_time(at)))
                head, at, body = l[3:].strip(), None, []
            elif m:
                at = m.group(1)
            elif l.strip():
                body.append(l.strip())
    return out


def journal_folders(ident, everyone=False):
    """The journal folders forget reaches: the identity's (id `ident`), the shared and the unbound one, which
    `claudentity recall` reads too; `everyone` (a fact of the shared wiki, which every identity is shown): all."""
    root = os.path.dirname(journal_dir())
    if everyone:
        return sorted(os.path.join(root, n) for n in (os.listdir(root) if os.path.isdir(root) else [])
                      if os.path.isdir(os.path.join(root, n)))
    return sorted(set(journal_dir(x) for x in (ident, SHARED, None)))


def journal_files(ident, everyone=False):
    for folder in journal_folders(ident, everyone):
        try:
            names = sorted(n for n in os.listdir(folder) if re.match(r"^\d{4}-\d{2}\.md$", n))
        except OSError:
            continue
        for n in names:
            yield os.path.join(folder, n)


def journal_blocks(text):
    """The entries of a journal file's text: lists of lines, the first starting with `## ` (but text before one)."""
    blocks, cur = [], []
    for l in text.split(NL):
        if l.startswith("## ") and cur:
            blocks.append(cur)
            cur = []
        cur.append(l)
    blocks.append(cur)
    return blocks


def body_line(l):
    return bool(l.strip()) and not l.startswith("## ") and not JOURNAL_AT.match(l.strip())


def block_at(block):
    return next((JOURNAL_AT.match(l.strip()).group(1) for l in block if JOURNAL_AT.match(l.strip())), None)


def entry_ids(blocks):
    """(heading, at, n) of each entry: the n-th entry of a file with that heading and stamp, so two alike differ."""
    seen, out = {}, []
    for b in blocks:
        k = (b[0], block_at(b))
        out.append(k + (seen.get(k, 0),))
        seen[k] = seen.get(k, 0) + 1
    return out


def journal_ref(path, entry, line):
    """The ref `forget --journal` takes for a journal line: `j:` and 10 hex characters of its file, entry and text."""
    where = os.path.relpath(path, os.path.dirname(journal_dir())).replace("\\", "/")
    return "j:" + hashlib.sha1(("%s\n%s\n%s" % (where, "\n".join(map(str, entry)), line.strip())).encode("utf-8")).hexdigest()[:10]


def journal_fact(line):
    """A line as an untagged journal line is compared with a forgotten fact: its bullet and tags aside, spaces
    collapsed, case and a closing full stop ignored."""
    return " ".join(untagged(BULLET.sub("", line.strip())).split())[:JOURNAL_LINE].rstrip(".").lower()


def drop_journal_lines(ident, hit, everyone=False):
    """Take out the journal lines `hit(path, entry, line)` names (entry: entry_ids), and an entry left with no line,
    in the journals forget reaches (journal_folders). [{"path", "entry", "index", "line"}] of the lines taken, for
    undo."""
    taken = []
    for path in journal_files(ident, everyone):
        text = core.wiki.read_text(path)
        if not text:
            continue
        out, mine = [], []
        blocks = journal_blocks(text)
        for b, entry in zip(blocks, entry_ids(blocks)):
            gone = [i for i, l in enumerate(b) if body_line(l) and hit(path, entry, l)]
            mine += [{"path": path, "entry": list(entry), "index": i, "line": b[i]} for i in gone]
            keep = [l for i, l in enumerate(b) if i not in gone]
            if gone and not any(body_line(l) for l in keep):
                continue
            out.append(NL.join(keep))
        if mine:
            try:
                core.wiki._write(path, NL.join(out))
            except (IOError, OSError) as e:
                learnbase.note("journal %s not cleaned of the forgotten fact: %s" % (os.path.basename(path), e))
                continue
            taken += mine
    return taken


def restore_journal_lines(taken):
    """Put back journal lines drop_journal_lines took: each into its own entry (heading, stamp and place among alike
    ones) where it stood, or, when the entry went, the entry again at the end of its file."""
    for path in sorted(set(x["path"] for x in taken)):
        mine = sorted((x for x in taken if x["path"] == path), key=lambda x: x["index"])
        blocks = journal_blocks(core.wiki.read_text(path) or "")
        for x in mine:
            head, at, nth = x["entry"]
            alike = [b for b in blocks if b[0] == head and block_at(b) == at]
            b = alike[nth] if nth < len(alike) else None
            if b is None:
                b = [head] + (["<!-- at: %s -->" % at] if at else []) + [""]
                if blocks and blocks[-1] and blocks[-1][-1].strip():
                    blocks[-1].append("")
                blocks.append(b)
            b.insert(min(x["index"], len(b) - (1 if not b[-1].strip() else 0)), x["line"])
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            core.wiki._write(path, NL.join(NL.join(b) for b in blocks))
        except (IOError, OSError) as e:
            learnbase.note("undo: journal %s not put back: %s" % (os.path.basename(path), e))
