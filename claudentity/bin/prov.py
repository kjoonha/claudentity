"""Provenance and freshness of what claudentity learned. Each memory entry and page line the curator writes gets a
record in the wiki folder's `.meta.json` (`lines`): when and from which session, whether the user said it
or the agent saw it, the repository and the files it came from, and the symbols in them. Markdown stays
the source of truth: a line without a record behaves as it always did. A record's freshness is read from
the files it names, with no subprocess and no write (hooks only read).

A line's key is `<rel>#<sha1(rel + "\\n" + text)[:12]>`: `rel` is memory.md, rules.md, user.md or pages/<page>.md,
`text` the line without its bullet and with spaces collapsed."""
import difflib
import errno
import hashlib
import io
import os
import re

import wiki as W

BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+")
EVIDENCE = ("user", "observed", "unknown")
SOURCES = ("extract", "import", "seed")
MAX_FILE = 1000000  # bytes of a file claudentity anchors a line to
MAX_FILES = 5  # anchors per line
MAX_SYMBOLS = 8
MAX_TEXT = 400
REKEY_RATIO = 0.85  # a hand-reworded line this close to an orphaned record keeps that record


def fwd(path):
    return str(path).replace("\\", "/")


# ---------------------------------------------------------------- keys and lines

def norm(line):
    return " ".join(BULLET.sub("", line, 1).split())


def key(rel, line):
    return rel + "#" + hashlib.sha1((rel + "\n" + norm(line)).encode("utf-8")).hexdigest()[:12]


def key_tag(key):
    """The tag of the line with key `key`: the first 8 characters of its hash."""
    return str(key).split("#", 1)[-1][:8]


def fact_tag(rel, line):
    """The tag of line `line` of file `rel` (`memory.md`, `pages/x.md`). A journal line that rests on the fact ends with
    `[f:<tag>]`; forget follows it."""
    return key_tag(key(rel, line))


ENTRY_FILES = ("memory.md", "rules.md", "user.md")  # files of `- ` entries


def eligible(rel, line):
    """Whether a line of file `rel` gets a record (short steps of a page too; a memory or user entry is a `- ` line)."""
    s = line.strip()
    if not s or W.WHEN.match(s) or s.startswith(("```", "~~~", "#")) \
            or set(s) <= set("|-: \t"):
        return False
    return line.startswith("- ") if rel in ENTRY_FILES else True


def lines_of(rel, text):
    """{key: text} of the lines of a file that get a record, in order."""
    out = {}
    for l in (text or "").splitlines():
        if eligible(rel, l):
            out.setdefault(key(rel, l), norm(l)[:MAX_TEXT])
    return out


def rels(folder):
    return [r for r in ENTRY_FILES if os.path.isfile(os.path.join(folder, r))] + \
           ["pages/" + p for p in W.pages(folder)]


def texts(folder):
    """{rel: text} of the files whose lines get records."""
    return dict((r, W.read_text(os.path.join(folder, *r.split("/")))) for r in rels(folder))


# ---------------------------------------------------------------- git, without a subprocess

def _first(path):
    text = W.read_text(path)
    return text.strip() if text is not None else None


def git_info(cwd):
    """{"name", "root", "commit", "branch"} of the repository holding `cwd` (a worktree too), or None.
    Read from .git/HEAD, the loose ref and packed-refs; no remote (a URL may hold a token)."""
    try:
        d = os.path.abspath(str(cwd))
    except (TypeError, ValueError):
        return None
    while True:
        dot = os.path.join(d, ".git")
        if os.path.isdir(dot):
            gitdir = dot
            break
        if os.path.isfile(dot):
            ref = _first(dot) or ""
            if ref.startswith("gitdir:"):
                gitdir = os.path.normpath(os.path.join(d, ref[7:].strip()))
                break
            return None
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up
    common = gitdir
    link = _first(os.path.join(gitdir, "commondir"))
    if link:
        common = os.path.normpath(os.path.join(gitdir, link))
    head = _first(os.path.join(gitdir, "HEAD")) or ""
    branch = commit = None
    if head.startswith("ref:"):
        ref = head[4:].strip()
        branch = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        commit = _first(os.path.join(gitdir, *ref.split("/"))) or _first(os.path.join(common, *ref.split("/")))
        if not commit:
            for l in (W.read_text(os.path.join(common, "packed-refs")) or "").splitlines():
                parts = l.split()
                if len(parts) == 2 and parts[1] == ref and not l.startswith("#"):
                    commit = parts[0]
    elif re.match(r"^[0-9a-f]{7,64}$", head):
        commit = head
    main = os.path.dirname(common) if os.path.basename(common) == ".git" else d  # a worktree's main checkout
    return {"name": os.path.basename(d), "root": fwd(d), "commit": commit, "branch": branch,
            "main_root": fwd(main), "main_name": os.path.basename(main)}


# ---------------------------------------------------------------- anchors

PATHISH = re.compile(r"[^\s`'\"(),;<>\[\]{}|=]+")
MAKE = re.compile(r"\bmake\s+([A-Za-z0-9_.-]+)")
RUN = re.compile(r"\b(?:npm|pnpm|yarn)\s+run\s+([A-Za-z0-9_:.-]+)")
SYMBOLS = [re.compile(p) for p in (
    r"\b[A-Za-z_][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+\b",  # SHOP_ENV, calc_total
    r"\b[a-z]+(?:[A-Z][a-z0-9]+)+\b",  # calcTotal
    r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+\b",  # CalcTotal
    r"(?<![\w-])--[a-z][a-z0-9-]*",  # --offline
)]
ASSIGN = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})=")
CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\(\)")


def _inside(root, path):
    r, p = os.path.normcase(os.path.realpath(root)), os.path.normcase(os.path.realpath(path))
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def _content(path):
    try:
        if os.path.getsize(path) > MAX_FILE:
            return None
        with io.open(path, "rb") as f:
            return f.read()
    except (IOError, OSError):
        return None


def _sha(raw):
    return hashlib.sha1(raw.replace(b"\r\n", b"\n")).hexdigest()


def _has(symbol, body):
    if symbol.startswith("^"):  # a Makefile target: `check:` at a line's start
        return re.search(r"(?m)^" + re.escape(symbol[1:]), body) is not None
    return symbol in body


def code_tokens(text):
    out = []
    for pat in SYMBOLS:
        out += [(m.start(), m.group(0)) for m in pat.finditer(text)]
    for pat in (ASSIGN, CALL):
        out += [(m.start(), m.group(1)) for m in pat.finditer(text)]
    seen, tokens = set(), []
    for _, t in sorted(out):
        if t not in seen:
            seen.add(t)
            tokens.append(t)
    return tokens


def anchors(text, info):
    """[{"path", "size", "mtime", "sha1", "symbols"}]: the files of the repository that `text` is about.
    Candidates: paths in the text, a bare file name found among the paths the session touched, the
    model's own `files`, and the rules `make X` (Makefile, symbol `X:`), `npm|pnpm|yarn run X`
    (package.json, symbol "X"). Only files inside the repository root, up to 1 MB, never a secret's name."""
    repo = (info or {}).get("repo") or {}
    root = repo.get("root")
    if not root or not os.path.isdir(root):
        return []
    touched = [fwd(p) for p in (info.get("paths") or []) if isinstance(p, str)]
    cands = []  # (relative or absolute path, the rule's symbol or None)
    for tok in PATHISH.findall(text):
        tok = fwd(tok).strip(".,:;!?").lstrip("@")
        if "/" in tok or re.match(r"^[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,5}$", tok):
            cands.append((tok, None))
    for f in info.get("files") or []:
        if isinstance(f, str) and f.strip():
            cands.append((fwd(f.strip()), None))
    for m in MAKE.finditer(text):
        cands.append(("Makefile", "^" + m.group(1) + ":"))
    for m in RUN.finditer(text):
        cands.append(("package.json", '"%s"' % m.group(1)))
    found, order = {}, []
    for cand, rule in cands:
        path = None
        c = cand[2:] if cand.startswith("./") else cand
        if re.match(r"^(?:[A-Za-z]:)?/", c):
            if os.path.isfile(c) and _inside(root, c):
                path = c
        else:
            joined = os.path.join(root, *c.split("/"))
            if os.path.isfile(joined):
                path = joined
            elif rule is None and "/" not in c:  # a bare name: the session's own path to it
                path = next((p for p in touched if p.rsplit("/", 1)[-1] == c and os.path.isfile(p)
                             and _inside(root, p)), None)
            elif cand == "Makefile" and os.path.isfile(os.path.join(root, "GNUmakefile")):
                path = os.path.join(root, "GNUmakefile")
        if not path or not _inside(root, path):
            continue
        rel = fwd(os.path.relpath(os.path.realpath(path), os.path.realpath(root)))
        if rel.startswith("../") or rel.startswith(".git/") or re.search(W.SECRET, rel, re.I):
            continue
        if rel not in found:
            found[rel] = {"path": path, "rules": [], "named": False}
            order.append(rel)
        if rule:
            found[rel]["rules"].append(rule)
        else:
            found[rel]["named"] = True
    tokens = code_tokens(text)
    out = []
    for rel in order[:MAX_FILES]:
        raw = _content(found[rel]["path"])
        if raw is None:
            continue
        body = raw.decode("utf-8", "replace")
        symbols = [s for s in found[rel]["rules"] if _has(s, body)]
        if not symbols and not found[rel]["named"]:
            continue  # `make deploy` with no such target: nothing in the file to watch
        symbols += [t for t in tokens if t in body and t not in symbols]
        try:
            st = os.stat(found[rel]["path"])
        except OSError:
            continue
        out.append({"path": rel, "size": st.st_size, "mtime": st.st_mtime, "sha1": _sha(raw),
                    "symbols": symbols[:MAX_SYMBOLS]})
    return out


# ---------------------------------------------------------------- records

def _strs(value, count, size):
    return [v.strip()[:size] for v in value if isinstance(v, str) and v.strip()][:count] \
        if isinstance(value, list) else []


SECRETISH = re.compile(
    r"\b(?:bearer|authorization|token|password|passwd|api[_-]?key|secret)\b"
    r"|\b[A-Za-z0-9_.-]*(?:KEY|TOKEN|SECRET|PASSWORD|PASS|PWD|AUTH|CREDENTIAL)[A-Za-z0-9_]*\s*=\s*\S"
    r"|\b(?:ghp|gho|ghs|github_pat|xox[bap]|AKIA)[-_A-Za-z0-9]{8,}"
    r"|\bsk-[A-Za-z0-9]{16,}"
    r"|--?(?:password|passwd|token|secret|api-?key)\b"
    r"|\bmysql\w*\b.*\s-p\S"
    r"|\w+://[^\s/:@]+:[^\s/@]+@", re.I)


def is_secret(c):
    return bool(SECRETISH.search(c) or re.search(W.SECRET, c, re.I))


def shown_commands(rec):
    """A record's commands as they may be shown or exported: records from before the filter may hold secrets."""
    cmds = rec.get("commands") if isinstance(rec, dict) else None
    return [c for c in cmds if isinstance(c, str) and not is_secret(c)] if isinstance(cmds, list) else []


def _safe_commands(commands):
    """The commands that name no secret and read like no injection: a model supplied them, and a bundle may carry them."""
    out = []
    for c in commands:
        if is_secret(c):
            continue
        try:
            W.scan(c)
        except W.WikiError:
            continue
        out.append(c)
    return out


def _commands(value):
    """The first five safe commands of `value`, cut after they were checked."""
    return [c[:200] for c in _safe_commands(_strs(value, 50, 5000))][:5]


def record(text, info):
    """The record of a new line from `info`: source, session, evidence, cwd, repo, paths, files, commands."""
    info = info or {}
    source = info.get("source") if info.get("source") in SOURCES else "extract"
    rec = {"text": text[:MAX_TEXT], "source": source, "learned": info.get("learned") or W.stamp(),
           "evidence": info.get("evidence") if info.get("evidence") in EVIDENCE else "unknown"}
    if info.get("session"):
        rec["session"] = str(info["session"])[:80]
    if isinstance(info.get("said"), str) and len(info["said"]) == 20:
        rec["said"] = info["said"]
    if source == "import":
        rec["checked"] = False
    repo = info.get("repo") if isinstance(info.get("repo"), dict) else None
    if repo and repo.get("root") and source != "import":
        rec["repo"] = dict((k, repo.get(k)) for k in ("name", "root", "commit", "branch", "main_root", "main_name")
                           if k in ("name", "root", "commit", "branch") or repo.get(k))
        cwd = fwd(info.get("cwd") or "")
        root = fwd(repo["root"]).rstrip("/")
        if cwd and (cwd == root or cwd.lower().startswith(root.lower() + "/")):
            rec["cwd"] = cwd[len(root) + 1:] or "."
        if info.get("anchor", True):
            files = anchors(text, info)
            if files:
                rec["files"] = files
    commands = _commands(info.get("commands"))
    if commands:
        rec["commands"] = commands
    return rec


# ---------------------------------------------------------------- sync, prune, revert

def _sync(meta, rel, before, after, info):
    gone, new = lines_of(rel, before), lines_of(rel, after)
    removed, added = {}, []
    L = meta["lines"]
    old = [k for k in gone if k not in new]
    fresh = [k for k in new if k not in gone]
    for k in old:
        if k in L:
            removed[k] = L.pop(k)
    if info is not None:
        for k in fresh:
            if k in L:
                continue
            L[k] = record(new[k], info)
            if len(old) == 1 and len(fresh) == 1:
                L[k]["supersedes"] = old[0]
            added.append(k)
    return {"added": added, "removed": removed}


def sync(folder, rel, before, after, info=None):
    """Bring the records of `rel` in line with a change of its text: a line gone loses its record, a line
    that is new gets one from `info` (none when `info` is None). One line gone and one new in the same
    change: the new one `supersedes` the old key. Returns {"added": [keys], "removed": {key: record}}."""
    if before == after:
        return {"added": [], "removed": {}}
    out = []
    W.meta_update(folder, lambda m: out.append(_sync(m, rel, before, after, info)))
    return out[0]


def sync_all(folder, before, after, info=None):
    """`sync` for every file of `texts(folder)` whose text differs between `before` and `after`."""
    total = {"added": [], "removed": {}}
    for rel in sorted(set(before) | set(after)):
        if before.get(rel) != after.get(rel):
            r = sync(folder, rel, before.get(rel), after.get(rel), info)
            total["added"] += r["added"]
            total["removed"].update(r["removed"])
    return total


def _prune(meta, rel, text):
    """Drop the records of `rel` whose line is gone; a line reworded by hand (difflib >= 0.85) keeps its record under the
    new key, marked "edited"."""
    cur, L, pre, changed = lines_of(rel, text), meta["lines"], rel + "#", False
    orphans = sorted(k for k in L if k.startswith(pre) and k not in cur)
    free = [k for k in cur if k not in L]
    for k in orphans:
        rec = L.pop(k)
        changed = True
        best, top = None, 0.0
        for f in free:
            r = difflib.SequenceMatcher(None, str(rec.get("text", "")).lower(), cur[f].lower()).ratio()
            if r >= REKEY_RATIO and r > top:
                best, top = f, r
        if best:
            rec["text"], rec["edited"] = cur[best], True
            L[best] = rec
            free.remove(best)
    return changed


def prune_folder(folder):
    """Curator only: _prune for every file of the folder, and for the files it no longer has (an archived page)."""
    now = texts(folder)

    def go(meta):
        names = set(now) | set(k.split("#", 1)[0] for k in meta["lines"])
        for rel in sorted(names):
            _prune(meta, rel, now.get(rel))
    W.meta_update(folder, go)


def diff_lines(before, after):
    """({keys added or changed}, {key: record gone or changed}) between two `lines` dicts, for undo."""
    added = sorted(k for k in after if before.get(k) != after[k])
    removed = dict((k, before[k]) for k in before if after.get(k) != before[k])
    return added, removed


def revert(folder, added, removed):
    """Undo's half for the sidecar: delete the keys an extraction added, put back the records it removed."""
    def go(meta):
        for k in added:
            meta["lines"].pop(k, None)
        for k, rec in removed.items():
            if rec:  # a line may have had none
                meta["lines"][k] = rec
    W.meta_update(folder, go)


def lines(folder):
    """{line key: record} of the wiki `folder`. Of a team's wiki only the well-formed records of lines it holds now,
    cleaned (_team_record): every reader takes them from here."""
    recs = W.load_meta(folder)["lines"]
    if not W.is_team(folder) or not recs:
        return recs
    held = {}
    for rel, text in texts(folder).items():
        held.update(lines_of(rel, text))
    clean = dict((k, _team_record(recs[k], text)) for k, text in held.items() if k in recs)
    return dict((k, rec) for k, rec in clean.items() if rec is not None)


# what a team's record may say, and how long each may be
TEAM_FIELDS = {"source": 20, "evidence": 20, "learned": 40, "said": 40, "by": 80, "was": 80}
TEAM_REPO = {"slug": 200, "name": 80, "branch": 80, "commit": 80}
TEAM_PATH = 300
TEAM_SYMBOL = 100


def _plain(text):
    """`text` as one line, without control and invisible characters."""
    return W.INVISIBLE.sub("", W.CONTROL.sub("", " ".join(text.split()))).strip()


def _plain_fields(raw, sizes):
    """The string fields of `raw` that `sizes` names, cleaned; TypeError when one is no string. One that is longer than its
    size is left out, never cut: the rest of a secret has no form that the check before sharing knows. Only the name of
    who shares (`by`, not checked) is cut."""
    out = {}
    for name, size in sizes.items():
        value = raw.get(name)
        if value is None:
            continue
        if not isinstance(value, str):
            raise TypeError(name)
        value = _plain(value)
        if name == "by":
            value = value[:size]
        if len(value) <= size:
            out[name] = value
    return out


def _team_record(raw, text):
    """A teammate's record of the line `text` with only the fields a team record has, or None when its shape is wrong.
    A path or symbol that cleaning would change names nothing here: it is left out."""
    try:
        rec = dict(_plain_fields(raw, TEAM_FIELDS), text=text)
        if raw.get("repo") is not None:
            rec["repo"] = _plain_fields(raw["repo"], TEAM_REPO)
        found = raw.get("files")
        if found is None:
            return rec
        if not isinstance(found, list):
            return None
        rec["files"] = []
        for f in found[:MAX_FILES]:
            got = _plain_fields(f, {"path": TEAM_PATH, "sha1": 40})
            symbols = f.get("symbols") or []
            if not isinstance(symbols, list) or not all(isinstance(s, str) for s in symbols):
                return None
            if got.get("path") == f["path"]:
                got["symbols"] = [s for s in symbols[:MAX_SYMBOLS] if s and s == _plain(s) and len(s) <= TEAM_SYMBOL]
                rec["files"].append(got)
        return rec
    except (AttributeError, KeyError, TypeError):  # not the dicts and strings a record is made of
        return None


# ---------------------------------------------------------------- freshness

ROOTS_FILE = ".roots"  # in a team's wiki: {repository slug: its checkout on this machine}
OUTSIDE = re.compile(r"(?:^|/)\.\.(?:/|$)|^/|[\\:]")  # a path that may leave the checkout it is joined to


def slug_root(rec, folder, memo=None):
    """The checkout on this machine of the repository a record of the team's wiki `folder` names by its slug
    (the folder's .roots), or None; None for any other wiki."""
    slug = (rec.get("repo") or {}).get("slug") if W.is_team(folder) else None
    if not slug:
        return None
    memo = {} if memo is None else memo
    if ("roots", folder) not in memo:
        memo[("roots", folder)] = W._json_file(os.path.join(folder, ROOTS_FILE))[0] or {}
    root = memo[("roots", folder)].get(slug)
    return root if isinstance(root, str) and _is_dir(root, memo) else None


def _is_dir(path, memo):
    if ("dir", path) not in memo:
        memo[("dir", path)] = os.path.isdir(path)
    return memo[("dir", path)]


def resolve(rec, folder=None, memo=None):
    """The repository root the record's files are relative to on this machine. In a team's wiki: what
    slug_root says, never a path the record names. Else the recorded root when it exists, else the main checkout the
    worktree came from, else the git repository holding the wiki when its folder name is the recorded repo (or main checkout) name (a
    `wiki_path` inside the repository, cloned elsewhere), else None."""
    repo = rec.get("repo") or {}
    if memo is None:
        memo = {}
    if W.is_team(folder):
        return slug_root(rec, folder, memo)
    for root in (repo.get("root"), repo.get("main_root")):
        if root and _is_dir(root, memo):
            return root
    names = [n for n in (repo.get("name"), repo.get("main_name")) if n]
    if folder and names:
        if ("git", folder) not in memo:
            memo[("git", folder)] = git_info(folder)
        g = memo[("git", folder)]
        if g and (g["name"] in names or g.get("main_name") in names):
            return g["root"]
    return None


def check(rec, folder=None, memo=None):
    """{"status": fresh|changed|symbol_missing|gone|unknown, "path", "symbol"}: the worst file of the record.
    Imported records and records without files are unknown; so is a record whose repository is not here."""
    unknown = {"status": "unknown", "path": None, "symbol": None}
    files = rec.get("files")
    if rec.get("imported") or not files:
        return unknown
    if memo is None:
        memo = {}
    root = resolve(rec, folder, memo)
    if not root:
        return unknown
    worst = {"status": "fresh", "path": None, "symbol": None}
    unreadable = False
    rank = {"fresh": 0, "changed": 1, "symbol_missing": 2, "gone": 3}
    for f in files:
        if not isinstance(f, dict) or not isinstance(f.get("path"), str):
            continue
        if W.is_team(folder) and OUTSIDE.search(f["path"]):  # a teammate's machine wrote it
            unreadable = True
            continue
        path = os.path.join(root, *f["path"].split("/"))
        got = {"status": "fresh", "path": f["path"], "symbol": None}
        if ("stat", path) not in memo:  # records of one wiki share files: each is read once
            try:
                memo[("stat", path)] = os.stat(path)
            except OSError as e:
                memo[("stat", path)] = None if e.errno in (errno.ENOENT, errno.ENOTDIR) else False  # False: not readable
        st = memo[("stat", path)]
        if st is False:
            unreadable = True
            continue
        if st is None:
            got["status"] = "gone"
        else:
            if not (st.st_size == f.get("size") and st.st_mtime == f.get("mtime")):
                if ("raw", path) not in memo:
                    raw = _content(path)
                    memo[("raw", path)] = None if raw is None else (_sha(raw), raw.decode("utf-8", "replace"))
                if memo[("raw", path)] is None:  # over MAX_FILE or not readable: nothing to compare
                    unreadable = True
                    continue
                elif memo[("raw", path)][0] != f.get("sha1"):
                    body = memo[("raw", path)][1]
                    miss = next((s for s in f.get("symbols") or [] if not _has(s, body)), None)
                    if miss is not None:
                        got.update(status="symbol_missing", symbol=miss)
                    elif not f.get("symbols"):
                        got["status"] = "changed"
        if rank[got["status"]] > rank[worst["status"]]:
            worst = got
    if unreadable and worst["status"] == "fresh":
        return unknown
    return worst


def verify_first(folder):
    """[{"key", "rel", "text", "learned", "status", "path", "symbol"}] of the lines whose files changed
    since claudentity learned them. Read only."""
    out, memo = [], {}
    for k, rec in sorted(lines(folder).items()):
        if not isinstance(rec, dict):
            continue
        c = check(rec, folder, memo)
        if c["status"] not in ("fresh", "unknown"):
            out.append(dict(c, key=k, rel=k.split("#", 1)[0], text=rec.get("text", ""),
                            learned=rec.get("learned", "")))
    return out


def mark(item):
    """The words a snapshot puts after a line whose files changed: `[verify first: <what>]`."""
    day = (item.get("learned") or "")[:10]
    path = item.get("path") or "its file"
    if item["status"] == "gone":
        why = "%s is gone" % path
    elif item["status"] == "symbol_missing":
        why = "%s no longer holds %s" % (path, item.get("symbol"))
    else:
        why = "%s changed%s" % (path, " since " + day if day else "")
    return "[verify first: %s]" % why


# ---------------------------------------------------------------- export and import

def exported(rec):
    """A record as a bundle carries it: no machine paths, no session id, no commands (a model wrote them)."""
    out = dict((k, rec[k]) for k in ("source", "learned", "evidence") if k in rec)
    repo = rec.get("repo") if isinstance(rec.get("repo"), dict) else None
    if repo:
        out["repo"] = dict((k, repo.get(k)) for k in ("name", "commit", "branch"))
    files = [{"path": f["path"], "symbols": f.get("symbols") or []} for f in rec.get("files") or []
             if isinstance(f, dict) and isinstance(f.get("path"), str)]
    if files:
        out["files"] = files
    return out


def team_record(rec, by, slug):
    """A record as a teammate gets it: what a bundle carries (exported: no machine paths, no session id, no commands)
    and when it was said, `by` whom, the key of the line it replaced (`was`), the repository's `slug` and the files'
    hashes, so each checkout can tell whether they changed."""
    out = exported(rec)
    out.update((k, rec[k]) for k in ("said", "was") if rec.get(k))
    if not out.get("was") and rec.get("supersedes"):
        out["was"] = rec["supersedes"]
    if by:
        out["by"] = by
    if "repo" in out:
        out["repo"] = dict((k, v) for k, v in dict(out["repo"], slug=slug).items() if v)
    sums = dict((f["path"], f.get("sha1")) for f in rec.get("files") or [] if isinstance(f, dict) and isinstance(f.get("path"), str))
    for f in out.get("files") or []:
        if sums[f["path"]]:
            f["sha1"] = sums[f["path"]]
    return out


def imported(raw):
    """What a bundle's provenance says, as strings and short lists only; the rest is dropped, and what is too long (never
    cut: see _plain_fields)."""
    if not isinstance(raw, dict):
        return {}

    def short(value, size=80):
        return isinstance(value, str) and len(value) <= size

    out = dict((k, raw[k]) for k in ("source", "session", "learned") if short(raw.get(k)))
    if raw.get("evidence") in EVIDENCE:
        out["evidence"] = raw["evidence"]
    repo = raw.get("repo")
    if isinstance(repo, dict):
        out["repo"] = dict((k, repo[k]) for k in ("name", "commit", "branch") if short(repo.get(k)))
    files = [dict(path=f["path"], symbols=[s for s in _strs(f.get("symbols"), MAX_SYMBOLS, 1000) if short(s, 60)]) for f in
             (raw.get("files") if isinstance(raw.get("files"), list) else [])[:MAX_FILES]
             if isinstance(f, dict) and short(f.get("path"), 200)]
    if files:
        out["files"] = files
    commands = _commands(raw.get("commands"))
    if commands:
        out["commands"] = commands
    return out


def attach(folder, items):
    """Give the lines a bundle's provenance names the record of an import: `items` are
    [(rel, text, bundle's provenance dict)]. A line that has a record of its own is left alone; one the
    import just wrote (source import, nothing imported yet) gets what the bundle said. Returns how many."""
    n = [0]

    def go(meta):
        have = dict((r, W.read_text(os.path.join(folder, *r.split("/")))) for r in set(i[0] for i in items))
        for rel, text, raw in items:
            k = key(rel, text)
            if k not in lines_of(rel, have.get(rel)):
                continue
            rec = meta["lines"].get(k)
            if rec is not None and not (rec.get("source") == "import" and "imported" not in rec):
                continue
            rec = rec or record(norm(text), {"source": "import"})
            rec["imported"] = imported(raw)
            rec["checked"] = False
            if rec["imported"].get("evidence"):
                rec["evidence"] = rec["imported"]["evidence"]
            meta["lines"][k] = rec
            n[0] += 1
    W.meta_update(folder, go)
    return n[0]
