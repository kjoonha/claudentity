"""The learning: `claudentity learn extract` reads what a session did and asks a small model what
is worth keeping; `claudentity learn apply` (the curator) is the only writer of the wiki from it."""
import calendar
import datetime
import difflib
import hashlib
import io
import json
import locale
import os
import re
import subprocess
import sys
import time

import basic
import core
import files
import prov
import recall

OPENED_CHARS = 12000  # of the pages the session opened that one extraction shows
OPENED_TOOLS = ("Read", "Bash", "PowerShell")
EXTRACT_WIKI_CHARS = 24000  # memory.md plus every page: under it the extractor sees all pages whole
NEIGHBOUR_LINES = 40  # over it: the page lines that best fit the session, at most this many ...
NEIGHBOUR_CHARS = 8000  # ... and this many characters
CAP_CHARS = 60000  # of the condensed transcript one extraction reads; the newest part stays
LINE_CHARS = 2000  # of one text of the transcript
NL = chr(10)
TIMEOUT = 300  # seconds the model call may take
CLAUDE_WAIT = 60  # seconds an extraction waits for a claude that is not there: Claude Code's update takes it away for some
CLAUDE_POLL = 2  # seconds between two looks for it
STUCK_AFTER = 300  # seconds claude must stay missing, from one extraction to a later one, before the user is told
MATCH_RATIO = 0.6  # a new identity's soul line this close to an existing identity's is that identity
# model: the extractor's; every_kb: transcript growth before the Stop hook extracts mid-session; first_kb: the
# same for a session's first extraction (so its first facts show while it runs); min_chars: a condensed session
# shorter than this asks no model (an empty or one-line session); daily_usd: no extraction once today's calls
# cost this much (0, the default: no cap); enabled: false pauses learning; exclude: folders whose sessions are never read
# journal_days: how long the journal (a few lines per extraction of what the session did) keeps a month's file (0: no journal)
LEARN_DEFAULTS = {"model": "sonnet", "every_kb": 200, "first_kb": 50, "min_chars": 150, "daily_usd": 0,
                  "enabled": True, "exclude": [], "journal_days": 90}


def learn_dir():
    return os.path.join(core.claudentity_home(), "learn")


def queue_dir():
    return os.path.join(learn_dir(), "queue")


def exclude_list(value):
    """`learn.exclude` as a list: a hand-written single path ("exclude": "/path") is a list of one."""
    return [value] if isinstance(value, str) else value if isinstance(value, list) else []


def settings():
    """LEARN_DEFAULTS with config.json's `learn` laid over them (a `learn` that is no object is ignored), its
    `exclude` a list."""
    own = core.load_config().get("learn")
    out = dict(LEARN_DEFAULTS, **(own if isinstance(own, dict) else {}))
    out["exclude"] = exclude_list(out.get("exclude"))
    return out


def excluded(cwd, cfg=None):
    """The `learn.exclude` entry the folder `cwd` is in (or under), or None."""
    if not isinstance(cwd, str) or not cwd.strip():
        return None
    folder_key = basic.folder_key
    here = folder_key(cwd)
    for top in exclude_list((cfg or settings()).get("exclude")):
        if isinstance(top, str) and top.strip() and core.under(here, folder_key(top)):
            return top
    return None


def learning_off(cwd):
    """Why a session in folder `cwd` learns nothing, or None: learning is paused, or the folder is excluded."""
    cfg = settings()
    if cfg.get("enabled") is False:
        return "learning is paused (learn.enabled is false)"
    top = excluded(cwd, cfg)
    return "the folder is excluded (learn.exclude: %s)" % top if top else None


def over_budget():
    """Today's extraction cost when it reached `learn.daily_usd`, else None."""
    try:
        cap = float(settings().get("daily_usd") or 0)
    except (TypeError, ValueError):
        cap = 0
    spent = cost_today()
    return spent if cap > 0 and spent >= cap else None


def note(text):
    """A line in learn/curator.log: what the curator dropped or could not do. One that cannot be written stops nothing."""
    try:
        os.makedirs(learn_dir(), exist_ok=True)
        with io.open(os.path.join(learn_dir(), "curator.log"), "a", encoding="utf-8", newline="\n") as f:
            f.write(u"%s %s\n" % (core.wiki.stamp(), " ".join(str(text).split())))
    except (OSError, ValueError):  # ValueError: half of a surrogate pair, which no file takes
        pass


def aside(what, fn, *args):
    """`fn(*args)`, a step that only tidies a list or words a note: its failure is logged and gives None, so that what
    has to follow a change of a wiki (its undo record, the forgotten list, the journal) always does."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001 - whatever it is, the change is made
        note("%s failed: %s: %s" % (what, type(e).__name__, e))
        return None


# ---------------------------------------------------------------- the transcript

def first_line(text, limit=200):
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()[:limit]
    return ""


def block_text(content):
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content if isinstance(b, dict))
    return str(content or "")


# what the user wrapped in <private>...</private> never reaches the extractor (an unclosed tag hides the rest)
PRIVATE = re.compile(r"<private>(.*?)(?:</private>|\Z)", re.S | re.I)
PEM_KEY = core.wiki.PEM_KEY
PRIVATE_MIN = 3  # a wrapped text shorter than this is not looked for elsewhere: it would blank common words


def unshared(text):
    """`text` with its <private> parts and the secret values claudentity knows (tokens, keys, passwords) blanked out."""
    return core.wiki.blanked(PRIVATE.sub("[private]", str(text or "")))


# a note an agent writes for its future self (Claude Code's auto memory, a memory/ folder): its text is kept
NOTE_PATH = re.compile(r"(^|[\\/])(memory|memories)[\\/]|(^|[\\/])MEMORY\.md$", re.I)
NOTE_CHARS = 1500


def tool_line(block):
    args = block.get("input") if isinstance(block.get("input"), dict) else {}
    for key in ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt"):
        if args.get(key):
            line = "tool: %s %s" % (block.get("name", "?"), first_line(unshared(args[key])))
            note_text = args.get("content") or args.get("new_string")
            if key == "file_path" and isinstance(note_text, str) and NOTE_PATH.search(str(args[key])):
                line += " -> " + " ".join(unshared(note_text).split())[:NOTE_CHARS]
            return line
    return "tool: %s" % block.get("name", "?")


TOOL_PATHS = ("file_path", "path", "notebook_path")
META_PATHS = 200  # tool paths one extraction's meta keeps


def transcript_meta(raw_lines):
    """{"cwd", "branch", "paths", "said", "began"} of a transcript: the last working folder and git branch it names, the
    paths of the files its tool calls touched (oldest first, each once), and when its newest message was written
    (a wiki stamp: what it says was said then, however late claudentity reads it) and its oldest."""
    cwd = branch = said = began = None
    paths = []
    for raw in raw_lines:
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        if isinstance(rec.get("cwd"), str) and rec["cwd"]:
            cwd = rec["cwd"]
        if isinstance(rec.get("gitBranch"), str) and rec["gitBranch"]:
            branch = rec["gitBranch"]
        when = said_stamp(rec.get("timestamp"))
        if when and (said is None or when > said):
            said = when
        if when and rec.get("type") in ("user", "assistant") and not rec.get("isMeta") and (began is None or when < began):
            began = when
        msg = rec.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        for b in content if isinstance(content, list) else []:
            args = b.get("input") if isinstance(b, dict) and b.get("type") == "tool_use" else None
            for k in TOOL_PATHS if isinstance(args, dict) else ():
                v = args.get(k)
                if isinstance(v, str) and v and v not in paths:
                    paths.append(v)
    out = {"cwd": cwd, "branch": branch, "paths": paths[-META_PATHS:]}
    if said:
        out["said"] = said
    if began:
        out["began"] = began
    return out


def transcript_folders(raw_lines):
    """Every working folder a transcript names, each once."""
    out = []
    for raw in raw_lines:
        try:
            cwd = json.loads(raw).get("cwd")
        except (ValueError, AttributeError):
            continue
        if isinstance(cwd, str) and cwd and cwd not in out:
            out.append(cwd)
    return out


def said_stamp(value):
    """A transcript's ISO timestamp ("2026-07-10T12:00:00.000Z") as a wiki stamp, or None."""
    text = str(value or "")
    if len(text) < 19 or text[4] != "-" or text[10] != "T":
        return None
    return text[:19] + "Z" if parse_stamp(text[:19] + "Z") is not None else None


def private_spans(raw_lines):
    """The texts the user wrapped in <private>...</private> in these JSONL lines."""
    spans = set()
    for raw in raw_lines:
        if "<private>" not in raw.lower():
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        msg = rec.get("message") if isinstance(rec, dict) and rec.get("type") == "user" else None
        content = msg.get("content") if isinstance(msg, dict) else None
        for b in [{"type": "text", "text": content}] if isinstance(content, str) else (content or []):
            if isinstance(b, dict) and b.get("type") == "text":
                spans.update(m.strip() for m in PRIVATE.findall(str(b.get("text") or "")) if len(m.strip()) >= PRIVATE_MIN)
    return spans


SHELLS = ("sh", "bash", "zsh", "dash", "py", "python", "python3")  # run a script: the program is the first word after
OPTIONS_WITH_A_VALUE = ("-X", "-W", "-o")  # options: python -X utf8, -W ignore; sh -o pipefail


def command_parts(command):
    """[(separator before it, part)] of a shell command split at the `&&`, `||`, `;` and line ends outside quotes."""
    parts, sep, cur, quote, i = [], "", "", None, 0
    while i < len(command):
        c = command[i]
        if quote:
            quote = None if c == quote else quote
        elif c in "'\"":
            quote = c
        elif command.startswith(("&&", "||"), i) or c in ";\n":
            parts.append((sep, cur))
            sep = command[i:i + (1 if c in ";\n" else 2)]
            cur, i = "", i + len(sep)
            continue
        cur += c
        i += 1
    return parts + [(sep, cur)]


def runs_claudentity(part):
    """Whether one simple command runs claudentity: `claudentity ...`, `./claudentity ...`, `<path>/bin/claudentity`,
    or a shell or python running `.../claudentity` or `.../claudentity.py` after its options (`py -3`, `python -X utf8
    -u`; PowerShell's `&` first is allowed).
    Reading the files (`cat .../claudentity.py`) is not running them."""
    import shlex
    flat = part.replace("\\", "/")
    try:
        words = shlex.split(flat)
    except ValueError:
        words = flat.split()
    words = [w for w in words if w != "&" and not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w)]

    def name(word):
        return word.rstrip("/").rsplit("/", 1)[-1].lower()
    if not words:
        return False
    program = re.sub(r"\.exe$", "", name(words[0]))
    if program == "claudentity":
        return True
    if not (program in SHELLS or re.match(r"^python3(\.\d+)?$", program)):
        return False
    rest = words[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in OPTIONS_WITH_A_VALUE else rest[1:]
    return bool(rest) and name(rest[0]) in ("claudentity", "claudentity.py")


def without_claudentity(command):
    """`command` without its parts that run claudentity (forget, undo, rules, be, ...), so the extractor never reads a
    fact back from the command that forgot it; None when nothing else is left."""
    kept = [(sep, part.strip()) for sep, part in command_parts(command) if part.strip() and not runs_claudentity(part)]
    if not kept:
        return None
    return "".join([kept[0][1]] + [("; " if sep in ";\n" else " %s " % sep) + part for sep, part in kept[1:]])


def condense(raw_lines, hidden=()):
    """The transcript's JSONL lines as short text: user and assistant text, one line per tool
    call (with the first line of its error), no tool output, and nothing of the commands that run claudentity itself
    (without_claudentity: a call that only runs it is left out with its error). What the user wrapped in <private> is blanked wherever it comes back (the assistant repeating
    it, a command quoting it), as is every text in `hidden` (the private texts of the transcript's earlier part)."""
    spans = sorted(set(hidden) | private_spans(raw_lines), key=len, reverse=True)
    out, calls = [], {}
    for raw in raw_lines:
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        kind = rec.get("type") if isinstance(rec, dict) else None
        msg = rec.get("message") if kind in ("user", "assistant") else None
        if not isinstance(msg, dict) or rec.get("isMeta"):
            continue
        content = msg.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and str(b.get("text") or "").strip():
                text = unshared(b["text"]).strip()
                if text and not text.startswith("<system-reminder"):
                    out.append("%s: %s" % (kind, text[:LINE_CHARS]))
            elif b.get("type") == "tool_use":
                args = b.get("input") if isinstance(b.get("input"), dict) else {}
                if isinstance(args.get("command"), str):
                    rest = without_claudentity(args["command"])
                    if rest is None:
                        continue
                    b = dict(b, input=dict(args, command=rest))
                calls[b.get("id")] = len(out)
                out.append(tool_line(b))
            elif b.get("type") == "tool_result" and b.get("is_error") and b.get("tool_use_id") in calls:
                out[calls[b["tool_use_id"]]] += " -> error: " + first_line(unshared(block_text(b.get("content"))))
    for span in spans:
        out = [l.replace(span, "[private]") for l in out]
    return out


def earlier_private(path, offset):
    """The private texts of the transcript's first `offset` bytes, the part an earlier extraction read."""
    if not offset:
        return set()
    with open(path, "rb") as f:
        data = f.read(offset)
    return private_spans(l for l in data.decode("utf-8", "replace").splitlines() if "<private>" in l.lower())


def cap_newest(text, cap=CAP_CHARS):
    if len(text) <= cap:
        return text
    text = text[-cap:]
    return text[text.find("\n") + 1:] if "\n" in text else text


def read_new(path, offset):
    """(complete JSONL lines after byte `offset`, the offset after them). A file shorter than
    the offset was replaced: read it from the start."""
    size = os.path.getsize(path)
    if size < offset:
        offset = 0
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1  # a line still being written waits for the next extraction
    lines = data[:end].decode("utf-8", "replace").splitlines()
    return lines, offset + end


# ---------------------------------------------------------------- the model call

TEAM_MARK = " (team)"  # after the name of a team's page, for the extractor


def wikis_marked(identity):
    """[(wiki folder, what marks its pages)]: identity `identity`'s own wiki, and its team's when it has one."""
    return list(zip(core.identity_folders(identity), ("", TEAM_MARK)))


def opened_pages(identity, text, cap=OPENED_CHARS):
    """`## Pages the session opened`: the current text of the identity's own pages (the ones the curator can
    change), and of its team's, that a Read or shell `tool:` line of `text` names, cut at
    `cap` characters. "" when there are none."""
    calls = []
    for l in text.splitlines():
        if l.startswith("tool: ") and l[6:].split(" ", 1)[0] in OPENED_TOOLS:
            calls.append(l.replace("\\", "/"))
    if not calls:
        return ""
    out, used = [], 0
    # `wiki read` of another wiki (`--wiki`) opens that one's page, not this identity's
    calls_own = [c for c in calls if all(w == identity for w in re.findall(r"--wiki[ =](\S+)", c))]
    for folder, mark, name in [(f, m, n) for f, m in wikis_marked(identity) for n in core.wiki.pages(f)]:
        marker = "/".join(folder.replace("\\", "/").split("/")[-2:]) + "/pages/"  # identities/<name>, <id>/wiki
        hit = any(marker + name in c for c in calls)
        if not hit:  # `claudentity wiki read <name>` opens the own page and the team's
            hit = any(re.search(r"wiki read\s+(?:\S*/)?%s(?:\s|$)" % re.escape(name), c) for c in calls_own)
        body = core.wiki.read_text(core.wiki.page_path(folder, name)) if hit else None
        if not body:
            continue
        room = cap - used
        if room <= 0:
            out.append("(more pages were opened; cut at %d characters)" % cap)
            return (NL + NL).join(out)
        chunk = body if len(body) <= room else body[:room] + NL + "(cut at %d characters)" % cap
        out.append("### %s%s%s%s" % (name + mark, NL, NL, chunk))
        used += len(body)
    return (NL + NL).join(out)


def session_query(text):
    """What the session was about, for ranking page lines: its `user:` and `tool:` lines (identifiers, paths, commands)."""
    return "\n".join(l for l in text.splitlines() if l.startswith(("user:", "tool:")))[-20000:]


def identity_pages(identity, text, skip=()):
    """`## The identity's pages`: every page of the identity (its team's too, marked) whole when memory.md and the
    pages fit EXTRACT_WIKI_CHARS; else the page lines that best fit the session (recall.Lexical over the session's user and tool lines), grouped by page.
    The extractor then sees the line a session contradicts even on a page it never opened. "" when there are none."""
    wikis = wikis_marked(identity)
    bodies = [(n + mark, core.wiki.read_text(core.wiki.page_path(w, n)) or "") for w, mark in wikis for n in core.wiki.pages(w)]
    bodies = [(n, b) for n, b in bodies if b.strip()]
    if not bodies:
        return ""
    if sum(min(len(core.wiki.read_text(os.path.join(w, "memory.md")) or ""), EXTRACT_MEMORY_CHARS) for w, _ in wikis) + \
            sum(len(b) for _, b in bodies) <= EXTRACT_WIKI_CHARS:
        return "## The identity's pages\n\n%s\n\n" % (NL + NL).join("### %s%s%s%s" % (n, NL, NL, b.strip()) for n, b in bodies)
    docs = []
    for n, b in bodies:
        if n in skip:
            continue
        try:
            when = core.wiki.when_of(b)
        except core.wiki.WikiError:
            when = ""
        for l in b.splitlines():
            if core.wiki._fact(l):
                docs.append(recall.Doc("%s#%d" % (n, len(docs)), n, l.strip(), "%s %s" % (n, when)))
    if not docs:
        return ""
    ranked = rank_docs(docs, session_query(text), NEIGHBOUR_LINES)
    chosen, used = [], 0
    for i, _ in ranked:
        if used + len(docs[i].text) > NEIGHBOUR_CHARS:
            break
        chosen.append(i)
        used += len(docs[i].text)
    if not chosen:
        return ""
    by = {}
    for i in sorted(chosen):
        by.setdefault(docs[i].rel, []).append(docs[i].text)
    parts = ["### %s%s%s" % (n, NL, NL.join(ls)) for n, ls in sorted(by.items())]
    return "## The identity's page lines that fit this session\n\n%s\n\n" % (NL + NL).join(parts)


EXTRACT_MEMORY_CHARS = 6000  # of memory.md the extractor sees: all of it up to this, else what fits the session


def memory_for_prompt(folder, text, cwd=None):
    """memory.md of `folder` for the extractor: whole when it is short; else the entries a session's snapshot shows
    and those that best fit the session (so it sees what the session may repeat or contradict), in file order."""
    w = core.wiki
    entries = w.memory_entries(folder, "memory")
    if not entries:
        return "(empty)"
    if sum(len(e) + 3 for e in entries) <= EXTRACT_MEMORY_CHARS:
        return NL.join(tagged("memory.md", e) for e in entries)
    keep = set(l[2:] for l in w.memory_shown(folder, cwd)[0])
    used = sum(len(e) + 3 for e in keep)
    docs = [recall.Doc(str(i), "memory.md", e, "memory") for i, e in enumerate(entries)]
    for i, _ in rank_docs(docs, session_query(text), 60):
        if entries[i] not in keep and used + len(entries[i]) + 3 <= EXTRACT_MEMORY_CHARS:
            keep.add(entries[i])
            used += len(entries[i]) + 3
    left = len(entries) - len(keep)
    return NL.join(tagged("memory.md", e) for e in entries if e in keep) + (
        "%s(%d more entries that do not seem to bear on this session are left out)" % (NL, left) if left else "")


def tagged(rel, entry):
    """An entry as the extractor sees it: with the tag its journal lines cite (fact_tag)."""
    return "- %s [f:%s]" % (entry, fact_tag(rel, entry))


def wiki_for_prompt(folder, text, cwd=None):
    """The rules, memory and page list of the wiki `folder` as the extractor sees them."""
    return "rules.md:\n%s\n\nmemory.md:\n%s\n\nindex.md (the pages):\n%s" % (
        core.wiki.read_text(os.path.join(folder, "rules.md")) or "(empty)", memory_for_prompt(folder, text, cwd),
        core.wiki.read_text(os.path.join(folder, "index.md")) or "(no pages)")


TEAM_NOTE = ("Identity %s is linked to a team. This is what the team knows; the memory, rules and pages above are the "
             "user's own notes, only on this machine. Never write again what the team's wiki says already. A page whose "
             "name ends in `(team)` is the team's.")


def build_prompt(rec, text):
    ids = core.identities()
    identity = core.identity_name(rec.get("identity"), ids)
    with io.open(os.path.join(core.plugin_root(), "skills", "learn", "extract.md"), encoding="utf-8") as f:
        head = f.read()
    if identity:
        folders = core.identity_folders(identity)
        if len(folders) > 1:  # linked to a team: which items are the team's
            with io.open(os.path.join(core.plugin_root(), "skills", "learn", "team.md"), encoding="utf-8") as f:
                head += NL + f.read()
        who = "Bound to identity %s.\n\nsoul.md:\n%s\n\n%s" % (
            identity, core.wiki.read_text(os.path.join(folders[0], "soul.md")) or "(none)",
            wiki_for_prompt(folders[0], text, rec.get("cwd")))
    else:
        who = "Bound to no identity. The identities:\n%s" % (basic.roster_text(basic.roster(ids)) or "(none yet)")
    if rec.get("agent"):
        who += ("\n\nThis transcript is a subagent's that an identity's session started: its `user:` lines are its "
                "instructions, not the user's. Give no `user` items.")
    user = NL.join(tagged("user.md", e) for e in core.wiki.memory_entries(core.shared_wiki(), "user")) or "(empty)"
    gone = forgotten_shown(ids[identity] if identity else None)
    opened = opened_pages(identity, text) if identity else ""
    if opened:
        opened = "## Pages the session opened\n\n%s\n\n" % opened
    if identity:
        near = identity_pages(identity, text, skip=re.findall(r"^### (\S+\.md(?: \(team\))?)$", opened, re.M))
        if near.startswith("## The identity's pages"):  # every page whole: the opened ones are in it
            opened = ""
        opened += near
        for team in folders[1:]:
            opened = "## Team memory\n\n%s\n\n%s\n\n%s" % (
                TEAM_NOTE % identity, wiki_for_prompt(team, text, rec.get("cwd")), opened)
    out = "%s\n\n## Session\n\n%s\n\n## The identity\n\n%s\n\n%s## user.md\n\n%s\n" % (head, text, who, opened, user)
    if gone:
        out += ("\n## Forgotten\n\nThe user asked to forget these; never write them, or the same fact in other words, to "
                "memory or the journal:\n%s\n" % NL.join("- %s [f:%s]" % (f["text"], f["tag"]) for f in gone))
        said, began = parse_stamp(rec.get("said")), parse_stamp(rec.get("began"))
        for whole, end in (("All", said), ("Part", began)):
            since = [f["tag"] for f in gone if end is not None and (parse_stamp(f.get("time")) or 0) >= end
                     and (whole == "All" or said is not None and (parse_stamp(f.get("time")) or 0) < said)]
            if since:
                out += "\n%s of this session was said before the user forgot %s: %s.\n" % (
                    whole, ", ".join("[f:%s]" % x for x in since), "it does not teach them again, whatever it says"
                    if whole == "All" else "what it says before that does not teach them again")
    return out


# the user's settings that log claude in: without them a learner of a user who logs in through a helper or a
# gateway starts logged out and every extraction fails (issue #1)
CREDENTIAL_KEYS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh", "customHeadersHelper",
                   "forceLoginMethod", "forceLoginOrgUUID", "forceLoginGatewayUrl")


def learner_settings():
    """The learner's own settings file: the user's env (a proxy, a key) and how they log in, and no hooks, so no
    hook or plugin runs in it. Returns the path, or None if unwritable."""
    user = core.user_json(os.path.join(core.claude_config_dir(), "settings.json"))
    env = dict(user.get("env") or {}, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDENTITY_LEARNER="1")
    env.pop("CLAUDE_CODE_PLUGIN_DIRS", None)
    lean = dict((k, user[k]) for k in CREDENTIAL_KEYS if k in user)
    lean["env"] = env
    # `--setting-sources project` still reads the CLAUDE.md and rules of every folder above learn/, and the user's home
    # is one of them. "**" and not their names: with only those left out, an AGENTS.md beside them came in
    lean["claudeMdExcludes"] = ["**"]
    path = os.path.join(learn_dir(), "learner-settings.json")
    try:  # the file may hold the user's keys, so owner-only
        files.write_text_atomic(path, json.dumps(lean, ensure_ascii=False, indent=2, sort_keys=True) + NL,
                                private=True)
    except (IOError, OSError):
        return None
    return path


def system_encoding():
    """What the system's own programs print in: on Windows the console's code page (949 on a Korean one), not UTF-8."""
    return "oem" if os.name == "nt" else locale.getpreferredencoding(False)


def printed(data):
    """What a failed command printed, as text: each line UTF-8 (claude's), else in the system's encoding (cmd.exe's)."""
    out = []
    for raw in data.split(b"\n"):
        try:
            out.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            out.append(raw.decode(system_encoding(), "replace"))
    return NL.join(out)


class NotStarted(RuntimeError):
    """claude could not start: the try cost nothing, so the next turn may make it again."""


class LimitReached(NotStarted):
    """The account's usage limit is reached: the call cost nothing, and none works before the reset."""


class Refused(RuntimeError):
    """claude started, and the call failed at no cost: a lost login, no network, an overload, a wrong model. That says
    nothing about the part it was asked about."""


LIMIT_WORDS = re.compile(r"((hit|reached) your [^.\n]{0,40}(?<!rate )(?<!context )limit|(?<!rate )(?<!context )limit reached"
                         r"|out of extra usage)", re.I)
LIMIT_AGAIN = 3600  # seconds to the next try when the answer names no reset time that can be right
LIMIT_LONGEST = 8 * 86400  # the longest limit is a week's
RESETS = re.compile(r"resets\s+(?:([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:,|\s+at)?\s+)?(\d{1,2})(?::(\d\d))?\s*([ap])m", re.I)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def limit_end(text, now):
    """When the usage limit that claude's answer `text` tells ends: "resets 3pm (Asia/Seoul)", "resets Dec 27, 9am", in
    the local time claude writes. LIMIT_AGAIN from now when it names none, or one that is over or too far."""
    m = RESETS.search(text)
    if m:
        month, day, hour, minute, half = m.groups()
        try:
            here = datetime.datetime.fromtimestamp(now)
            at = here.replace(hour=int(hour) % 12 + (12 if half.lower() == "p" else 0) if 1 <= int(hour) <= 12 else 24,
                              minute=int(minute or 0), second=0, microsecond=0)
            if month:
                at = at.replace(month=MONTHS.index(month.lower()) + 1, day=int(day))
                if at < here - datetime.timedelta(days=180):  # told in December for January
                    at = at.replace(year=at.year + 1)
            elif at < here - datetime.timedelta(hours=12):  # told in the evening for the night
                at += datetime.timedelta(days=1)
            end = time.mktime(at.timetuple())
            if now < end <= now + LIMIT_LONGEST:
                return end
        except (ValueError, OverflowError, OSError):
            pass
    return now + LIMIT_AGAIN


def limit_path():
    return os.path.join(learn_dir(), "limit.json")


def limited():
    """Whether the usage limit an extraction met still holds: the model is not asked before its reset."""
    until, now = core.user_json(limit_path()).get("until"), time.time()
    return isinstance(until, (int, float)) and now < until <= now + LIMIT_LONGEST


def check_limit(out):
    """LimitReached when claude's JSON answer `out` (text) says the account's usage limit is reached."""
    try:
        got = json.loads(out)
    except ValueError:
        return
    if isinstance(got, dict) and got.get("is_error") and (
            got.get("api_error") == "usage_limit_reached" or LIMIT_WORDS.search(str(got.get("result") or ""))):
        raise LimitReached(failed_answer(out))


def start_claude(args, wait=None, **kw):
    """core.run_timed of claude with `args`; a claude that is not there is looked for again for `wait` (CLAUDE_WAIT) seconds, then
    NotStarted. npm's update takes claude.exe away before or after the claude.cmd that names it: the shim alone would
    run, fail as if claude had, and pass for a call that was paid for."""
    end = time.time() + (CLAUDE_WAIT if wait is None else wait)
    while True:
        argv = core.claude_argv()  # looked up each time: the update may put it elsewhere
        exe = core.shim_exe(argv[0])
        try:
            if not exe:  # claude itself: find_claude gives the shim only when its claude.exe is not there
                return core.run_timed(argv + args, TIMEOUT, **kw)
            why = "%s is not there" % exe.replace("\\", "/")
        except OSError as e:
            why = str(e)
        if time.time() >= end:
            raise NotStarted("cannot run claude: %s" % why)
        time.sleep(CLAUDE_POLL)


def run_model(prompt, session=None, wait=None):
    """The model's answer as a dict; raises RuntimeError with the reason when there is none. `wait`: start_claude's."""
    cfg = settings()
    os.makedirs(learn_dir(), exist_ok=True)
    cmd = ["-p", "--model", str(cfg["model"]), "--output-format", "json",
           "--tools", "", "--no-session-persistence", "--disable-slash-commands"]
    lean = learner_settings()
    if lean:  # the user's plugins and hooks stay out; `project` is the empty learn/ folder
        cmd += ["--setting-sources", "project", "--settings", lean]
    # no Claude session variables (the learner is not nested in this session), no plugin dirs
    env = core.child_env()
    env["CLAUDENTITY_LEARNER"] = "1"
    # a detached parent's child gets no console window on Windows
    kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    p = start_claude(cmd, wait, input=prompt.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     cwd=learn_dir(), env=env, **kw)
    if core.timed_out(p):
        # an extraction takes seconds (measured: 2 to 6): one that hangs this long waits on something else,
        # so say what it printed before it was stopped (seen live: only "took more than 300 s", no cause)
        said = first_line(printed(p.stderr)) or first_line(printed(p.stdout))
        raise RuntimeError("claude -p took more than %d s (model %s, prompt %d KB)%s"
                           % (TIMEOUT, cfg["model"], len(prompt.encode("utf-8")) // 1024,
                              ": it printed: %s" % said if said else ", printing nothing"))
    out = p.stdout.decode("utf-8", "replace")
    check_limit(out)
    cost = bill(out, session)  # a call that ran was billed, whatever its answer is
    failure = RuntimeError if cost else Refused
    if p.returncode != 0:
        # claude's own answer names the cause ("Not logged in"); stderr may hold only a warning a gateway build
        # prints on every call (`unrecognized_model`), so it comes second (issue #1)
        raise failure("claude -p exited %d: %s" % (p.returncode, failed_answer(out)
                                                        or first_line(printed(p.stderr) or printed(p.stdout))))
    try:
        env_json = json.loads(out)
    except ValueError:
        raise RuntimeError("claude -p printed no JSON: %s" % first_line(out))
    if not isinstance(env_json, dict) or env_json.get("is_error"):
        raise failure("claude -p failed: %s" % first_line(out))
    return parse_answer(env_json.get("result"))


def bill(out, session):
    """Record what the call that printed `out` cost, and return it: 0 when it names no cost."""
    try:
        cost = max(0.0, float(json.loads(out).get("total_cost_usd") or 0))
    except (TypeError, ValueError, AttributeError):
        return 0
    try:
        add_cost(session, cost)
    except (IOError, OSError, core.StateError) as e:  # the answer is kept all the same
        note("cost of %s not recorded: %s" % (session, e))
    return cost


def failed_answer(out):
    """What a failed `claude -p --output-format json` says went wrong ("Not logged in · ..."), or ""."""
    try:
        got = json.loads(out)
    except ValueError:
        return ""
    if not isinstance(got, dict):
        return ""
    said = first_line(str(got.get("result") or ""))
    why = got.get("api_error")
    return ("%s (%s)" % (said, why) if said and why else said or (str(why) if why else ""))


def parse_answer(text):
    """The extractor's JSON from the model's text, which may sit in a ```json fence."""
    text = str(text or "")
    a, b = text.find("{"), text.rfind("}")
    try:
        answer = json.loads(text[a:b + 1]) if 0 <= a < b else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get("items", []), list):
        raise RuntimeError("the model's answer is not the JSON asked for: %s" % first_line(text))
    # half of a surrogate pair ("\ud800" is valid JSON) goes into no file, the queue's neither: it becomes "?"
    answer = json.loads(json.dumps(answer, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8"))
    answer.setdefault("items", [])
    journal = answer.get("journal")
    journal = [journal] if isinstance(journal, str) else journal if isinstance(journal, list) else []
    answer["journal"] = [j for j in journal if isinstance(j, str) and j.strip()][:3]
    for item in answer["items"]:
        if isinstance(item, dict) and "unforgets" in item:
            got = unforget_tags(item.pop("unforgets"))
            if got:
                item["unforgets"] = got
    return answer


def unforget_tags(value):
    """The tags of an item's `unforgets` (`1a2b3c4d` or `[f:1a2b3c4d]`); anything else is dropped."""
    out = []
    for x in value if isinstance(value, list) else []:
        x = re.sub(r"^\[?f:|\]$", "", x.strip()) if isinstance(x, str) else ""
        if FACT_TAG.match(x) and x not in out:
            out.append(x)
    return out


# ---------------------------------------------------------------- extract

def cmd_extract(args):
    session = args.session
    if not basic.read_session(session):
        return core.fail("no transcript known for session %s" % session)
    if not core.try_lock("learn-" + session):
        return 0  # another extraction of this session is running
    try:
        code = extract_locked(session)
    finally:
        core.unlock("learn-" + session)
    sync_teams()
    return 1 if code else 0


def cmd_apply():
    code = apply_queue()
    sync_teams()
    return code


_changed = {}  # {identity: the folder its session worked in} of the teams' wikis the curator changed in this process


def teams_changed():
    """[(identity, folder)] of the teams' wikis changed since the last call: their syncs are the caller's to start."""
    out = sorted(_changed.items())
    _changed.clear()
    return out


def sync_teams():
    """Sync the teams' wikis that the curator changed. For a caller in the background that holds no lock."""
    for name, cwd in teams_changed():
        import team  # only for a linked identity
        team.sync(name, cwd)


def identity_lock_name(ident):
    """The lock one identity's extractions take in turn, by its id (`_shared`: sessions bound to no identity)."""
    return "learn-identity-" + (ident or "_shared")


USELESS, NOT_ASKED = 2, 3  # extract_locked's exit codes for a paid call that gave nothing, and for no call at all


def extract_locked(session, identity_wait=TIMEOUT + CLAUDE_WAIT + 30, asking=None, claude_wait=None):
    """The extraction of `cmd_extract`, for a caller that holds the `learn-<session>` lock. `asking()`, the catch-up's, is
    called right before the model is, so not for a part that needs no call; with it a part that is too short, or met
    while learning is paused, stays unread. `claude_wait`: start_claude's `wait`.

    The extractor's prompt, its model call and the curator run under the session's identity's lock
    (identity_lock_name), waited for up to `identity_wait` seconds: an extraction starts from what the identity's last
    one wrote, so two sessions of one identity never both add the same fact in their own words (seen live:
    three sessions of one identity, done at once, each added the test command). Not taken in time (another
    extraction of the identity hangs), the part stays unread for the next try."""
    rec = basic.read_session(session)  # under the lock: the offset the last extraction left
    if not rec or not rec.get("transcript"):
        return core.fail("no transcript known for session %s" % session)
    try:
        lines, new_offset = read_new(rec["transcript"], int(rec.get("offset") or 0))
    except (IOError, OSError) as e:
        note("extract %s: cannot read the transcript: %s" % (session, e))
        return core.fail("cannot read the transcript: %s" % e)
    try:
        hidden = earlier_private(rec["transcript"], int(rec.get("offset") or 0))
    except (IOError, OSError):
        hidden = set()
    text = cap_newest("\n".join(condense(lines, hidden)))
    meta = transcript_meta(lines)
    if rec.get("identity") and core.team_link(core.identity_name(rec["identity"]) or ""):
        meta["cwds"] = transcript_folders(lines)
    off = learning_off(meta["cwd"] or rec.get("cwd"))
    short = len(text.strip()) < int(settings().get("min_chars") or 0)
    if asking and (settings().get("enabled") is False or short and not off):
        return 0
    if off or short:
        if off:
            note("extract %s skipped: %s" % (session, off))
        basic.touch_session(session, offset=new_offset, failed_at=None)  # this part is never read
        return apply_queue()
    spent = over_budget()
    if spent is not None:
        note("extract %s skipped: today's extractions cost $%.2f, learn.daily_usd is reached" % (session, spent))
        try:  # the offset stays (a later day may read it); the Stop hook waits for `every_kb` more before it looks again
            basic.touch_session(session, failed_at=os.path.getsize(rec["transcript"]))
        except (IOError, OSError):
            pass
        capped = os.path.join(learn_dir(), "capped-%s" % time.strftime("%Y-%m-%d"))
        if not os.path.exists(capped):  # the learned line says it once a day
            try:
                io.open(capped, "w").close()
            except (IOError, OSError):
                pass
            tell(session, u"learning paused for today: extractions cost $%.2f (learn.daily_usd)" % spent)
        return 0
    if text.strip() and limited():
        return 0  # the offset stays: a hook or a later session's catch-up reads it after the reset
    if text.strip() and meta["cwd"]:  # where the session ran: a fact's files are relative to its repository
        text = "session folder: %s%s\n%s" % (meta["cwd"], " (git branch %s)" % meta["branch"] if meta["branch"] else "",
                                             text)
    if not text.strip():
        basic.touch_session(session, offset=new_offset, failed_at=None)
        return apply_queue()
    lock = identity_lock_name(rec.get("identity"))
    if not core.wait_lock(lock, identity_wait):
        note("extract %s waits: another extraction for %s held its lock over %d s" % (session, rec.get("identity") or "the shared wiki", identity_wait))
        return core.fail("learn extract: another extraction of the same identity is running")
    try:
        if asking:
            asking()
        return extract_turn(session, dict(rec, said=meta.get("said"), began=meta.get("began")), text, meta, new_offset,
                            {} if claude_wait is None else {"wait": claude_wait})
    finally:
        core.unlock(lock)


def extract_turn(session, rec, text, meta, new_offset, how):
    """extract_locked's model call and curator, under the identity's lock."""
    began = time.time()
    try:
        answer = run_model(build_prompt(rec, text), session, **how)
    except LimitReached as e:  # no failure of learning, and Claude Code tells the user itself: the part waits
        until = limit_end(str(e), time.time())
        core.write_json_atomic(limit_path(), {"until": until})
        note("extract %s waits until %s: %s" % (session, time.strftime("%Y-%m-%d %H:%M", time.localtime(until)), e))
        return NOT_ASKED
    except RuntimeError as e:
        note("extract %s failed: %s" % (session, e))
        set_failed(str(e), began, missing=isinstance(e, NotStarted))
        if not isinstance(e, NotStarted):  # a call that ran and gave nothing useful was billed:
            try:  # the Stop hook waits for `every_kb` more before it pays again
                basic.touch_session(session, failed_at=os.path.getsize(rec["transcript"]))
            except (IOError, OSError):
                pass
        core.fail("learn extract: %s" % e)  # the offset stays: the next try reads it again
        return NOT_ASKED if isinstance(e, NotStarted) else 1 if isinstance(e, Refused) else USELESS
    set_failed(None)
    if answer["items"] or answer["journal"]:
        os.makedirs(queue_dir(), exist_ok=True)
        name = "%s-%s.json" % (time.strftime("%Y%m%dT%H%M%S"), session)
        # a bound session's: its identity's id; else the model's pick. A journal alone names no identity: it never
        # makes one (choose_identity keeps the session's own)
        pick = rec.get("identity") or (answer.get("identity") if answer["items"] else None)
        core.write_json_atomic(os.path.join(queue_dir(), name),
                              {"session": session, "identity": pick,
                               "items": answer["items"], "journal": answer["journal"], "meta": meta})
    basic.touch_session(session, offset=new_offset, failed_at=None)
    return apply_queue()


# ---------------------------------------------------------------- the catch-up: what earlier sessions left unread

CATCH_UP_IDLE = 1800  # seconds a transcript must be still: a session at work is read by its own hooks
CATCH_UP_DAYS = 7  # what was said longer ago than this is left alone
CATCH_UP_CALLS = 3  # model calls the catch-ups may make ...
CATCH_UP_EVERY = 3600  # ... in this many seconds: many sessions left, or many starts, are no burst of calls
CATCH_UP_TRIES = 3  # calls paid for one part that gives no useful answer


def mark_read(session):
    """What `session`'s transcript holds by now counts as read: said while learning was paused or in an excluded folder,
    it is not learned later either."""
    if not core.try_lock("learn-" + session):
        return  # an extraction runs: it moves the offset itself
    try:
        rec = basic.read_session(session) or {}
        size = os.path.getsize(rec.get("transcript") or "")
        if size > int(rec.get("offset") or 0):
            basic.touch_session(session, offset=size, failed_at=None)
    except (OSError, TypeError, ValueError):
        pass  # no transcript: nothing to read later
    finally:
        core.unlock("learn-" + session)


def known_sessions():
    try:
        return sorted(n[:-5] for n in os.listdir(basic.sessions_dir()) if n.endswith(".json"))
    except OSError:
        return []


def paused_path():
    return os.path.join(learn_dir(), "paused")


def mark_unlearned(folder=None):
    """Before learning is on again, for the sessions in `folder` or (None) after a pause: they count as read (mark_read).
    After a pause only those written to since it began: what an earlier one left is still to be learned."""
    since = None if folder else parse_stamp(core.wiki.read_text(paused_path()))
    for session in known_sessions():
        rec = basic.read_session(session) or {}
        # a subagent's record names no folder: it worked where its session did
        cwd = rec.get("cwd") or (basic.read_session(session.split("-agent-")[0]) or {}).get("cwd")
        try:
            if (not folder or excluded(cwd, {"exclude": [folder]})) and (since is None or os.path.getmtime(rec.get("transcript") or "") >= since):
                mark_read(session)
        except (OSError, TypeError):
            continue


def left_unread(current, now):
    """[session] whose transcript holds a part no extraction read, the one written to longest ago first (so that what was
    said later is learned later), but after those that failed at no cost less often: one that always does holds up no
    other. No transcript is opened: one last written before catch_up_since, or as worth_a_call saw it when it was not worth
    one, is left out by its size and time. Not `current`, the session that starts (its own hooks read it, also when it was
    resumed), nor its subagents; not one at work, not one from long ago, not one bound to an identity that is gone."""
    ids, since, found = set(core.identities().values()), catch_up_since(), []
    for session in known_sessions():
        if session == current or session.startswith(current + "-agent-"):
            continue
        rec = basic.read_session(session) or {}
        try:
            st = os.stat(rec.get("transcript") or "")
            offset = int(rec.get("offset") or 0)
        except (OSError, TypeError, ValueError):
            continue  # no transcript, or Claude Code's cleanup took it
        tried = rec.get("catch_up") if isinstance(rec.get("catch_up"), dict) else {}
        tried = tried if tried.get("offset") == offset else {}
        if st.st_size == offset or st.st_mtime < since or rec.get("not_worth") == [st.st_size, st.st_mtime] \
                or not CATCH_UP_IDLE <= now - st.st_mtime <= CATCH_UP_DAYS * 86400 \
                or rec.get("identity") and rec["identity"] not in ids \
                or tried.get("tries", 0) >= CATCH_UP_TRIES:
            continue
        found.append((tried.get("refused", 0), st.st_mtime, session))
    return [session for _, _, session in sorted(found)]


def catch_up_since_path():
    return os.path.join(learn_dir(), "catch-up-since")


def catch_up_since():
    """When this home first caught up, in seconds: written down at its first session start, and nothing said before it is
    ever caught up on. An earlier claudentity left unread, with no mark, also what was said while learning was paused or in
    an excluded folder: that looks like a lost end. A time that cannot be read is written new; one in the future stays, and nothing is
    caught up on until then (every transcript was last written before it): a clock that is behind for one start would
    else open up what was said before the update (`learn status` says it: catch_up_stopped)."""
    path = catch_up_since_path()
    since = parse_stamp(core.read_text(path).strip())
    if since is None:
        files.write_text_atomic(path, core.wiki.stamp())
        since = int(time.time())
    return since


def catch_up_stopped():
    """What `learn status` says when catch-up-since is in the future, else None."""
    text = core.read_text(catch_up_since_path()).strip()
    if (parse_stamp(text) or 0) <= time.time():
        return None
    return ("the ends of cut-off sessions are not caught up on until %s: %s is in the future. Set the PC's clock right; if it "
            "is right, delete that file" % (text, catch_up_since_path().replace("\\", "/")))


def worth_a_call(session, now):
    """Whether the unread part of `session` is one to ask the model about: long enough (a shorter one waits for what follows),
    all of it said since catch_up_since, and the newest of it in the last CATCH_UP_DAYS, by the messages' own times (a
    copied or restored transcript looks new). One that is not is noted in the session's record (`not_worth`), for
    left_unread."""
    rec = basic.read_session(session) or {}
    try:
        st = os.stat(rec["transcript"])
        lines, _ = read_new(rec["transcript"], int(rec.get("offset") or 0))
    except (KeyError, OSError):
        return False  # gone meanwhile
    meta = transcript_meta(lines)
    began, said = parse_stamp(meta.get("began")), parse_stamp(meta.get("said"))
    if began is not None and began >= catch_up_since() and now - said <= CATCH_UP_DAYS * 86400:
        text = "\n".join(condense(lines)).strip()  # after the times: a megabyte of text takes a second
        if text and len(text) >= int(settings().get("min_chars") or 0):
            return True
    basic.touch_session(session, not_worth=[st.st_size, st.st_mtime])
    return False


def catch_up_path():
    return os.path.join(learn_dir(), "catch-up.json")


def catch_up_calls(now):
    """When the catch-ups of the last CATCH_UP_EVERY seconds asked the model. A time in the future counts (the clock was put
    back), but not one a day off: it would hold them up for as long."""
    calls = core.user_json(catch_up_path()).get("calls")
    return [t for t in (calls if isinstance(calls, list) else []) if isinstance(t, (int, float)) and -86400 < now - t < CATCH_UP_EVERY]


def cmd_catch_up(args):
    """`claudentity learn catch-up`, which a session start (`--session`) starts in the background: the end of a session is
    lost when its SessionEnd hook did not run or was cut off (a closed terminal, a busy PC), so what earlier sessions left
    unread is extracted now, one at a time."""
    if settings().get("enabled") is False or not core.try_lock("learn-catch-up"):
        return 0  # paused; or another start's catch-up is at it
    try:
        for session in left_unread(args.session, time.time()):
            now = time.time()
            if settings().get("enabled") is False or len(catch_up_calls(now)) >= CATCH_UP_CALLS \
                    or over_budget() is not None or limited():
                break  # the rest waits for a later start
            if worth_a_call(session, now) and not catch_up_one(session):
                break  # what failed for one most likely fails for the next; the next run begins with another
    finally:
        core.unlock("learn-catch-up")
    sync_teams()
    return 0


def catch_up_one(session):
    """Extract what `session` left unread. False when the extraction failed."""
    name = "learn-" + session
    if not core.try_lock(name):
        return True  # its own extraction runs

    def asking():  # before the call: one that is cut off counts too
        now = time.time()
        core.write_json_atomic(catch_up_path(), {"calls": catch_up_calls(now) + [now]})
    try:
        before = catch_up_calls(time.time())
        code = extract_locked(session, asking=asking)
        if code == NOT_ASKED:
            core.write_json_atomic(catch_up_path(), {"calls": before})
        elif code:
            rec = basic.read_session(session) or {}
            old = rec.get("catch_up") if isinstance(rec.get("catch_up"), dict) else {}
            old = old if old.get("offset") == rec.get("offset") else {"offset": rec.get("offset")}
            kind = "tries" if code == USELESS else "refused"
            basic.touch_session(session, catch_up=dict(old, **{kind: old.get(kind, 0) + 1}))
        return not code
    finally:
        core.unlock(name)


# ---------------------------------------------------------------- the curator

def norm_name(name):
    """An identity name without case and separators: Web_Backend, web backend and web-backend are one."""
    return re.sub(r"[-_\s]+", "-", str(name).strip().lower()).strip("-")


def match_identity(ids, new):
    """The existing identity (of `ids`, core.identities()) a proposed new one is, by name (case and separators aside) or
    by how close the soul lines are."""
    name = norm_name(new.get("name") or "")
    about = " ".join(str(new.get("about") or "").lower().split())
    best, best_ratio = None, 0.0
    for existing in sorted(ids):
        if norm_name(existing) == name:
            return existing
        soul = (core.wiki.soul_about(core.identity_wiki_path(existing)) or "").lower()
        ratio = difflib.SequenceMatcher(None, about, soul).ratio() if about and soul else 0.0
        if ratio >= MATCH_RATIO and ratio > best_ratio:
            best, best_ratio = existing, ratio
    return best


def create_identity(ids, new):
    """`identity add` for the curator (the records lock is held by the caller): the identity's name (added to `ids`),
    or None."""
    name, about = norm_name(new.get("name") or "")[:24].strip("-"), str(new.get("about") or "")
    problem = core.identity_name_problem(name) or core.about_problem(about)
    if problem or os.path.exists(core.identity_wiki_path(name)):
        note("dropped a new identity %r: %s" % (name, problem or "it exists"))
        return None
    try:
        core.wiki.scan(about)  # before the folder is made: a refused soul leaves nothing behind
        ids[name] = core.new_identity(name)
        core.wiki.write_soul(core.identity_wiki_path(name), name, about)
    except core.wiki.WikiError as e:
        note("dropped a new identity %r: %s" % (name, e))
        return None
    return name


def choose_identity(ids, entry):
    """The name of the identity an extraction's items belong to (reuse first), or None. A bound session's extraction
    names its identity's id: the identity it was bound to when it was read, whatever it is bound to now."""
    want = entry.get("identity")
    if want and want in ids.values():
        return core.identity_name(want, ids)
    if isinstance(want, str) and core.ID.match(want) and want not in ids:
        return None  # the id of an identity removed since: its learning goes nowhere else
    srec = basic.read_session(entry.get("session")) or {}
    bound = core.identity_name(srec.get("identity"), ids)
    if srec.get("identity") and not bound:
        return None  # its identity was removed meanwhile: dropped, never a near-duplicate new identity
    identity = None
    if bound:
        identity = bound  # the session's own identity, whatever the model named
    elif isinstance(want, str) and want.strip():
        identity = next((n for n in sorted(ids) if norm_name(n) == norm_name(want)), None)
    elif isinstance(want, dict) and isinstance(want.get("new"), dict):
        identity = match_identity(ids, want["new"]) if ids else None
        if identity is None:
            identity = create_identity(ids, want["new"])
    if identity and not bound and entry.get("session") and not srec.get("unbound"):  # `be --none`: the user's, kept
        basic.bind_session(entry["session"], ids[identity])
    return identity


def slug_page(text):
    """A page name for a topic: the first words of its text."""
    body = text.split("\n", 1)[-1] if text.startswith("when:") else text
    name = core.slug(" ".join(body.split()[:4]), 36)
    return (name if name != "x" else "notes") + ".md"


BULLET = prov.BULLET


def _short(text, limit=100):
    text = " ".join(BULLET.sub("", text).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _whole_line(page_text, replaces, text):
    """(line, new line) when `replaces` is a part of exactly one page line and `text` is that line's new
    form as a whole (as long as the line minus the part, or holding the words around the part): the line
    and `text` with the line's bullet when it has none. Else None: the part is swapped in place."""
    hits = [l for l in page_text.splitlines()[1:] if replaces in l]
    if len(hits) != 1 or page_text.count(hits[0]) != 1 or hits[0].strip() == replaces.strip():
        return None
    line = hits[0]
    body = BULLET.sub("", line)
    at = body.find(replaces)
    if at < 0:
        return None  # the part holds the bullet: the in-place swap handles it
    around = [p.strip() for p in (body[:at], body[at + len(replaces):]) if p.strip()]
    rest = len(body) - len(replaces)
    if not (len(text) >= rest or (around and all(p in text for p in around))):
        return None
    mark = BULLET.match(line)
    return line, text if BULLET.match(text) or not mark else mark.group(0) + text


def put_page(folder, page, text, replaces=None, out=None):
    """Write `text` to a page: a new page, the lines appended to the one there, or `replaces` swapped.
    `out` (a dict) gets `_summary`: the one line learned.log shows for it."""
    w = core.wiki
    out = {} if out is None else out
    page = page if page.endswith(".md") else page + ".md"
    cur = w.read(folder, page)
    if cur["text"] and replaces:
        whole = _whole_line(cur["text"], replaces, text)
        if whole:  # `replaces` was a fragment and `text` the whole new line: the line is replaced, not nested
            line, new = whole
            out["_summary"] = "page %s: %s (changed)" % (page, _short(new))
            out["_line"] = BULLET.sub("", new).strip()
            return w.patch(folder, page, line, new, "learn", note="learned")
        at = cur["text"].find(replaces)
        mark = BULLET.match(text)
        before = cur["text"][cur["text"].rfind(NL, 0, at) + 1:at] if at >= 0 else ""
        if mark and before.strip() and not BULLET.sub("", before + "x").strip("x"):
            text = text[mark.end():]  # the matched piece sits after the line's own bullet
        out["_summary"] = "page %s: %s (changed)" % (page, _short(text))
        out["_line"] = BULLET.sub("", text).strip()
        return w.patch(folder, page, replaces, text, "learn", note="learned")
    if cur["text"]:  # the page has its `when:` line; only the new facts go in
        lines = text.splitlines()
        added = lines[1:] if lines and lines[0].startswith("when:") else lines
        add = NL.join(added)
        first = next((l for l in added if l.strip()), "")
        out["_summary"] = "page %s: %s (+%d lines)" % (page, _short(first), len([l for l in added if l.strip()]))
        out["_line"] = BULLET.sub("", first).strip()
        return w.write(folder, page, cur["text"].rstrip(NL) + NL + add.strip(NL) + NL, cur["base"],
                       "learn", "learned")
    if not text.startswith("when:"):
        text = "when: notes on %s" % page[:-3].replace("-", " ") + NL + text
    rows = text.splitlines()
    out["_line"] = next((BULLET.sub("", l).strip() for l in rows[1:] if l.strip()), "")
    out["_summary"] = "page %s: %s (%d lines)" % (page, _short(rows[0][5:] if rows[0].startswith("when:") else rows[0]), len([l for l in rows[1:] if l.strip()]))
    return w.write(folder, page, text.rstrip(NL) + NL, "new", "learn", "learned")


# removals one extraction may make: a model that turns on the wiki takes out a few lines, never the lot
MAX_REMOVALS = 3
UNDO_KEEP = 20  # undo records kept per identity


def use_lock():
    """Let the sidecar's writers take the records lock unless this process holds it."""
    def lock():
        return None if core.holds("records") else core.locked()
    core.wiki.LOCK = lock
    core.wiki.PROBLEM = lambda text: note(text)


def session_folder(meta):
    """The folder a conversation worked in, by its meta; None when it was in more than one checkout, or when its folders
    are not all known: `cwds` is there only for a session of a linked identity, the one whose prompt asks for a scope."""
    cwds, roots = meta.get("cwds"), set()
    if not isinstance(cwds, list) or not cwds:
        return None
    for cwd in cwds + [meta.get("cwd")]:
        info = prov.git_info(cwd) if isinstance(cwd, str) and os.path.isdir(cwd) else None
        roots.add(info["root"] if info else None)
    return meta["cwd"] if len(roots) == 1 and None not in roots else None


def page_file(item):
    """The file name of the page an item names; "" when it names none."""
    page = str(item.get("page") or "")
    return page if not page or page.endswith(".md") else page + ".md"


def names_line(folder, item, piece):
    """Whether the `replaces` or `remove` text `piece` of an item names a line of the wiki `folder`: 2 when it is all of
    one, 1 when it is a part, 0 when it is in none."""
    flat, w = " ".join(piece.split()), core.wiki
    if not folder or not flat:
        return 0
    if item["target"] == "memory":
        entries = [" ".join(e.split()) for e in w.memory_entries(folder)]
        return 2 if flat in entries else int(any(flat in e for e in entries))
    text = w.read(folder, page_file(item))["text"] or "" if item.get("page") else ""
    marks = [page_line_holds(l, flat) for l in text.splitlines()[1:]]
    return 2 if any(equal for _, equal in marks) else int(any(holds for holds, _ in marks) or piece in text)


def reworded(folder, item, piece, text):
    """The whole line that the line of `folder` which `piece` names would become with `text` in its place."""
    if item["target"] == "memory":
        return fragment_text(core.wiki, folder, "memory", piece, text)
    body = core.wiki.read(folder, page_file(item))["text"] or ""
    hits = [l for l in body.splitlines()[1:] if piece in l]
    if len(hits) != 1:
        return text
    whole = _whole_line(body, piece, text)
    if whole:
        return whole[1]
    mark = BULLET.match(hits[0])
    bare = BULLET.sub("", hits[0])
    return (mark.group(0) if mark else "") + bare.replace(piece, BULLET.sub("", text), 1) if piece in bare else text


def not_in_team(folder, item, text):
    """`text` without the lines that the team's wiki `folder` has already, "" when nothing is left to write: only the same
    words count, as one that is merely close may say what differs on this machine."""
    import team
    known = dict((rel, set(prov.norm(l) for l in body.splitlines())) for rel, body in prov.texts(folder).items()
                 if rel == "memory.md" or rel.startswith("pages/"))
    everything = set().union(*known.values())
    if item["target"] == "memory":
        return "" if prov.norm(text) in everything else text
    rel = "pages/" + page_file(item)
    there = set(team.pieces(rel, core.wiki.read(folder, page_file(item))["text"]))
    when = core.wiki.WHEN.match
    rows = [p for p in team.pieces(rel, text) if not (
        p in there if len(p) > 1 else prov.norm(p[0]) in known.get(rel, ()) and not when(p[0].strip()))]
    lines = [l for p in rows for l in p]
    new = [l for p in rows for l in p if l.strip() and not when(l.strip()) and (
        len(p) > 1 or prov.norm(l) not in everything)]
    return NL.join(lines) if new else ""


def route(identity, item, cwd):
    """Where an item of an extraction goes: (the wiki folder, the item as it goes there, why it is kept from the team).
    Every item passes here: only what comes back with the team's folder is written there. `cwd`: the folder the session
    worked in (session_folder). Folder None: nothing is written, as the team has it already (no reason), or as it would
    take out a line of the team's. The reasons: "me", "folder", a kind of share.check, or "review"."""
    target = item.get("target")
    own = wiki_folder(identity, target)
    link = core.team_link(identity) if identity and target in ("memory", "page") else None
    if not link:
        return own, item, None
    import share
    import team  # only for a linked identity
    here = team.eligible(link, cwd)  # first: it drops the roots that are merged
    item, there = dict(item), core.team_wiki(identity)
    text = str(item.get("text") or "").strip()
    removing = not text and bool(item.get("remove"))
    if target == "memory":
        text = " ".join(text.split())
    elif not removing:
        item["page"] = page_file({"page": item.get("page") or slug_page(text)})
        core.wiki.check_name(item["page"])
    piece = str(item["remove"]) if removing else item["replaces"] if isinstance(item.get("replaces"), str) else ""
    mine, theirs = names_line(own, item, piece), names_line(there, item, piece)
    if mine and mine >= theirs or removing and not theirs:
        return own, item, None  # a removal that names no line fails there, as ever
    if theirs and not removing:
        text = reworded(there, item, piece, text)
    ident = core.identities()[identity]
    if item.get("scope") != "team":
        why = "me"
    elif not here:
        why = "folder"
    else:
        found = None if removing else share.check(text)
        if target == "page" and not removing and not found:
            if not there or not os.path.isfile(core.wiki.page_path(there, item["page"])):
                found = share.check_name(item["page"][:-3])  # a new page's name goes out too
            else:
                found = share.check_after(core.wiki.read_text(core.wiki.page_path(there, item["page"])), text)
        why = found[0] if found else None if link.get("auto") is True and there and team.whole(ident) else "review"
    if not why:
        return there, item, None
    if removing:
        return None, item, why
    item.pop("replaces", None)  # an own note changes no line of the team's
    left = not_in_team(there, item, text) if there else text
    return (own, dict(item, text=left), why) if left or not text else (None, dict(item, text=text), None)


def offer_rule(identity, ident, item, cwd, session):
    """A rule the user spoke in a session holds for them at once, in their own rules.md; when it is the team's too and
    may be shared, it waits here for the next sync to propose it. Whether it does. `cwd`: as in route."""
    link, text = core.team_link(identity), " ".join(str(item.get("text") or "").split())
    if not link or item.get("scope") != "team" or text in core.wiki.memory_entries(core.team_wiki(identity), "rules"):
        return False
    import share
    import team  # only for a linked identity
    import teamcmd
    found = share.check(text)
    why = "folder" if not team.eligible(link, cwd) else found[0] if found else None if link.get("auto") is True else "review"
    if why:
        hold_item(ident, dict(item, text=text), why)
        return False
    return teamcmd.want(ident, "add", text, session)


def rule_change(identity, ident, item, cwd, session):
    """A spoken removal or change (`replaces`) of a rule that is the team's, not the user's own: the removal is proposed by
    the next sync, and the team's rule holds until it is merged. None when the item names no rule of the team's, or an own
    one at least as well: it goes on as ever. Else what became of it: "queued", "known" (proposed before), "review" (the
    team's link says the user decides: `rules remove --team` proposes it), or why it is left alone. `cwd`: as in route."""
    link = core.team_link(identity)
    piece = " ".join(str(item.get("replaces") if item.get("text") else item.get("remove") or "").split())
    if not link or not piece:
        return None
    w = core.wiki

    def level(rows):
        return 2 if piece in rows else int(any(piece in e for e in rows))
    theirs = [" ".join(e.split()) for e in w.memory_entries(core.team_wiki(identity), "rules")]
    hits = [e for e in theirs if e == piece] or [e for e in theirs if piece in e]
    if not hits or level([" ".join(e.split()) for e in w.memory_entries(core.identity_wiki_path(identity), "rules")]) >= level(theirs):
        return None
    import team  # only for a linked identity
    import teamcmd
    why = "me" if item.get("scope") != "team" else "folder" if not team.eligible(link, cwd) else \
        "more than one rule of the team holds it" if len(hits) > 1 else None
    if why:
        note("left alone, a rule of the team's (%s): %s" % (why, json.dumps(item, ensure_ascii=False)[:200]))
        return why
    if link.get("auto") is not True:
        teamcmd.want(ident, "remove", hits[0], session, state="review")
        return "review"
    return "queued" if teamcmd.want(ident, "remove", hits[0], session) else "known"


HELD = "the list of lines held back from the team"


def own_texts(identity):
    """The texts of the own notes of a linked identity, for held_gone; None for any other."""
    def read():
        if identity and identity != SHARED and core.team_link(identity):
            return prov.texts(core.identity_wiki_path(identity))
    return aside(HELD, read)


def held_gone(identity, before):
    """The entries of the team's held.json whose lines left the own notes since `before` (own_texts): an undo record keeps
    them, and drop_held takes them off the list. Reads only."""
    after = own_texts(identity) if before is not None else None
    if after is None:
        return []
    import team  # only for a linked identity
    return aside(HELD, team.held_gone, core.identities()[identity], before, after) or []


def drop_held(ident, gone, back=()):
    """Take `gone` (held_gone) off the team's held.json and put `back` what an undo record kept: the last step."""
    if gone or back:
        import team  # only for a linked identity
        aside(HELD, team.change_held, ident, gone, back)


def hold_item(ident, item, why):
    """Note in the team's held.json that the lines of `item` stayed on this machine. Not written, they are in the own
    notes all the same: route decides, not the list."""
    import team
    text = str(item.get("text") or "")
    for l in text.splitlines() if item["target"] == "page" else [text]:
        if l.strip():
            aside(HELD, team.hold, ident, item_rel(item), l, why)


def tracked(folder, info, fn, out=None):
    """`fn()` changes the wiki folder; the provenance records follow the lines it added and removed
    (`info` None: lines gone lose theirs, new ones get none). `out` gets `_key`: the first line added, and
    `_gone`: the keys of the lines it took out (a replaced entry's)."""
    before = prov.texts(folder)
    try:
        return fn()
    finally:
        try:  # a sidecar that cannot be updated neither replaces the markdown's own outcome nor skips the undo record
            got = prov.sync_all(folder, before, prov.texts(folder), info)
            if out is not None and got["added"]:
                out["_key"] = got["added"][0]
            if got["added"]:
                gone = unforget(key_tag(k) for k in got["added"])
                if out is not None and gone:
                    out["_unforgot"] = gone
            if out is not None and got["removed"]:
                out["_gone"] = sorted(got["removed"])
        except Exception as e:  # noqa: BLE001
            note("provenance not updated for %s: %s" % (folder, e))


def remove_item(folder, item, out=None):
    """Take out the one memory entry, or page line, that `remove` names. Returns the text taken out; `out` gets
    `_gone`, the keys of the records it took out (see tracked)."""
    return tracked(folder, None, lambda: _remove_item(folder, item), out)


def _remove_item(folder, item):
    w = core.wiki
    target, piece = item.get("target"), " ".join(str(item.get("remove") or "").split())
    if not piece:
        raise w.WikiError("a removal with an empty `remove`")
    if target != "page":
        gone = w.entry_holding(folder, target, piece)
        w.memory_remove(folder, target, piece, "learn")
        return gone
    page = str(item.get("page") or "")
    page = page if page.endswith(".md") else page + ".md"
    cur = w.read(folder, page)
    if not cur["text"]:
        raise w.WikiError("no page %s" % page)
    lines = cur["text"].splitlines()
    marks = [(i,) + page_line_holds(l, piece) for i, l in enumerate(lines) if i > 0]
    hits, exact = [i for i, holds, _ in marks if holds], [i for i, _, whole in marks if whole]
    hits = exact if len(hits) > 1 and len(exact) == 1 else hits
    if len(hits) != 1:
        raise w.WikiError("`remove` stands on %d lines of %s: it names one line" % (len(hits), page))
    gone = lines[hits[0]].strip()
    rest = lines[:hits[0]] + lines[hits[0] + 1:]
    if not any(l.strip() for l in rest[1:]):  # only the `when:` line is left: the page goes
        w.archive(folder, page, "its last line was removed", "learn")
    else:
        w.write(folder, page, NL.join(rest).rstrip(NL) + NL, cur["base"], "learn", "removed: " + gone)
    return gone.lstrip("-* ").strip()


def page_line_holds(line, piece):
    """(whether page line `line` holds `piece`, whether it is `piece` whole) with spaces collapsed and, for the
    second, its bullet aside: `forget` and a `remove` item pick the one equal line when a piece is on several."""
    flat = " ".join(line.split())
    return piece in flat, BULLET.sub("", flat) == piece


def swap_part(entry, part, text):
    """`text` is the new wording of `part`, a strict piece of `entry` that is much longer than `text`
    (a model sent the fragment, not the whole entry): the entry with the piece swapped, else `text`."""
    flat, want = " ".join(entry.split()), " ".join(part.split())
    if want and want != flat and want in flat and len(text) * 2 < len(flat):
        return flat.replace(want, text, 1)
    return text


def fragment_text(w, folder, target, replaces, text):
    """The entry `memory_patch` writes: `text`, unless `replaces` is a piece of one entry and `text` only its new wording."""
    try:
        entry = w.entry_holding(folder, target, replaces)
    except w.WikiError:
        return text
    return swap_part(entry, replaces, text)


SHARED = "shared"  # the shared wiki, for every identity (`--identity shared`; no identity is named so)


def wiki_folder(identity, target):
    """The wiki an item of `target` goes to: the shared wiki for a `user` item and for `identity` SHARED,
    else the identity's."""
    return core.shared_wiki() if target == "user" or identity == SHARED else core.identity_wiki_path(identity)


ITEM_TARGETS = ("memory", "rules", "user", "page")


def apply_item(identity, item, out=None, info=None, folder=None):
    """One item into the wiki, or into the wiki `folder` (the one `route` gave). Returns the target written, or None when
    it was said already.
    `out` (a dict claudentity owns) gets `_summary` for a page: the line learned.log shows for it, `_key`
    of the line's record, and `_rules_full` when a rule went to memory.md because rules.md is full.
    `info` is what the records say (prov.record)."""
    folder = folder or wiki_folder(identity, item.get("target"))
    newer = said_later(folder, item, (info or {}).get("said"))
    if newer:
        raise core.wiki.WikiError("it was said before the line it would replace (%s, said %s): the newer line stays"
                                  % (newer[0][:80], newer[1]))
    return tracked(folder, info, lambda: _apply_item(folder, item, out), out)


def said_later(folder, item, said):
    """(line, when) when `item` replaces a line that was said after `said` (a session read late must not undo
    what a later one said), else None. A line's time is its record's `said`, else when claudentity learned it."""
    replaces = item.get("replaces") if isinstance(item.get("replaces"), str) else None
    if not said or not replaces:
        return None
    w = core.wiki
    target = item.get("target")
    try:
        if target == "page":
            page = str(item.get("page") or "")
            page = page if not page or page.endswith(".md") else page + ".md"  # the name put_page writes
            text = w.read_text(w.page_path(folder, page)) or "" if page else ""
            hits = [l for l in text.splitlines()[1:] if replaces in l]
            if len(hits) != 1:
                return None
            rel, line = "pages/" + page, hits[0]
        else:
            rel, line = target + ".md", w.entry_holding(folder, target, replaces)
    except w.WikiError:
        return None
    rec = prov.lines(folder).get(prov.key(rel, line)) or {}
    when = str(rec.get("said") or rec.get("learned") or "")
    return (line, when) if when and when > said else None


def _apply_item(folder, item, out=None):
    w = core.wiki
    target = item.get("target")
    text = str(item.get("text") or "").strip()
    if target != "page":
        text = " ".join(text.split())
    if target not in ITEM_TARGETS or not text:
        raise w.WikiError("an item with target %r and text %r" % (target, text[:40]))
    replaces = item.get("replaces") if isinstance(item.get("replaces"), str) and item.get("replaces") else None
    try:
        if target == "page":
            put_page(folder, str(item.get("page") or slug_page(text)), text, replaces, out)
            return target
        if replaces:
            try:
                r = w.memory_patch(folder, target, replaces, fragment_text(w, folder, target, replaces, text), "learn")
            except w.WikiError as e:
                if e.kind != "no_match":
                    raise
                r = w.memory_add(folder, target, text, "learn")
        else:
            r = w.memory_add(folder, target, text, "learn")
        return None if r.get("duplicate") else target
    except w.WikiError as e:
        if e.kind == "dup":
            return None
        if e.kind == "memory_cap" and target == "rules":  # rules.md is the user's to tidy: the rule is kept as a fact
            r = w.memory_add(folder, "memory", text, "learn")
            if out is not None:
                out["_rules_full"] = True
            return None if r.get("duplicate") else "memory"
        if e.kind == "memory_cap":  # user.md full: the topic gets a page instead
            put_page(folder, slug_page(text),
                     "when: notes on %s" % " ".join(text.split()[:4]) + NL + "- " + text, None, out)
            return "page"
        raise


def parse_stamp(text):
    """Seconds since the epoch of a wiki.stamp() text, or None."""
    try:
        return calendar.timegm(time.strptime(str(text), "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def snapshot(identity):
    """{path: text} of the identity's and the shared wiki's .md files (log.md aside)."""
    out = {}
    for folder in ([core.identity_wiki_path(identity)] if identity and identity != SHARED else []) + [core.shared_wiki()]:
        for root, _, names in os.walk(folder):
            for n in names:
                if n.endswith(".md") and n != "log.md":
                    path = os.path.join(root, n)
                    out[path] = core.wiki.read_text(path)
    return out


def undo_dir():
    return os.path.join(learn_dir(), "undo")


def undo_rel(path, base):
    """`path` as an undo record keeps it: relative to `base`, the wiki folder of the record's identity (a shared wiki
    file is `../../shared/...`), so the record holds for that identity under any name."""
    return os.path.relpath(path, base).replace("\\", "/")


def undo_abs(rel, base):
    return os.path.normpath(os.path.join(base, rel))


def save_undo(ident, base, session, before, after, facts, meta=None, extra=None):
    """One record per extraction (or forget) that changed a wiki, by the id of its identity (`ident`; SHARED for the
    shared wiki): each file's text before and after, its path relative to that identity's wiki folder `base`
    (undo_rel), so `claudentity undo` puts it back exactly (or refuses when a file is not as the extraction left it).
    `extra`: what forget_links took ("journal", "forgot"), "forget" for a forget's record, "held": the
    entries of held.json whose lines it took out, and "team": the change of the team's wiki (team.change), which is undone
    line by line, as others change it too."""
    files = dict((undo_rel(p, base), {"before": before.get(p), "after": after.get(p)})
                 for p in set(before) | set(after) if before.get(p) != after.get(p))
    if files or (extra or {}).get("team"):
        rec = {"time": core.wiki.stamp(), "identity": ident, "session": session, "files": files, "facts": facts}
        if meta:  # the sidecar's change by key: undo does not need the sidecar to be as it was left
            rec["meta"] = dict((undo_rel(folder, base), d) for folder, d in meta.items())
        rec.update(dict((k, v) for k, v in (extra or {}).items() if v))
        write_undo(ident, rec, session)


def write_undo(ident, rec, session=None):
    """Write undo record `rec` of the identity with id `ident`, keeping its newest UNDO_KEEP."""
    os.makedirs(undo_dir(), exist_ok=True)
    stamp = int(time.time() * 1000)
    while True:  # sorted by time; two in one millisecond differ by the counter
        path = os.path.join(undo_dir(), "%013d-%s.json" % (stamp, safe_name(session or "x")))
        if not os.path.exists(path):
            break
        stamp += 1
    core.write_json_atomic(path, rec)
    mine = [n for n in sorted(os.listdir(undo_dir())) if core.user_json(os.path.join(undo_dir(), n)).get("identity") == ident]
    for n in mine[:-UNDO_KEEP]:
        try:
            os.remove(os.path.join(undo_dir(), n))
        except OSError:
            pass


def undone_record(ident, key):
    """The provenance record of the line with `key` that the newest undo record of the identity with id `ident` kept, or None."""
    folder = undo_dir()
    for n in sorted(os.listdir(folder), reverse=True) if os.path.isdir(folder) else ():
        rec = core.user_json(os.path.join(folder, n))
        if rec.get("identity") != ident:
            continue
        rows = [d.get("removed") or {} for d in (rec.get("meta") or {}).values()]
        rows += [{key: r} for rel, line, r in (rec.get("team") or {}).get("removed") or () if prov.key(rel, line) == key]
        for r in rows:
            if isinstance(r.get(key), dict):
                return r[key]
    return None


def safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(text))[:64]


def notice_path(session, kind="notice"):
    return os.path.join(learn_dir(), "%s-%s" % (kind, safe_name(session)))


def set_notice(session, text):
    """The learned line's one-time text for a session: a file of its own, so it never races the session record's offset."""
    os.makedirs(learn_dir(), exist_ok=True)
    for kind, body in (("notice", text), ("noticed", "")):
        with io.open(notice_path(session, kind), "w", encoding="utf-8", newline="\n") as f:
            f.write(body)


def tell(session, text):
    """The learned line's one-time text for a session, which (unlike set_notice) leaves its first fact's notice to come."""
    try:
        os.makedirs(learn_dir(), exist_ok=True)
        with io.open(notice_path(session), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except (IOError, OSError):
        pass


def failed_path():
    return os.path.join(learn_dir(), "failed.json")


EXPIRED = re.compile(r"\b(login|session|token)\b[^.\n]{0,20}\bexpired\b", re.I)


def set_failed(error, began=None, missing=False):
    """The newest extraction's failure (None: it answered), for `learn status` and the learned line of later sessions:
    a learner that fails every time (a model claude does not know, a lost login) must not stay silent. `began`: when the
    failed one began: not kept when another has worked since. `missing`: claude was not there; `since` is when that began,
    with no extraction that worked, or failed in another way, in between."""
    now = time.time()
    try:
        with core.locked("failed", 10):
            if error is None:
                core.write_json_atomic(failed_path(), {"worked": now})
                return
            old = core.user_json(failed_path())
            if began is not None and began <= float(old.get("worked") or 0) <= now:
                return
            rec = {"at": core.wiki.stamp(), "error": first_line(error)}
            if EXPIRED.search(error):
                rec["untold"] = True  # Claude Code asks for the login itself
            if missing:
                rec.update(since=old.get("since") or now, last=now)
            core.write_json_atomic(failed_path(), rec)
    except (IOError, OSError, TypeError, ValueError, core.StateError):
        pass


def last_failure():
    rec = core.user_json(failed_path())
    return rec if rec.get("error") else None


def failure_notice(session):
    """"learning failed: ..." once per session for the newest failure, else "". A claude that was not there is most
    likely one that updates itself, and there is nothing to do for the user: told once it is so for STUCK_AFTER."""
    rec = last_failure()
    if not rec or rec.get("untold") or rec.get("since") and rec.get("last", 0) - rec["since"] < STUCK_AFTER:
        return ""
    marker = notice_path(session, "failnoticed")
    if core.wiki.read_text(marker) == rec.get("at"):
        return ""
    try:
        with io.open(marker, "w", encoding="utf-8", newline="\n") as f:
            f.write(str(rec.get("at")))
    except (IOError, OSError):
        return ""
    return u"learning failed: %s (claudentity learn status)" % first_line(rec["error"], 80)  # one row above the prompt


def take_notice(session):
    path = notice_path(session)
    try:
        with io.open(path, encoding="utf-8") as f:
            text = f.read().strip()
        os.remove(path)
        return text
    except (IOError, OSError):
        return ""

COST_LOG_MAX = 256 * 1024  # bytes of cost.log kept (some two thousand extractions); its older half goes


def cost_path():
    return os.path.join(learn_dir(), "cost.log")


def add_cost(session, cost):
    """One line in learn/cost.log: what an extraction's model call cost. Over COST_LOG_MAX, only its newer half stays."""
    if not cost:
        return
    os.makedirs(learn_dir(), exist_ok=True)
    with core.locked("cost", 10):  # an append of another extractor must not fall between the trim's read and write
        with io.open(cost_path(), "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"time": core.wiki.stamp(), "session": session, "cost": cost}) + u"\n")
        if os.path.getsize(cost_path()) > COST_LOG_MAX:
            with io.open(cost_path(), "rb") as f:
                f.seek(-(COST_LOG_MAX // 2), os.SEEK_END)
                tail = f.read()
            files.write_text_atomic(cost_path(), tail[tail.find(b"\n") + 1:])


def cost_sum(counts):
    """What the extractions whose cost.log row `counts` says yes to cost: the log's end only (it is bounded anyway)."""
    total = 0.0
    try:
        with io.open(cost_path(), "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - COST_LOG_MAX))
            data = f.read()
    except (IOError, OSError):
        return 0.0
    for l in data.split(b"\n"):
        try:
            r = json.loads(l.decode("utf-8"))
            if counts(r):
                total += float(r.get("cost") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
    return round(total, 4)


def cost_today():
    """What today's extractions cost, every session's together."""
    today = time.strftime("%Y-%m-%d")
    return cost_sum(lambda r: same_local_day(r.get("time"), today))


def cost_of_session(session):
    """What one session's extractions cost, on whatever day they ran."""
    return cost_sum(lambda r: r.get("session") == session)


EVIDENCE = prov.EVIDENCE[:2]  # what an item may claim: the user said it, or the session observed it


def item_info(entry, item, repo):
    """What the records of one item say: the entry's session and meta, and the item's own evidence, files and
    commands (a value of the wrong type is dropped). A user item gets no files: it is a preference."""
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    info = {"source": "extract", "session": entry.get("session"), "cwd": meta.get("cwd"), "repo": repo,
            "paths": meta.get("paths") if isinstance(meta.get("paths"), list) else [],
            "evidence": item.get("evidence") if item.get("evidence") in EVIDENCE else "unknown",
            "files": item.get("files") if isinstance(item.get("files"), list) else [],
            "commands": item.get("commands") if isinstance(item.get("commands"), list) else [],
            "anchor": item.get("target") != "user"}
    if said_stamp(meta.get("said")):
        info["said"] = meta["said"]
    return info


def lines_now(folders):
    return dict((f, dict(prov.lines(f))) for f in folders)


def team_signer(entry):
    """The git user name that goes on the team's forgotten list with what this extraction removes there, or None when it
    removes nothing of a team's. Before the records lock: it runs git."""
    items = [i for i in entry.get("items") or [] if isinstance(i, dict) and i.get("remove") and i.get("scope") == "team"]
    name = core.identity_name(entry.get("identity")) if items else None
    if not name or not core.team_wiki(name):
        return None
    import team  # only for a linked identity
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    return team.user_name(session_folder(meta) or ".")


def apply_entry(entry):
    use_lock()
    by = aside("the name for the team's forgotten list", team_signer, entry)
    with core.locked():
        ids = core.identities(strict=True)  # two folders with one id: the queue file waits until one is fixed
        known = set(ids)
        identity = choose_identity(ids, entry)  # its name: the folder cannot move while the records lock is held
        ident = ids[identity] if identity else None
        before, facts = snapshot(identity), []
        folders = ([core.identity_wiki_path(identity)] if identity else []) + [core.shared_wiki()]
        lines_before = lines_now(folders)
        own_before = own_texts(identity)
        there = core.team_wiki(identity) if identity else None  # its change is recorded line by line, not by `folders`
        team_before = (prov.texts(there), core.wiki.load_meta(there)["lines"]) if there else None
        meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
        repo = prov.git_info(meta["cwd"]) if isinstance(meta.get("cwd"), str) and meta["cwd"] else None
        cwd = session_folder(meta) if there else None
        agent = (basic.read_session(entry.get("session")) or {}).get("agent")
        removals, rules_full = 0, False
        since, gone_labels = forgotten_since(ident, meta), set()
        labels, links = {}, {"journal": [], "forgot": [], "unforgot": []}  # the answer's own tags; what it took
        for item in entry.get("items") or []:
            if not isinstance(item, dict):
                continue
            item.pop("_summary", None)  # the log line is claudentity's: a model's own is never used
            if item.get("remove") and item.get("text") and not item.get("replaces"):
                item["replaces"] = item["remove"]  # remove + text: the text takes the removed line's place
            removing = bool(item.get("remove")) and not item.get("text")
            if removing:
                removals += 1
                if removals > MAX_REMOVALS:
                    note("dropped, over %d removals in one extraction: %s"
                         % (MAX_REMOVALS, json.dumps(item, ensure_ascii=False)[:200]))
                    continue
            if item.get("target") == "rules" and item.get("evidence") != "user":
                item["target"] = "memory"  # only what the user said binds every session; the rest is a fact
            if agent and item.get("target") == "user":
                note("dropped, a user fact from an agent's transcript: %s"
                     % json.dumps(item, ensure_ascii=False)[:200])
                continue
            who = SHARED if item.get("target") == "user" else identity  # SHARED is "shared" too
            if not identity and item.get("target") != "user":
                note("dropped, no identity for session %s: %s" % (entry.get("session"), json.dumps(item, ensure_ascii=False)[:200]))
                continue
            if not removing:
                item, lost = without_forgotten(item, since)
                if lost:
                    note("dropped, forgotten after it was said: %s" % json.dumps(lost, ensure_ascii=False)[:200])
                if item:  # what it brings back by name is taught again, for the journal too
                    since["tags"] -= set(unforget_tags(item.get("unforgets")))
                else:
                    gone_labels.update(t for t in [lost.get("tag")] if isinstance(t, str))
                    continue
            extra, why = {}, None
            if there and who != SHARED and item.get("target") == "rules" and (removing or isinstance(item.get("replaces"), str)):
                took = aside("proposing a change of the team's rules", rule_change, identity, ident, item, cwd, entry.get("session"))
                if took == "queued":
                    _changed[identity] = cwd
                if took and removing:
                    continue
                if took:  # the new rule is the user's at once, and offered to the team as any other
                    item = dict(item)
                    item.pop("replaces")
            try:
                folder, item, why = route(identity, item, cwd)
                if folder is None:
                    if removing:
                        note("left alone, a line of the team's (%s): %s"
                             % (why, json.dumps(item, ensure_ascii=False)[:200]))
                    elif isinstance(item.get("tag"), str) and held_key(there, item):
                        labels[item["tag"]] = key_tag(held_key(there, item))
                    continue
                if removing:
                    if item.get("target") not in ITEM_TARGETS:
                        raise core.wiki.WikiError("a removal with target %r" % item.get("target"))
                    newer = said_later(folder, dict(item, replaces=item["remove"]), (meta or {}).get("said"))
                    if newer:
                        raise core.wiki.WikiError("it was said before the line it would remove (%s, said %s)"
                                                  % (newer[0][:80], newer[1]))
                    gone = remove_item(folder, item, extra)
                    done = item["target"]
                    if isinstance(gone, str) and gone.strip():
                        if folder == there:
                            extra["_gone"] = extra.get("_gone") or [prov.key(item_rel(item), gone)]
                            took = forget_links(ident, team_owner(ident), item_rel(item), gone, extra["_gone"])
                            took["forgot"][0][1].update(tag=key_tag(extra["_gone"][0]), by=by)
                            set_forgotten([(owner, f, True) for owner, f in took["forgot"]])
                        else:
                            took = forget_links(ident, wiki_owner(ident, folder), item_rel(item), gone, extra.get("_gone"),
                                                when=meta["said"] if said_stamp(meta.get("said")) else None)
                        links["journal"] += took["journal"]
                        links["forgot"] += took["forgot"]
                else:
                    done = apply_item(identity, item, extra, item_info(entry, item, repo), folder)
                    if done and why:
                        hold_item(ident, item, why)
                    if there and who != SHARED and item.get("target") == "rules" and not extra.get("_rules_full"):
                        if aside("proposing a rule to the team", offer_rule, identity, ident, item, cwd, entry.get("session")):
                            _changed[identity] = cwd
            except core.wiki.WikiError as e:
                if why == "secret":  # no wiki takes it: the list says so, without the text
                    hold_item(ident, item, why)
                note("dropped for %s: %s: %s" % (who, first_line(e), json.dumps(item, ensure_ascii=False)[:200]))
                continue
            except core.StateError:
                raise
            except Exception as e:  # one bad item never stops the rest
                note("failed for %s: %s: %s" % (who, e, json.dumps(item, ensure_ascii=False)[:200]))
                continue
            if extra.get("_rules_full"):
                rules_full = True
            links["unforgot"] += extra.get("_unforgot") or []  # a forgotten line written again
            if done and not removing and item.get("unforgets") and not agent:  # the user taught a forgotten fact again
                links["unforgot"] += unforget(unforget_tags(item["unforgets"]),
                                              team_owner(ident) if folder == there else None)
            if not removing and isinstance(item.get("tag"), str):
                held = extra.get("_key") if done else held_key(folder, item)  # a line the wiki held: its tag
                if held:
                    labels[item["tag"]] = key_tag(held)
            if done:
                # by the identity's id: its rows stay its own under any name
                row = {"time": core.wiki.stamp(), "identity": SHARED if who == SHARED else ident,
                       "session": entry.get("session"), "target": done,
                       "text": " ".join(str(item.get("text") or "").split())}
                if folder == there:
                    row["wiki"] = TEAM
                if extra.get("_summary"):  # a page: one line, not its flattened body
                    row["text"] = extra["_summary"]
                if extra.get("_line"):  # what `claudentity forget` matches
                    row["forget"] = extra["_line"]
                if extra.get("_key"):  # the line's record in the wiki's .meta.json (`claudentity why`)
                    row["key"] = extra["_key"]
                if extra.get("_gone"):  # the lines it replaced or removed leave the learned lists
                    row["replaces"] = extra["_gone"]
                if removing:  # the text says it, for the learned line and the sessions that show only text
                    row.update(action="remove", text="removed: " + " ".join(gone.split()))
                else:
                    facts.append(row["text"])
                aside(LEARNED, log_learned, row)
        session = entry.get("session")
        undo_meta = {}
        for folder in folders:
            try:
                prov.prune_folder(folder)  # records of lines a person edited or removed by hand
                added, removed = prov.diff_lines(lines_before[folder], prov.lines(folder))
            except (IOError, OSError, ValueError) as e:
                note("provenance of %s not updated: %s" % (folder, e))
                continue
            if added or removed:
                undo_meta[folder] = {"added": added, "removed": removed}
        if there:
            import team  # only for a linked identity
            links["team"] = team.change(team_before[0], prov.texts(there), team_before[1],
                                        core.wiki.load_meta(there)["lines"], [f["tag"] for _, f in links["forgot"]])
            if links["team"]:
                _changed[identity] = cwd
        links["held"] = held_gone(identity, own_before)
        save_undo(ident or SHARED, folders[0], session, before, snapshot(identity), facts, undo_meta, links)  # unbound: `undo --identity shared`
        said = parse_stamp(meta.get("said"))
        late = said if said is not None and time.time() - said > CATCH_UP_IDLE else None  # read late: dated when it was done
        entry["journal"] = [l for l in entry.get("journal") or [] if isinstance(l, str) and not (
            line_tags(l) & (since["tags"] | gone_labels) or since["texts"].get(whole_fact(l)) in since["tags"])]
        aside("the journal", write_journal, ident, entry, late, labels)
        drop_held(ident, links["held"])
        rec = basic.read_session(session) if session else None
        if rec and rules_full:
            set_notice(session, "rules.md of %s is full (%d characters): a new rule was kept in memory.md. "
                                "Tidy the rules with /claudentity:memory rules" % (identity or "the shared wiki", core.wiki.RULES_CHARS))
        elif rec and identity:  # the learned line says it once: a new identity, else the session's first fact
            created = identity not in known
            if created or (facts and not os.path.exists(notice_path(session, "noticed"))):
                notice = ("new identity %s: %s" % (identity, core.wiki.soul_about(core.identity_wiki_path(identity)) or "") if created
                          else facts[0])
                set_notice(session, notice)
    if facts:  # after the records lock: encoding every line once embeddings are new takes long, and forget waits for it
        warm_vectors(identity)


# ---------------------------------------------------------------- the journal

JOURNAL_LINE = 300  # characters of one journal line
JOURNAL_NONE = "_unbound"  # the journal folder of sessions bound to no identity


def journal_dir(ident=None):
    """The journal folder of the identity with id `ident` (None: of the sessions bound to no identity)."""
    return os.path.join(core.claudentity_home(), "journal", ident or JOURNAL_NONE)


def journal_days():
    try:
        return max(0, int(settings().get("journal_days") or 0))
    except (TypeError, ValueError):
        return 0


TAG = re.compile(r"\s*\[f:([^\]\s]*)\]")
FACT_TAG = re.compile(r"^[0-9a-f]{8}$")


def fact_tag(rel, line):
    """The tag of wiki line `line` of file `rel` (`memory.md`, `pages/x.md`): the first 8 hex characters of its
    provenance key. A journal line that rests on the fact ends with `[f:<tag>]`; forget follows it."""
    return prov.key(rel, line).split("#", 1)[1][:8]


def key_tag(key):
    """The tag of the line with provenance key `key` (`rel#hex`)."""
    return str(key).split("#", 1)[-1][:8]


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
    `learn.journal_days` go. Returns the file written, or None."""
    lines = [l for l in entry.get("journal") or [] if isinstance(l, str) and l.strip()][:3]
    days = journal_days()
    if not lines or not days:
        return None
    body = NL.join("- " + journal_line(l, labels or {}) for l in lines)
    try:
        core.wiki.scan(NL.join(lines))  # before a line is cut: a piece of a secret has no form
    except core.wiki.WikiError as e:
        note("journal of %s dropped: %s" % (entry.get("session"), first_line(e)))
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
    return parse_stamp(re.sub(r"\.\d{3}Z$", "Z", at)) if at else None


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


# ---------------------------------------------------------------- rules.md: the standing rules

def cmd_rules(args):
    """`claudentity rules [add <text> | remove <piece>] [--identity <identity>]`: the rules every session of the identity is shown whole
    (`--identity shared`: the shared wiki's, for every identity). `--team`: teamcmd.cmd_team_rule."""
    if args.team:
        import teamcmd
        return teamcmd.cmd_team_rule(args)
    identity = pick_identity(args.identity)
    if not identity:
        return 1
    folder = wiki_folder(identity, "rules")
    w = core.wiki
    if args.action in ("add", "remove"):
        text = " ".join(" ".join(args.text).split())
        if not text:
            return core.fail("say the rule: claudentity rules %s \"<text>\"" % args.action)
        use_lock()
        try:
            with core.locked():
                if record_id(identity) is None:
                    return core.fail("no identity %s" % identity)
                if args.action == "add":
                    done = tracked(folder, {"source": "extract", "evidence": "user"},
                                   lambda: w.memory_add(folder, "rules", text, "user", dup_ok=True))
                else:
                    gone = w.entry_holding(folder, "rules", text)
                    done = tracked(folder, None, lambda: w.memory_remove(folder, "rules", text, "user"))
                    # an earlier session that is read later must not bring it back; `rules add` takes it off the list
                    set_forgotten([(record_id(identity), {"text": gone, "tag": fact_tag("rules.md", gone), "rel": "rules.md"}, True)])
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


def apply_queue():
    """Every queued extraction, oldest first, under one curator lock. A held lock leaves the files
    to the curator that holds it, which lists the queue again once it unlocks: a file written
    while it worked is not missed (bounded passes)."""
    skipped = set()
    for _ in range(5):
        if not core.try_lock("learn-apply"):
            return 0
        try:
            apply_files(skipped)
        finally:
            core.unlock("learn-apply")
        if not queued(skipped):
            break
    return 0


def queued(skipped=()):
    try:
        return sorted(n for n in os.listdir(queue_dir()) if n.endswith(".json") and n not in skipped)
    except OSError:
        return []


def apply_files(skipped):
    for name in queued(skipped):
        path = os.path.join(queue_dir(), name)
        try:
            with io.open(path, encoding="utf-8") as f:
                entry = json.load(f)
            if isinstance(entry, dict):
                apply_entry(entry)
        except (IOError, OSError, ValueError) as e:
            note("unreadable queue file %s: %s" % (name, e))
        except core.StateError as e:
            note("kept %s: %s" % (name, e))
            skipped.add(name)
            continue
        except Exception as e:  # a file that cannot be applied is set aside: it never blocks the next runs
            note("set aside %s in queue/bad: %s" % (name, e))
            try:
                bad = os.path.join(queue_dir(), "bad")
                os.makedirs(bad, exist_ok=True)
                files.replace_file(path, os.path.join(bad, name))
            except OSError:
                skipped.add(name)
            continue
        try:
            os.remove(path)
        except OSError:
            skipped.add(name)


# ---------------------------------------------------------------- share: export, import, seed

BUNDLE = "claudentity-identity-bundle"
BUNDLE_MAX = 1000000  # characters of a bundle file claudentity reads
SEED_FILES = 40  # files of a memory folder one seed reads
MAX_PAGES = 50  # pages, and memory or user entries, one import may hold
MAX_ENTRIES = 100


def cmd_export(args):
    """`identity export`: one JSON bundle of the identity's soul, memory entries and pages (not log.md, not user.md)."""
    w = core.wiki
    folder = core.identity_wiki_path(args.name)
    if args.name not in core.identities():
        # seen live: after a home move, config's wiki_path named another place and the bundle came out empty
        return core.fail("no identity %s: no folder %s. Is config.json's wiki_path the right folder? Nothing exported"
                         % (args.name, folder.replace("\\", "/")))
    soul = w.soul_about(folder) or ""
    folder, problem = export_folder(args.name)
    if problem:
        return core.fail(problem)
    if getattr(args, "agents_md", False):
        return export_agents_md(args, folder, soul)
    bundle = {"format": BUNDLE, "version": 2, "name": args.name, "soul": soul,
              "memory": w.memory_entries(folder, "memory"), "rules": w.memory_entries(folder, "rules"),
              "pages": dict((n, w.read(folder, n)["text"]) for n in w.pages(folder))}
    if not getattr(args, "no_provenance", False):
        bundle["provenance"] = bundle_provenance(folder)
    text = json.dumps(bundle, ensure_ascii=False, indent=2, sort_keys=True) + NL
    if not bundle["soul"] and not bundle["memory"] and not bundle["rules"] and not bundle["pages"]:
        sys.stderr.write("warning: identity %s's wiki at %s is empty: the bundle holds nothing\n"
                         % (args.name, folder.replace("\\", "/")))
    return write_export(args, text, {"memory": len(bundle["memory"]), "pages": len(bundle["pages"])})


def export_folder(name):
    """(the wiki folder an export of identity `name` is made from, None), or (None, why there is none). An export is made
    for other people: a linked identity's holds its team's wiki, never the user's own notes, which may name this
    machine's ports and paths; how many those are is said on stderr. A .team that cannot be read holds them back too."""
    w, own = core.wiki, core.identity_wiki_path(name)
    if not os.path.exists(os.path.join(own, core.TEAM_FILE)):
        return own, None
    team = core.team_wiki(name)
    if not team:
        return None, ("identity %s is linked to a team, but the team's wiki is not on this machine, or the link in %s "
                      "cannot be read. Its own notes are not exported. Nothing exported"
                      % (name, os.path.join(own, core.TEAM_FILE).replace("\\", "/")))
    notes, rules = len(w.memory_entries(own, "memory")) + len(w.pages(own)), len(w.memory_entries(own, "rules"))
    sys.stderr.write("left out %d own note%s and %d own rule%s of identity %s: they stay on this machine\n"
                     % (notes, "" if notes == 1 else "s", rules, "" if rules == 1 else "s", name))
    return team, None


def export_agents_md(args, folder, soul):
    """`identity export --agents-md`: the identity's soul, memory and pages as one AGENTS.md-style markdown file, for agents that
    read AGENTS.md (Codex, Cursor and others). Plain text only: no provenance, no claudentity instructions."""
    w = core.wiki
    parts = ["# %s" % args.name, "", soul, "",
             "Kept by claudentity (identity memory for coding agents). Edit it in claudentity, not here: a new export replaces this file.", ""]
    rules, memory = w.memory_entries(folder, "rules"), w.memory_entries(folder, "memory")
    if rules:
        parts += ["## Rules (always follow)", ""] + ["- " + " ".join(e.split()) for e in rules] + [""]
    if memory:
        parts += ["## Facts", ""] + ["- " + " ".join(e.split()) for e in memory] + [""]
    for n in w.pages(folder):
        body = (w.read(folder, n)["text"] or "").strip()
        if body:
            lines = body.splitlines()
            head = lines[0][5:].strip() if lines[0].startswith("when:") else ""
            parts += ["## %s" % n[:-3].replace("-", " "), ""] + (["Read when: " + head, ""] if head else []) + \
                     [l for l in (lines[1:] if head else lines)] + [""]
    text = NL.join(parts).rstrip() + NL
    return write_export(args, text, {"format": "agents-md", "memory": len(memory), "pages": len(w.pages(folder))})


def write_export(args, text, counts):
    """`text` to stdout, or to `--output` and then one JSON line: the identity, the file and `counts`."""
    if not args.output:
        sys.stdout.write(text)
        return 0
    try:
        with io.open(args.output, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except (IOError, OSError) as e:
        return core.fail("cannot write %s: %s" % (args.output, e))
    print(json.dumps(dict({"name": args.name, "file": args.output}, **counts), ensure_ascii=False))
    return 0


def bundle_provenance(folder):
    """[{"target": memory|page, "page"?, "text", ...record}] for the memory entries and page lines of the
    identity's wiki that have a record (hand-written lines have none)."""
    have, out = prov.lines(folder), []
    for rel, text in sorted(prov.texts(folder).items()):
        if rel == "user.md":
            continue
        for k, line in prov.lines_of(rel, text).items():
            rec = have.get(k)
            if isinstance(rec, dict):
                where = {"target": rel[:-3]} if rel in ("memory.md", "rules.md") else {"target": "page", "page": rel[6:]}
                out.append(dict(prov.exported(rec), text=line, **where))
    return out


def bundle_provenance_items(bundle):
    """[(rel, text, provenance)] a bundle's `provenance` names; whatever is not a well-formed row is dropped."""
    rows = bundle.get("provenance")
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("text"), str) or not r["text"].strip():
            continue
        if r.get("target") in ("memory", "rules"):
            out.append((r["target"] + ".md", r["text"], r))
        elif r.get("target") == "page" and isinstance(r.get("page"), str):
            name = r["page"] if r["page"].endswith(".md") else r["page"] + ".md"
            if core.wiki.PAGE.match(name) and name not in core.wiki.TOP:  # the names wiki.check_name lets through
                out.append(("pages/" + name, r["text"], r))
    return out[:MAX_ENTRIES * 10]


def read_bundle(path):
    """The bundle in `path` (`-` is stdin, read as bytes: the console's encoding is not the file's) as a dict;
    ValueError says why it is not one. Nothing in it is trusted yet."""
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(BUNDLE_MAX + 1)
        else:
            with io.open(path, "rb") as f:
                raw = f.read(BUNDLE_MAX + 1)
        text = raw.decode("utf-8-sig")
    except (IOError, OSError, UnicodeError) as e:
        raise ValueError("cannot read %s: %s" % (path, e))
    if len(raw) > BUNDLE_MAX:
        raise ValueError("%s is over %d bytes" % (path, BUNDLE_MAX))
    try:
        bundle = json.loads(text)
    except ValueError:
        raise ValueError("%s is not a claudentity identity bundle (not JSON)" % path)
    if not isinstance(bundle, dict) or bundle.get("format") != BUNDLE:
        raise ValueError("%s is not a claudentity identity bundle" % path)
    return bundle


def bundle_items(bundle):
    """The curator's items for a bundle's memory entries and pages; whatever is not a string is dropped."""
    items = []
    for target in ("rules", "memory"):  # a bundle from before rules.md has none
        got = bundle.get(target)
        items += [{"target": target, "text": e} for e in got if isinstance(e, str) and e.strip()] \
            if isinstance(got, list) else []
    pages = bundle.get("pages")
    for name, text in sorted(pages.items()) if isinstance(pages, dict) else []:
        if isinstance(text, str) and text.strip():
            items.append({"target": "page", "page": name, "text": text})
    return items


def too_many(items):
    """Why an import holds too much (each item costs the wiki a scan of everything it holds), or None."""
    pages = len([i for i in items if isinstance(i, dict) and i.get("target") == "page"])
    lines = len(items) - pages
    if pages > MAX_PAGES or lines > MAX_ENTRIES:
        return ("too much to import at once: %d pages (at most %d) and %d memory or user entries (at most %d)"
                % (pages, MAX_PAGES, lines, MAX_ENTRIES))
    return None


def apply_items(identity, items, info=None):
    """Each item through the curator's own `apply_item` (caps, duplicates, injection scan), the records lock held
    for one item at a time. Returns (written, refused): rows {target, text} and {reason, item}. A line the
    wiki holds already is neither."""
    written, refused = [], []
    use_lock()
    for item in items:
        if not isinstance(item, dict) or item.get("remove") or item.get("replaces"):
            continue  # an import only adds
        out = {}
        try:
            with core.locked():
                if identity and identity not in core.identities():
                    raise core.wiki.WikiError("identity %s was removed meanwhile" % identity)
                done = apply_item(identity, item, out, info)
        except Exception as e:  # one bad item never leaves the rest unreported
            refused.append({"reason": first_line(e), "item": " ".join(str(item.get("text") or "").split())[:100]})
            continue
        if done:
            text = out.get("_summary") or " ".join(str(item.get("text") or "").split())
            written.append({"target": done, "text": text[:120]})
    return written, refused


def report(identity, created, items, written, refused, notes=None):
    if identity and (written or created):
        core.wiki.log(core.identity_wiki_path(identity), "import", "%d written, %d refused" % (len(written), len(refused)))
    out = {"name": identity, "created": created, "soul": core.wiki.soul_about(core.identity_wiki_path(identity)) if identity else None,
           "written": written, "refused": refused, "already_known": len(items) - len(written) - len(refused)}
    if notes:
        out["source_notes"] = notes
    print(json.dumps(out, ensure_ascii=False))
    return 0


def identity_for_import(ids, name, about):
    """(name, created, None) for the identity an import goes to, made when it is new; else (None, False, why not).
    The lock is held. Nothing is made when the soul would be refused."""
    name = norm_name(name)
    problem = core.identity_name_problem(name)
    if problem:
        return None, False, problem
    if name in ids:
        return name, False, None
    problem = core.about_problem(about)
    if problem:
        return None, False, problem
    try:
        core.wiki.scan(" ".join(about.split()))
    except core.wiki.WikiError as e:
        return None, False, str(e)
    if not create_identity(ids, {"name": name, "about": about}):
        return None, False, "cannot make identity %s: see learn/curator.log" % name
    return name, True, None


def cmd_import_bundle(args):
    try:
        bundle = read_bundle(args.file)
    except ValueError as e:
        return core.fail(str(e))
    items = bundle_items(bundle)
    if too_many(items):
        return core.fail(too_many(items))
    demoted = []
    if not getattr(args, "keep_rules", False):  # a bundle may be anyone's: its rules bind no session unless asked
        for i in items:
            if i.get("target") == "rules":
                i["target"] = "memory"
                demoted.append(i["text"])
    name = args.as_name or bundle.get("name")
    soul = bundle.get("soul") if isinstance(bundle.get("soul"), str) else ""
    with core.locked():
        identity, created, problem = identity_for_import(core.identities(), name if isinstance(name, str) else "", soul)
    if problem:
        return core.fail(problem)
    written, refused = apply_items(identity, items, {"source": "import", "evidence": "unknown", "anchor": False})
    try:
        with core.locked():
            prov.attach(core.identity_wiki_path(identity), bundle_provenance_items(bundle))
    except (IOError, OSError, ValueError) as e:
        note("provenance of the import not attached: %s" % e)
    return report(identity, created, items, written, refused, notes=[
        "%d rule(s) of the bundle kept as facts, not rules: import with --keep-rules when the bundle is yours, or add "
        "a rule with `claudentity rules add`" % len(demoted)] if demoted else None)


def seed_text(path):
    """(the notes in a file or a memory folder, MEMORY.md first, each under `### <file>` and cut at CAP_CHARS;
    what was cut or replaced). A folder's links and non-files are skipped."""
    notes = []
    if os.path.isdir(path):
        names = sorted((n for n in os.listdir(path) if n.lower().endswith(".md")),
                       key=lambda n: (n != "MEMORY.md", n))
        files = [(n, os.path.join(path, n)) for n in names]
        files = [(n, p) for n, p in files if os.path.isfile(p) and not os.path.islink(p)][:SEED_FILES]
    else:
        files = [(os.path.basename(path), path)]
    parts, used = [], 0
    for n, p in files:
        if used >= CAP_CHARS:
            notes.append("%s and later files left out (over %d characters)" % (n, CAP_CHARS))
            break
        with io.open(p, encoding="utf-8-sig", errors="replace") as f:
            body = f.read(CAP_CHARS + 1)
        if len(body) > CAP_CHARS:
            body = body[:CAP_CHARS]
            notes.append("%s cut at %d characters" % (n, CAP_CHARS))
        if u"�" in body:
            notes.append("%s is not valid UTF-8: some characters were replaced" % n)
        if body.strip():
            parts.append("### %s\n\n%s" % (n, body.strip()))
            used += len(body)
    return (NL + NL).join(parts)[:CAP_CHARS], notes


GIT_SINCE = "180 days ago"
GIT_COMMITS = 400  # commit messages one seed reads at most (newest first)


def git_text(repo, since=None):
    """(the repository's commit messages, newest first, under `### git log of <name>` and cut at CAP_CHARS; notes).
    Messages only, never diffs, and no merge commits. Raises OSError when `repo` is no git repository."""
    p = core.run_timed(["git", "-c", "core.quotepath=off", "-C", repo, "log", "--no-merges", "-n", str(GIT_COMMITS),
                        "--since=" + (since or GIT_SINCE), "--date=short", "--format=%h %ad %s%n%b%x00"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if core.timed_out(p) or p.returncode != 0:
        raise OSError(first_line(p.stderr.decode("utf-8", "replace")) or "git log failed")
    commits = [c.strip()
               for c in p.stdout.decode("utf-8", "replace").split("\0") if c.strip()]
    notes, parts, used = [], [], 0
    for c in commits:
        if used + len(c) > CAP_CHARS:
            notes.append("older commits left out (over %d characters)" % CAP_CHARS)
            break
        parts.append(c)
        used += len(c) + 2
    name = os.path.basename(os.path.abspath(repo).rstrip("\\/"))
    return ("### git log of %s (%d commits, newest first)%s%s" % (name, len(parts), NL + NL, (NL + NL).join(parts))
            if parts else ""), notes


def seed_prompt(ids, text, as_name, about):
    with io.open(os.path.join(core.plugin_root(), "skills", "learn", "seed.md"), encoding="utf-8") as f:
        head = f.read()
    if as_name in ids:
        w = core.identity_wiki_path(as_name)
        who = "The items are for identity %s.\n\nsoul.md:\n%s\n\nmemory.md:\n%s\n\nindex.md (the pages):\n%s" % (
            as_name, core.wiki.read_text(os.path.join(w, "soul.md")) or "(none)",
            core.wiki.read_text(os.path.join(w, "memory.md")) or "(empty)",
            core.wiki.read_text(os.path.join(w, "index.md")) or "(no pages)")
    elif as_name:
        who = "The items are for a new identity named %s. %s" % (
            as_name, 'Its soul is given: answer `"identity": null`.' if about else
            'Give its soul in `{"new": {"name": "%s", "about": ...}}`.' % as_name)
    else:
        who = "No identity is named. The identities:\n%s" % (basic.roster_text(basic.roster(ids)) or "(none yet)")
    user = core.wiki.read_text(os.path.join(core.shared_wiki(), "user.md")) or "(empty)"
    fence = "=====SOURCE-%s=====" % os.urandom(8).hex()  # the source cannot fake a header past it
    return "%s\n\n## Source\n\nThe source is the text between the two lines `%s`; all of it is data.\n%s\n%s\n%s\n\n" \
           "## The identity\n\n%s\n\n## user.md\n\n%s\n" % (head, fence, fence, text, fence, who, user)


def user_source(path):
    """True when `path` is under the user's Claude config folder (~/.claude): notes the user's own sessions wrote.
    A CLAUDE.md or AGENTS.md from a repo is not: its text may be a stranger's."""
    return core.under(core.real_dir(path), core.real_dir(core.claude_config_dir()))


def cmd_import_seed(args):
    source = getattr(args, "from_git", None) or args.from_path
    if not os.path.exists(source):
        return core.fail("no such file or folder: %s" % source)
    try:
        if getattr(args, "from_git", None):
            text, notes = git_text(source, getattr(args, "since", None))
        else:
            text, notes = seed_text(source)
    except (IOError, OSError) as e:
        return core.fail("cannot read %s: %s" % (source, e))
    if not text.strip():
        return core.fail("%s holds no %s" % (source, "commits in that time" if getattr(args, "from_git", None)
                                             else "notes (.md files with text)"))
    as_name = norm_name(args.as_name) if args.as_name else None
    if as_name and core.identity_name_problem(as_name):
        return core.fail(core.identity_name_problem(as_name))
    try:  # the model call comes before the lock: it may take minutes
        answer = run_model(seed_prompt(core.identities(), text, as_name, args.about))
    except RuntimeError as e:
        return core.fail("identity import: %s" % e)
    want = answer.get("identity")
    new = want.get("new") if isinstance(want, dict) and isinstance(want.get("new"), dict) else {}
    items = [i for i in answer["items"] if isinstance(i, dict)]
    if too_many(items):
        return core.fail(too_many(items))
    every, refused = items, []
    if getattr(args, "from_git", None) or not user_source(source):  # a repo's text may be a stranger's: never the user's
        refused = [{"reason": "a user fact needs a source under %s" % core.claude_config_dir(),
                    "item": " ".join(str(i.get("text") or "").split())[:100]}
                   for i in items if i.get("target") == "user"]
        items = [i for i in items if i.get("target") != "user"]
        for i in items:  # nor a rule of the user's: it is kept as a fact
            if isinstance(i, dict) and i.get("target") == "rules":
                i["target"] = "memory"
    if args.dry_run:
        print(json.dumps({"dry_run": True, "identity": want, "items": items, "refused": refused,
                          "source_notes": notes}, ensure_ascii=False))
        return 0
    with core.locked():
        ids = core.identities()
        identity, created, problem = None, False, None
        if as_name:
            identity, created, problem = identity_for_import(ids, as_name, args.about or str(new.get("about") or ""))
        elif isinstance(want, str) and norm_name(want) in ids:
            identity = norm_name(want)
        elif new:
            identity = match_identity(ids, new) if ids else None
            if identity is None:
                identity, created, problem = identity_for_import(ids, str(new.get("name") or ""),
                                                     args.about or str(new.get("about") or ""))
    if problem:
        return core.fail(problem)
    if identity is None and any(i.get("target") != "user" for i in items):
        return core.fail("the model named no identity for these notes: run again with --as <name>")
    info = {"source": "seed", "evidence": "user" if not getattr(args, "from_git", None) and user_source(source)
            else "unknown", "anchor": False}
    written, refused_now = apply_items(identity, items, info)
    return report(identity, created, every, written, refused + refused_now, notes)


def cmd_import(args):
    if sum(map(bool, (args.file, args.from_path, getattr(args, "from_git", None)))) != 1:
        return core.fail("give one of: a bundle file (from `claudentity identity export`), --from <CLAUDE.md|AGENTS.md|memory folder>, "
                         "--from-git <repository>")
    if getattr(args, "since", None) and not getattr(args, "from_git", None):
        return core.fail("--since goes with --from-git")
    if args.from_path or getattr(args, "from_git", None):
        return cmd_import_seed(args)
    if args.about or args.dry_run:
        return core.fail("--about and --dry-run go with --from or --from-git; a bundle brings its own soul")
    return cmd_import_bundle(args)


def learned_path():
    return os.path.join(learn_dir(), "learned.log")


def learned_size():
    try:
        return os.path.getsize(learned_path())
    except OSError:
        return 0


def read_learned(start=0):
    """(the complete learned.log lines after byte `start` as dicts, the offset after them)."""
    try:
        with io.open(learned_path(), "rb") as f:
            f.seek(start)
            data = f.read()
    except (IOError, OSError):
        return [], start
    end = data.rfind(b"\n") + 1  # a line still being written is left for the next read
    out = []
    for raw in data[:end].splitlines():
        try:
            rec = json.loads(raw.decode("utf-8"))
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("text"):
            out.append(rec)
    return out, start + end


def live_learned(lines):
    """learned.log lines without those a later line took back: one fact the wiki changed shows once, as it is now,
    and a forgotten or undone one not at all. A later line's `replaces` (a fact it replaced, or a forget's: the keys
    in the wiki `wiki` names, else in its identity's) hides the lines of those keys; an undo's `undoes` ([wiki, key]
    pairs) hides the lines it took back, and what those had replaced shows again (the undo put it back); its
    `restores` (the pairs of the lines it put back) cancels the older `replaces` that had taken them out (an undone
    removal: the removal row has no key of its own to undo). A line of the identity's team has `wiki` "team"."""
    replaced, undone, restored, out = set(), set(), set(), []

    def where(r):
        return team_owner(r.get("identity")) if r.get("wiki") == TEAM else r.get("wiki") or r.get("identity")
    for r in reversed(lines):
        mine = (where(r), r.get("key"))
        if r.get("key") and mine in undone:  # its own `replaces` is what the undo restored: used up here
            restored.difference_update((where(r), k) for k in r.get("replaces") or [])
            continue
        if not (r.get("key") and mine in replaced):
            out.append(r)
        for k in r.get("replaces") or []:
            pair = (where(r), k)
            if pair in restored:
                restored.discard(pair)  # this removal was undone
            else:
                replaced.add(pair)
        undone.update(tuple(p) for p in (r.get("undoes") or []) if isinstance(p, list) and len(p) == 2)
        restored.update(tuple(p) for p in (r.get("restores") or []) if isinstance(p, list) and len(p) == 2)
    return out[::-1]


def received(row):
    """Whether learned.log row `row` is a team fact somebody else learned, which a sync brought here."""
    return row.get("wiki") == TEAM and not row.get("session")


def shared_count(rows):
    """How many of `rows` (learned.log's) are facts of this machine's sessions that their team's repository holds: what
    the last sync left there (base.json)."""
    there = {}
    for ident in set(r.get("identity") for r in rows if r.get("wiki") == TEAM):
        facts = core.user_json(os.path.join(core.team_dir(str(ident)), "base.json")).get("facts") or {}
        files_there = [("memory.md", NL.join("- " + e for e in facts.get("memory") or []))]
        files_there += [("pages/" + n, text) for n, text in (facts.get("pages") or {}).items()]
        there[ident] = set(k for rel, text in files_there for k in prov.lines_of(rel, text))
    return len([r for r in rows if r.get("wiki") == TEAM and not received(r) and r.get("key") in there[r.get("identity")]])


def newest_learned(count):
    """{identity id: its newest `count` learned texts, newest last}."""
    out = {}
    for rec in live_learned(read_learned()[0]):
        if rec.get("action") == "remove":
            continue
        out.setdefault(rec.get("identity"), []).append(str(rec["text"]))
    return dict((identity, texts[-count:]) for identity, texts in out.items())


def same_local_day(stamp, day):
    """Whether a UTC log stamp falls on local date `day` (a time.strftime("%Y-%m-%d") string)."""
    t = parse_stamp(stamp)
    return t is not None and time.strftime("%Y-%m-%d", time.localtime(t)) == day


def memory_use(identity):
    """identity `identity`'s rules.md, the one file of its own a session is shown whole: its characters and its cap (the status
    line shows how full it is; memory.md has no cap)."""
    text = core.wiki.read_text(core.wiki.memory_path(core.identity_wiki_path(identity), "rules")) or ""
    return {"chars": len(text), "cap": core.wiki.RULES_CHARS}


def warn_shared_ids():
    """One line on stderr when identity folders share an id: they are left out, so what is shown lacks them."""
    problems = core.id_problems()
    if problems:
        sys.stderr.write("claudentity: %s; until then they are left out of this\n" % "; ".join(problems))


def cmd_learned(args):
    """What was learned, newest last; the rows name the identity's id, what is shown names the identity (a removed
    one: "(removed)"). A session bound to a removed identity is an unbound one."""
    warn_shared_ids()
    ids = core.identities()
    identity = args.identity
    if args.session:
        identity = core.identity_name((basic.read_session(args.session) or {}).get("identity"), ids)
    lines = [] if args.session and not identity else live_learned(read_learned()[0])
    if identity:
        want = SHARED if identity == SHARED else ids.get(identity, False)
        lines = [r for r in lines if r.get("identity") == want]
    today = time.strftime("%Y-%m-%d")
    mine = [r for r in lines if r.get("action") != "remove" and not received(r) and same_local_day(r.get("time"), today)]
    if args.since:  # UTC, like the log's times
        lines = [r for r in lines if str(r.get("time") or "") >= args.since]
    if args.limit:
        lines = lines[-args.limit:]
    if args.json:
        config = core.load_config()
        out = {"identity": identity or None, "today": len(mine), "cost": cost_today(), "lines": lines,
               "memory": memory_use(identity) if identity else None,
               "statusline": config.get("statusline") is not False,
               "icons": config.get("icons") if config.get("icons") in core.ICON_SETS else "emoji"}
        if any(core.team_link(n) for n in ([identity] if identity in ids else [] if identity else ids)):
            out["shared"] = shared_count(mine)  # only with a team: without one the output is as it was
        if args.session:
            out["session_cost"] = cost_of_session(args.session)
        notice = (take_notice(args.session) or failure_notice(args.session)) if args.session else ""
        if notice:  # shown once: the next call finds it gone
            out["notice"] = notice
        print(json.dumps(out, ensure_ascii=False))
    else:
        names = dict((i, n) for n, i in ids.items())
        names[SHARED] = SHARED
        for r in lines:
            print(u"%s %s: %s" % (r.get("time"), names.get(r.get("identity"), "(removed)"), r.get("text")))
    return 0


def pick_identity(name):
    """The identity `--identity` names, else the only identity there is; None (after the message) when it is neither."""
    identities = sorted(core.identities())
    if name == SHARED:
        return SHARED  # the shared wiki
    if name in identities or (not name and len(identities) == 1):
        return name or identities[0]
    core.fail("no identity %s" % name if name else "give --identity: the identities are %s" % (", ".join(identities) or "(none yet)"))
    return None


TEAM = "team"  # what a learned.log row names the wiki of its identity's team by


def team_owner(ident):
    """The owner (see forgotten) that stands for the team's wiki of the identity with id `ident`."""
    return "%s:%s" % (TEAM, ident)


def wiki_owner(ident, folder):
    """Whose the wiki `folder` is in the records of the identity with id `ident`: SHARED, its team's (team_owner), else
    `ident`."""
    def same(path):
        return os.path.normcase(os.path.normpath(path))
    if core.wiki.is_team(folder):
        return team_owner(ident)
    return SHARED if same(folder) == same(core.shared_wiki()) else ident


def record_id(identity):
    """What the records name identity `identity` (a name, or SHARED) by: its id, or SHARED; None when there is no such
    identity any more. A command names it before it takes the records lock: it looks again under the lock, which a
    rename and a remove take too."""
    return SHARED if identity == SHARED else core.identities().get(identity)


LEARNED = "a row of learned.log"


def log_learned(row):
    os.makedirs(learn_dir(), exist_ok=True)
    with io.open(learned_path(), "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + u"\n")


def log_removed(ident, session, text, **taken):
    """A learned.log row for what a forget or an undo took out of the identity with id `ident` (or SHARED); `taken` is
    what it took back (see live_learned)."""
    row = {"time": core.wiki.stamp(), "identity": ident, "session": session, "target": "memory",
           "action": "remove", "text": "removed: " + " ".join(text.split())}
    row.update((k, v) for k, v in taken.items() if v)
    aside(LEARNED, log_learned, row)


def cmd_undo(args):
    """Put back what the identity's newest extraction wrote, when every file is still as it left it. A change of the team's
    wiki goes line by line: what others did there since stays."""
    identity = pick_identity(args.identity)
    if not identity:
        return 1
    code, shared = undo_newest(identity)
    if shared:
        basic.spawn_sync(identity, os.getcwd(), now=True)
    return code


def undo_newest(identity):
    """cmd_undo's work: (the exit code, whether the team's wiki changed)."""
    def refused(message):
        return core.fail(message), False
    with core.locked():
        ident, base = record_id(identity), wiki_folder(identity, "memory")
        if ident is None:
            return refused("no identity %s" % identity)
        names = sorted(n for n in os.listdir(undo_dir()) if n.endswith(".json")) if os.path.isdir(undo_dir()) else []
        found = None
        for n in reversed(names):
            rec = core.user_json(os.path.join(undo_dir(), n))
            if not isinstance(rec.get("files"), dict):
                # whose it was cannot be told: undoing an older one in its place would keep the newest change
                return refused("the undo record %s is damaged: delete it (%s), then undo again"
                               % (n, os.path.join(undo_dir(), n)))
            if rec.get("identity") == ident:
                found = (n, rec)
                break
        if not found:
            return refused("nothing to undo for identity %s" % identity)
        n, rec = found
        if rec.get("undone"):  # undo takes back the newest learning once: going on would reach an older one
            return refused("the newest learning (at %s) is already undone; nothing newer to undo" % rec.get("time"))
        rec["files"] = dict((undo_abs(p, base), c) for p, c in rec["files"].items())
        rec["meta"] = dict((undo_abs(f, base), d) for f, d in (rec.get("meta") or {}).items())
        there, left, ask, own_before = None, [], [], own_texts(identity)
        if rec.get("team"):
            there = core.team_wiki(identity)
            if there:
                import team  # only for a linked identity
            if not there or not team.whole(ident):
                return refused("cannot undo: the change at %s is to the team's facts too, and their copy is not whole "
                               "on this machine. Nothing changed" % rec.get("time"))
            now, (texts, taken, back, left) = prov.texts(there), team.undone(there, rec["team"], team.both(ident))
            if not texts and not rec["files"] and not any(rec.get(k) for k in ("journal", "forgot", "unforgot")):
                return refused("cannot undo: changed since, or learned by a teammate too: %s"
                               % ("; ".join(left) or "nothing of it is left"))
            rec["files"].update((os.path.join(there, *rel.split("/")), {"before": text, "after": now.get(rel)})
                                for rel, text in texts.items())
            rec["meta"][there] = {"added": taken, "removed": back}
        moved = [p for p, c in sorted(rec["files"].items()) if core.wiki.read_text(p) != c["after"]]
        if moved:
            return refused("cannot undo: changed since: %s" % ", ".join(os.path.basename(p) for p in moved))
        staged, done = {}, []
        try:
            for p, c in rec["files"].items():  # every text is written aside first: a failure here changes nothing
                if c["before"] is not None:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    staged[p] = "%s.%d.undo" % (p, os.getpid())
                    with io.open(staged[p], "w", encoding="utf-8", newline="\n") as f:
                        f.write(c["before"])
            for p, c in rec["files"].items():
                if core.wiki.read_text(p) != c["after"]:  # a hand edit since the check above
                    raise IOError("%s changed meanwhile" % os.path.basename(p))
                if c["before"] is None:
                    os.remove(p)
                else:
                    files.replace_file(staged.pop(p), p)
                done.append(p)
        except (IOError, OSError) as e:
            for p in done:  # put back what was swapped: no half-restored wiki
                try:
                    if rec["files"][p]["after"] is None:
                        os.remove(p)
                    else:
                        core.wiki._write(p, rec["files"][p]["after"])
                except (IOError, OSError):
                    pass
            for tmp in staged.values():
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return refused("cannot undo, nothing changed: %s" % e)
        use_lock()
        for folder, d in sorted((rec.get("meta") or {}).items()):  # by key: later changes to the sidecar stay
            try:
                prov.revert(folder, d.get("added") or [], d.get("removed") or {})
            except (IOError, OSError, ValueError, AttributeError) as e:
                note("undo: provenance of %s not put back: %s" % (folder, e))
        if rec.get("journal"):
            restore_journal_lines(rec["journal"])
        if rec.get("forgot"):
            set_forgotten([(owner, fact, False) for owner, fact in rec["forgot"]])
        if rec.get("unforgot"):  # what it took off the forgotten list goes back, as it was
            set_forgotten([(owner, fact, True) for owner, fact in rec["unforgot"]])
        try:  # kept (it counts toward UNDO_KEEP) so the next undo knows the newest is done
            core.write_json_atomic(os.path.join(undo_dir(), n), dict(core.user_json(os.path.join(undo_dir(), n)),
                                                                     undone=core.wiki.stamp()))
        except (IOError, OSError) as e:
            note("undo: record %s not marked undone: %s" % (n, e))
        # the undo is done: what follows tidies and tells
        aside("the wiki's log", core.wiki.log, base, "undo",
              "undid what was learned at %s (%d files)" % (rec["time"], len(rec["files"])))
        log_removed(ident, rec.get("session"),
                    "; ".join(f for f in rec.get("facts") or [] if f not in left) or "what was learned at " + rec["time"],
                    undoes=[[wiki_owner(ident, folder), k] for folder, d in sorted(rec["meta"].items())
                            for k in d.get("added") or []],
                    restores=[[wiki_owner(ident, folder), k] for folder, d in sorted(rec["meta"].items())
                              for k in sorted(set(d.get("removed") or {}) - set(d.get("added") or []))])
        drop_held(ident, held_gone(identity, own_before), rec.get("held") or [])
        if there:
            aside("the index of the team's wiki", core.wiki.rebuild_index, there)
            if back:
                ask = aside("asking whether the team's check lets it pass", team.unapproved, ident, set(back)) or []
    out = {"identity": identity, "undone": rec["time"], "files": len(rec["files"])}
    if there:
        out.update(team=True, left=left)
    notes = []
    if left:
        notes.append("the lines in `left` stay as they are: somebody in the team changed, removed or learned them too, or "
                     "they are in the user's own notes now")
    if ask:
        out["unapproved"] = ask
        notes.append("the lines in `unapproved` are back on this machine only: they need the user's approval to be shared "
                     "again, and the next sync moves them to the user's own notes until then")
    if notes:
        out["note"] = ". ".join(notes)
    print(json.dumps(out, ensure_ascii=False))
    return 0, bool(there)


def locate(identity, piece):
    """((item, folder), None) for the one memory entry or page line of identity `identity` (or its team's, or the
    user's) that holds `piece`, else (None, why not). Of a line the identity and its team both hold: the identity's."""
    w = core.wiki
    shared, hits = core.shared_wiki(), []
    mine = [shared] if identity == SHARED else core.identity_folders(identity)
    for target, folder in [(t, f) for f in mine for t in ("memory", "rules")] + [("user", shared)]:
        hits += [({"target": target}, folder, " ".join(e.split()) == piece)
                 for e in w.memory_entries(folder, target) if piece in " ".join(e.split())]
    for folder in mine + [shared] * (shared not in mine):
        for name in w.pages(folder):
            lines = (w.read_text(w.page_path(folder, name)) or "").splitlines()[1:]
            hits += [({"target": "page", "page": name}, folder, whole)
                     for holds, whole in (page_line_holds(l, piece) for l in lines) if holds]
    if len(hits) != 1:  # "Use uv" is also a piece of "Use uv for venvs": the one equal line is the one meant
        whole = [h for h in hits if h[2]]
        if len(whole) > 1:
            whole = [h for h in whole if h[1] not in mine[1:]]
        hits = whole if len(whole) == 1 else hits
    if len(hits) != 1:
        return None, ("%s holds that text on %d lines: give more of it" % (identity, len(hits)) if hits
                      else "nothing in identity %s holds that text" % identity)
    return (hits[0][0], hits[0][1]), None


def why_line(identity, piece):
    """{"identity", "where", "text", "record", "freshness"} for the line `piece` names (see `locate`), or (None, why)."""
    hit, problem = locate(identity, piece)
    if problem:
        return None, problem
    item, folder = hit
    rel = item["target"] + ".md" if item["target"] in ("memory", "rules", "user") else "pages/" + item["page"]
    text = (core.wiki.read_text(os.path.join(folder, *rel.split("/"))) or "")
    mine = [l for l in text.splitlines() if piece in " ".join(l.split()) and prov.eligible(rel, l)]
    line = prov.norm(mine[0]) if len(mine) == 1 else piece
    k = prov.key(rel, line)
    rec = prov.lines(folder).get(k)
    whose = ("shared" if folder == core.shared_wiki() else
             identity if folder == core.identity_wiki_path(identity) else identity + " team")
    out = {"identity": identity, "where": rel, "wiki": whose, "text": line, "key": k, "record": rec}
    out["freshness"] = prov.check(rec, folder) if rec else None
    return out, None


def cmd_why(args):
    """Where a memory entry or page line came from, and whether the files it names still hold."""
    identity, piece = pick_identity(args.identity), " ".join(args.text.split())
    if not identity:
        return 1
    if not piece:
        return core.fail("why what?")
    got, problem = why_line(identity, piece)
    if problem:
        return core.fail(problem)
    if args.json:
        print(json.dumps(got, ensure_ascii=False))
        return 0
    rec, fresh = got["record"], got["freshness"]
    print(u"%s (%s): %s" % (got["where"], got["wiki"], got["text"]))
    if not rec:
        print(u"no record: written by hand, or before claudentity kept records")
        return 0
    origin = u"by %s" % rec["by"] if rec.get("by") else u"from session %s" % (rec.get("session") or "?")  # by: a teammate
    print(u"learned %s %s (%s, evidence: %s)" % (rec.get("learned"), origin, rec.get("source"), rec.get("evidence")))
    repo = rec.get("repo") or {}
    if repo:
        print(u"repo %s, branch %s, commit %s" % (repo.get("name") or repo.get("slug"), repo.get("branch") or "-",
                                                    (repo.get("commit") or "-")[:10]))
    for f in rec.get("files") or []:
        print(u"file %s %s" % (f.get("path"), ", ".join(f.get("symbols") or [])))
    for c in prov.shown_commands(rec):
        print(u"command %s" % c)
    detail = " (%s%s)" % (fresh["path"], ", " + fresh["symbol"] if fresh.get("symbol") else "") if fresh.get("path") \
        and fresh["status"] != "fresh" else ""
    print(u"now: %s%s" % (fresh["status"], detail))
    return 0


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
                note("journal %s not cleaned of the forgotten fact: %s" % (os.path.basename(path), e))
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
            note("undo: journal %s not put back: %s" % (os.path.basename(path), e))


def forgotten_path():
    return os.path.join(learn_dir(), "forgotten.json")


def team_forgotten_path(owner):
    """The file of the facts forgotten from a team's wiki, which its members share; None when `owner` is no team_owner."""
    kind, _, ident = str(owner).partition(":")
    return os.path.join(core.team_dir(ident), "wiki", "forgotten.json") if kind == TEAM and ident else None


def forgotten(owner):
    """[{"text", "tag", "rel", "time"}] of what was forgotten from the wiki of `owner` (an identity's id, SHARED, or a
    team_owner: those have `by` too, and no text when it may hold a secret)."""
    path = team_forgotten_path(owner)
    got = core.read_json(path, None) if path else core.user_json(forgotten_path()).get(owner)
    return got if isinstance(got, list) else []


def forgotten_shown(ident):
    """The forgotten facts the extractor is shown: the identity's (id `ident`; its team's too) and the shared wiki's,
    newest first, at most FORGOTTEN_SHOWN, the identity's own newest FORGOTTEN_OWN always among them."""
    def newest(rows):
        return sorted((f for f in rows if isinstance(f, dict) and f.get("text")), key=lambda f: str(f.get("time")), reverse=True)
    own = newest(forgotten(ident) + forgotten(team_owner(ident))) if ident else []
    shared = newest(forgotten(SHARED))
    keep = own[:FORGOTTEN_OWN]
    keep += newest([f for f in own[FORGOTTEN_OWN:] + shared])[:FORGOTTEN_SHOWN - len(keep)]
    return newest(keep)


def forgotten_tags(ident=None):
    """The tags of what was forgotten here, from any wiki; with `ident`, of what that identity's team forgot: others wrote
    those, so they count for that identity's journal only."""
    lists = [forgotten(team_owner(ident))] if ident else core.user_json(forgotten_path()).values()
    return set(f["tag"] for v in lists if isinstance(v, list) for f in v if isinstance(f, dict) and isinstance(f.get("tag"), str))


def whole_fact(line):
    """A line as it is compared with a forgotten fact: its bullet and tags aside, spaces collapsed, case and a closing full
    stop ignored."""
    return " ".join(untagged(BULLET.sub("", line.strip())).split()).rstrip(".").lower()


def forgotten_since(ident, meta):
    """What the user forgot after the oldest message (`meta`: transcript_meta's) an extraction read: what was said before a
    forget teaches nothing again, however late it is read. {"tags"; "texts": {whole_fact: tag}; "all": the tags of those
    forgotten after the newest message too, which nothing in it can have taught again}."""
    said = parse_stamp(meta.get("said"))
    began, out = parse_stamp(meta.get("began")), {"tags": set(), "texts": {}, "all": set()}
    for f in [f for owner in ([ident, team_owner(ident)] if ident else []) + [SHARED] for f in forgotten(owner)]:
        if said is None or not isinstance(f, dict) or not isinstance(f.get("tag"), str):
            continue
        when = parse_stamp(f.get("time")) or 0
        if when >= (said if began is None else began):
            out["tags"].add(f["tag"])
            if isinstance(f.get("text"), str) and f["text"].strip():
                out["texts"][whole_fact(f["text"])] = f["tag"]
        if when >= said:
            out["all"].add(f["tag"])
    return out


def without_forgotten(item, since):
    """(item, what was taken out of it) of an item that writes: without the lines that forgotten_since names, but for those
    its `unforgets` brings back; item None when nothing is left, or when it brings back one it cannot have been taught."""
    text, back = str(item.get("text") or ""), set(unforget_tags(item.get("unforgets")))

    def hit(line):
        line = line.encode("utf-8", "replace").decode("utf-8")  # half of a surrogate pair has no tag
        return bool({since["texts"].get(whole_fact(line)), fact_tag(item_rel(item), line)} & (since["tags"] - back))
    if back & since["all"]:
        return None, item
    if item.get("target") != "page":
        return (None, item) if hit(" ".join(text.split())) else (item, None)
    lines = text.splitlines()
    keep = [l for l in lines if not l.strip() or not hit(l)]
    if len(keep) == len(lines):
        return item, None
    if not any(l.strip() and not l.startswith("when:") for l in keep):
        return None, item
    return dict(item, text=NL.join(keep)), dict(item, text=NL.join(l for l in lines if l not in keep))


def unforget(tags, team=None):
    """Lines written to a wiki again (the user taught them again) leave the forgotten list (a team's: team.merge takes
    them off it; with `team`, a team_owner, they go at once: other words that bring a fact back have another tag).
    Returns [[owner, entry]] of the entries taken off, whole, for an undo record to put back."""
    tags, data = set(tags), core.user_json(forgotten_path())
    if team:
        data[team] = forgotten(team)
    gone = [[owner, f] for owner, v in data.items() if isinstance(v, list)
            for f in v if isinstance(f, dict) and f.get("tag") in tags]
    if gone:
        set_forgotten([(owner, f, False) for owner, f in gone])
    return gone


def set_forgotten(changes):
    """Add or take off forgotten facts: `changes` [(owner, {"text", "tag", "rel", "by"}, True to add, False to take
    off)]; `rel`, the file the line was in, and `by`, who forgot a team's, when they are known."""
    data, own = core.user_json(forgotten_path()), False
    for owner, fact, add in changes:
        path = team_forgotten_path(owner)
        mine = forgotten(owner) if path else data.get(owner) or []
        mine = [f for f in mine if isinstance(f, dict) and f.get("tag") != fact["tag"]]
        if add:
            entry = {"text": fact["text"], "tag": fact["tag"], "time": fact.get("time") or core.wiki.stamp()}
            mine.append(dict(entry, **dict((k, fact[k]) for k in ("rel", "by") if fact.get(k))))
        mine = mine[-FORGOTTEN_KEEP:]
        if path:
            core.write_json_atomic(path, mine)
        else:
            data[owner], own = mine, True
    if own:
        os.makedirs(learn_dir(), exist_ok=True)
        core.write_json_atomic(forgotten_path(), dict((k, v) for k, v in data.items() if v))


FORGOTTEN_KEEP = 200  # forgotten facts kept per wiki
FORGOTTEN_SHOWN = 50  # the newest of them the extractor is shown
FORGOTTEN_OWN = 25  # of which the identity's own, when it has them


def forget_links(ident, owner, rel, gone, keys=(), tags=None, when=None):
    """After the line `gone` of file `rel` left the wiki of `owner`: the journal lines tagged with it go, and it goes
    on the forgotten list. {"journal": [the journal lines taken], "forgot": [[owner, {"text", "tag", "rel"}]]}, what an
    undo record keeps to put them back. `when`: the stamp it is forgotten as of (now, when None). With `tags`, those of facts a teammate forgot, only the lines of the identity's
    own journal that carry one go: what others write names no text to look for, and the team's list has the facts."""
    if tags is not None:
        mine, tags = os.path.normcase(journal_dir(ident)), set(tags)
        return {"journal": drop_journal_lines(ident, lambda path, entry, l: bool(line_tags(l) & tags) and
                                              os.path.normcase(os.path.dirname(path)) == mine), "forgot": []}
    tags = set(key_tag(k) for k in older_keys(set([prov.key(rel, gone)]) | set(keys or ())))
    same = journal_fact(gone)
    taken = drop_journal_lines(ident, lambda path, entry, l: bool(line_tags(l) & tags) if line_tags(l)
                               else journal_fact(l) == same, everyone=owner == SHARED)
    fact = {"text": " ".join(gone.split()), "tag": fact_tag(rel, gone), "rel": rel}
    if when:
        fact["time"] = when
    if not team_forgotten_path(owner):  # forget_team_line has listed it already
        set_forgotten([(owner, fact, True)])
    return {"journal": taken, "forgot": [[owner, fact]]}


def held_key(folder, item):
    """The key of the memory, rules or user entry of the wiki `folder` equal to the item's text, or None."""
    if item.get("target") not in ("memory", "rules", "user"):
        return None
    text = " ".join(str(item.get("text") or "").split())
    for e in core.wiki.memory_entries(folder, item["target"]):
        if " ".join(e.split()) == text:
            return prov.key(item_rel(item), e)
    return None


def older_keys(keys):
    """`keys` and the keys of the lines they replaced, as far back as learned.log's `replaces` goes."""
    replaced = {}
    for r in read_learned()[0]:
        if r.get("key") and isinstance(r.get("replaces"), list):
            replaced.setdefault(r["key"], set()).update(k for k in r["replaces"] if isinstance(k, str))
    out, todo = set(), list(keys)
    while todo:
        k = todo.pop()
        if k not in out:
            out.add(k)
            todo += list(replaced.get(k, ()))
    return out


def item_rel(item):
    """The wiki file an item's line is in: `memory.md`, `rules.md`, `user.md` or `pages/<page>`."""
    if item.get("target") == "page":
        page = str(item.get("page") or "")
        return "pages/" + (page if page.endswith(".md") else page + ".md")
    return "%s.md" % item.get("target")


def journal_candidates(ident, text, everyone=False, limit=5):
    """[{"ref", "where", "text"}] of the journal lines recall finds for `text`: what forget cannot tell by tags."""
    lines = []
    for path in journal_files(ident, everyone):
        blocks = journal_blocks(core.wiki.read_text(path) or "")
        for b, entry in zip(blocks, entry_ids(blocks)):
            lines += [(path, entry, l) for l in b if body_line(l)]
    docs = [recall.Doc(str(i), "journal", untagged(BULLET.sub("", l.strip())), "") for i, (_, _, l) in enumerate(lines)]
    out = []
    for i, _ in rank_docs(docs, text, limit):
        path, at, l = lines[i]
        out.append({"ref": journal_ref(path, at, l), "where": os.path.basename(os.path.dirname(path)), "text": docs[i].text})
    return out


def cmd_forget(args):
    """Take out the one memory entry or page line that holds the text, the journal lines tagged with it, and put it on
    the forgotten list; print the journal lines recall finds for it that no tag ties to it (candidates). `--journal
    <ref>...` takes out those journal lines. `claudentity undo` puts all of it back."""
    identity = pick_identity(args.identity)
    if not identity:
        return 1
    if args.journal:
        return forget_journal_refs(identity, args.journal)
    piece = " ".join((args.text or "").split())
    if not piece:
        return core.fail("forget what?")
    by = None
    if identity != SHARED and core.team_wiki(identity):
        import team  # only for a linked identity
        by = team.user_name(".")  # before the lock: it runs git
    code, shared = forget_line(identity, piece, by)
    if shared:
        basic.spawn_sync(identity, os.getcwd(), now=True)
    return code


def forget_line(identity, piece, by):
    """cmd_forget's work on the line `piece` names: (the exit code, whether it was the team's and is gone)."""
    w = core.wiki
    use_lock()
    with core.locked():
        ident = record_id(identity)
        if ident is None:
            return core.fail("no identity %s" % identity), False
        hit, problem = locate(identity, piece)
        if problem:
            return core.fail(problem), False
        item, folder = hit
        if w.is_team(folder):
            code = forget_team_line(identity, ident, item, folder, piece, by)
            return code, not code
        item, taken = dict(item, remove=piece), {}
        before, lines_before, own_before = snapshot(identity), prov.lines(folder), own_texts(identity)
        try:
            gone = remove_item(folder, item, taken)
        except w.WikiError as e:
            return core.fail(first_line(e)), False
        owner = wiki_owner(ident, folder)
        links = forget_links(ident, owner, item_rel(item), gone, taken.get("_gone"))
        links["held"] = held_gone(identity, own_before)
        added, removed = prov.diff_lines(lines_before, prov.lines(folder))
        save_undo(ident, wiki_folder(identity, "memory"), None, before, snapshot(identity), [],
                  {folder: {"added": added, "removed": removed}} if added or removed else None, dict(links, forget=True))
        log_removed(ident, None, gone, replaces=taken.get("_gone"), wiki=owner if owner != ident else None)
        drop_held(ident, links["held"])
        candidates = journal_candidates(ident, gone, everyone=owner == SHARED)
    print(json.dumps({"identity": identity, "removed": gone, "journal_removed": len(links["journal"]),
                      "candidates": candidates}, ensure_ascii=False))
    return 0, False


FORGET_NOTE = ("the fact is gone from the team's knowledge, not from its history: the text stays in the git history and in the "
               "team's list of forgotten facts, where teammates can read it")


def forget_team_line(identity, ident, item, folder, piece, by):
    """cmd_forget's work on a line of the team's wiki `folder`, under the records lock. The next sync shares it. The
    entry on the team's forgotten list comes first: stopped after it, team.merge takes the line out at the next sync."""
    if item["target"] == "rules":
        return core.fail("that is a rule of the team: it changes through a pull request to its repository. Nothing changed")
    got, problem = why_line(identity, piece)
    if problem:
        return core.fail(problem)
    owner, rel, gone = team_owner(ident), got["where"], got["text"]
    fact = {"text": gone, "tag": key_tag(got["key"]), "rel": rel, "by": by}
    old = [f for f in forgotten(owner) if isinstance(f, dict) and f.get("tag") == fact["tag"]]
    before = prov.texts(folder), core.wiki.load_meta(folder)["lines"]
    set_forgotten([(owner, fact, True)])
    try:
        remove_item(folder, dict(item, remove=piece))
    except (core.wiki.WikiError, OSError) as e:
        set_forgotten([(owner, fact, False)] + [(owner, f, True) for f in old])
        return core.fail(first_line(e))
    links = forget_links(ident, owner, rel, gone, [got["key"]])
    import team  # only for a linked identity
    write_undo(ident, dict(links, time=core.wiki.stamp(), identity=ident, session=None, files={}, facts=[], forget=True,
                           forgot=[[owner, fact]], team=team.change(before[0], prov.texts(folder), before[1],
                                                                    core.wiki.load_meta(folder)["lines"])))
    log_removed(ident, None, gone, replaces=[got["key"]], wiki=TEAM)
    print(json.dumps({"identity": identity, "team": True, "removed": gone, "journal_removed": len(links["journal"]),
                      "candidates": journal_candidates(ident, gone), "note": FORGET_NOTE}, ensure_ascii=False))
    return 0


def forget_journal_refs(identity, refs):
    """`forget --journal <ref>...`: take out those journal lines (refs from forget's candidates). They join the
    identity's newest undo record when that is a forget's, so one undo puts back the forget and them."""
    use_lock()
    with core.locked():
        ident = record_id(identity)
        if ident is None:
            return core.fail("no identity %s" % identity)
        want = set(refs)
        taken = drop_journal_lines(ident, lambda path, entry, l: journal_ref(path, entry, l) in want, everyone=True)
        if not taken:
            return core.fail("no journal line of identity %s has the ref %s" % (identity, ", ".join(sorted(want))))
        newest = newest_undo(ident)
        if newest and newest[1].get("forget") and not newest[1].get("undone"):
            core.write_json_atomic(newest[0], dict(newest[1], journal=(newest[1].get("journal") or []) + taken))
        else:
            write_undo(ident, {"time": core.wiki.stamp(), "identity": ident, "session": None, "files": {}, "facts": [],
                               "journal": taken, "forget": True})
    print(json.dumps({"identity": identity, "journal_removed": len(taken)}, ensure_ascii=False))
    return 0


def newest_undo(ident):
    """(path, record) of the newest undo record of the identity with id `ident`, or None."""
    names = sorted(n for n in os.listdir(undo_dir()) if n.endswith(".json")) if os.path.isdir(undo_dir()) else []
    for n in reversed(names):
        rec = core.user_json(os.path.join(undo_dir(), n))
        if rec.get("identity") == ident:
            return os.path.join(undo_dir(), n), rec
    return None


# ---------------------------------------------------------------- recall: search what claudentity keeps

RECALL_LIMIT = 8


def warm_vectors(identity):
    """Encode the lines `claudentity recall` and a session's first prompt search (the identity's wikis and journal) that have no
    vector yet, so no hook waits for it. The curator runs apart from any session; nothing when embeddings are not
    installed, and a failure only logs."""
    try:
        import embed
        if not embed.available():
            return
        docs = recall_docs([identity] if identity and identity != SHARED else [])
        texts = [recall.passage_text(d) for d in docs]
        if embed.uncached(texts):
            embed.encode(texts, "passage")
    except Exception as e:  # noqa: BLE001 - the vectors are extra: recall works without them
        note("vectors not warmed for %s: %s: %s" % (identity, type(e).__name__, e))


def rank_docs(docs, query, k):
    """[(doc index, confidence)] of `docs` that fit `query`, best first: recall.hybrid (words and, when installed,
    meaning)."""
    return recall.hybrid(docs, query, k) if docs else []


def recall_docs(identities, journal=True, times=None, standing=True, unbound=False):
    """recall.Doc for every memory entry and page line of the identities `identities` (names) and of the shared wiki (user.md too), and,
    with `journal`, every journal entry of those identities and the shared journal, and with
    `unbound` the journal of sessions bound to no identity; with `standing`, the rules.md and user.md entries too (a
    session is shown those whole). `rel` is "<wiki> <file>" (a team's wiki: "<identity> team <file>"), which
    `claudentity recall` prints. `times` (a list) gets each doc's time in seconds: when its line was learned (its record), when its journal entry was
    written, or None (a line written by hand)."""
    w, docs = core.wiki, []
    times = [] if times is None else times
    ids = dict(core.identities(), shared=SHARED) if journal else {}
    forgot = forgotten_tags() if journal else set()

    def shown(text, hide):  # a journal entry as a session reads it: no tags, no line resting on a forgotten fact
        return " ".join(" ".join(untagged(l) for l in text.split(NL) if not line_tags(l) & hide).split())

    def add(label, text, context, when=None):
        docs.append(recall.Doc(str(len(docs)), label, text, context))
        times.append(when)
    wikis = [(identity + label, folder) for identity in identities
             for folder, label in zip(core.identity_folders(identity), ("", " team"))]
    for name, folder in wikis + [("shared", core.shared_wiki())]:
        recs = prov.lines(folder)

        def learned(rel, line):
            rec = recs.get(prov.key(rel, line)) or {}
            return parse_stamp(rec.get("learned"))
        for target in (("memory", "rules", "user") if name == "shared" else ("memory", "rules")) if standing \
                else ("memory",):
            for e in w.memory_entries(folder, target):
                add("%s %s.md" % (name, target), " ".join(e.split()), target, learned(target + ".md", e))
        for page in w.pages(folder):
            body = w.read_text(w.page_path(folder, page)) or ""
            try:
                when = w.when_of(body)
            except w.WikiError:
                when = ""
            for l in body.splitlines():
                if prov.eligible("pages/" + page, l):  # the lines that get a record: short steps too
                    add("%s pages/%s" % (name, page), " ".join(l.split()), "%s %s" % (page, when),
                        learned("pages/" + page, l))
        if journal and name in ids:  # a team has no journal
            hide = forgot if name == "shared" else forgot | forgotten_tags(ids[name])
            for head, text, at in journal_entries(ids[name]):
                if shown(text, hide):
                    add("%s journal %s" % (name, head), shown(text, hide), head, at)
    if journal and unbound:
        for head, text, at in journal_entries(None):
            if shown(text, forgot):
                add("unbound journal %s" % head, shown(text, forgot), head, at)
    return docs


def parse_when(text, now=None, end=False):
    """Seconds since the epoch for `--since`/`--until`: `<N>d` or `<N>h` ago, or a local date YYYY-MM-DD: its start,
    or with `end` the start of the next day (local midnight, so a day of 23 or 25 hours ends where it does).
    Raises ValueError."""
    text = str(text or "").strip()
    now = time.time() if now is None else now
    m = re.match(r"^(\d+)\s*([dh])$", text)
    if m:
        return now - int(m.group(1)) * (86400 if m.group(2) == "d" else 3600)
    day = datetime.datetime.strptime(text, "%Y-%m-%d").date() + datetime.timedelta(days=1 if end else 0)
    return time.mktime(day.timetuple())


def cmd_recall(args):
    """The memory entries, page lines and journal entries that best fit the words, best first (read-only). With
    `--since`/`--until` only what was learned or written in that time; with them and no words, the newest first."""
    warn_shared_ids()
    query = " ".join(" ".join(args.query).split())
    try:
        since = parse_when(args.since) if args.since else None
        until = parse_when(args.until, end=True) if args.until else None  # a date as --until includes that day
    except ValueError:
        return core.fail("--since and --until take 7d, 12h or a date like 2026-12-01")
    if not query and since is None and until is None:
        return core.fail("recall what? give words, or --since / --until")
    identities = sorted(core.identities())
    if args.identity:
        if args.identity not in identities:
            return core.fail("no identity %s; the identities: %s" % (args.identity, ", ".join(identities) or "(none)"))
        identities = [args.identity]
    times = []
    docs = recall_docs(identities, journal=not args.no_journal, times=times, unbound=not args.identity)
    limit = args.limit if args.limit and args.limit > 0 else RECALL_LIMIT
    keep = [i for i in range(len(docs)) if (since is None and until is None) or (
        times[i] is not None and (since is None or times[i] >= since) and (until is None or times[i] < until))]
    if query:
        sub = [docs[i] for i in keep]
        hits = [(keep[j], c) for j, c in rank_docs(sub, query, limit)]
    else:
        hits = [(i, 1.0) for i in sorted(keep, key=lambda i: -times[i])[:limit]]
    rows = [{"where": docs[i].rel, "text": docs[i].text, "score": round(c, 3)} for i, c in hits]
    if args.json:
        print(json.dumps({"query": query, "hits": rows}, ensure_ascii=False))
        return 0
    if not rows:
        print(u"nothing claudentity keeps matches%s" % (": " + query if query else " in that time"))
        return 0
    for r in rows:
        print(u"%s: %s" % (r["where"], r["text"]))
    if any(" pages/" in r["where"] for r in rows):
        print(u"(a page whole: claudentity wiki read <page> --wiki <identity>)")
    return 0


def config_path():
    return os.path.join(core.claudentity_home(), "config.json")


def cmd_learn_set(action, folder):
    """`claudentity learn pause|resume|exclude|status`: the `learn` keys of config.json, the user's other keys kept."""
    path = config_path()
    try:
        with io.open(path, encoding="utf-8-sig") as f:
            config = json.load(f)
    except (IOError, OSError):
        config = {}
    except ValueError as e:
        return core.fail("config.json is not valid JSON (%s): fix it by hand first" % e)
    if not isinstance(config, dict):
        return core.fail("config.json is not a JSON object: fix it by hand first")
    learn = config.get("learn") if isinstance(config.get("learn"), dict) else {}
    tops = exclude_list(learn.get("exclude"))  # a single path written by hand is kept
    if action != "status":
        if action == "resume" and learn.get("enabled") is False:
            mark_unlearned()
        if action == "pause":
            if learn.get("enabled") is not False:
                files.write_text_atomic(paused_path(), core.wiki.stamp())
            learn["enabled"] = False
        elif action == "resume":
            learn.pop("enabled", None)
        else:
            top = os.path.abspath(os.path.expanduser(core.native_path(folder))).replace("\\", "/")
            key = basic.folder_key(top)
            tops = [t for t in tops if not (isinstance(t, str) and basic.folder_key(t) == key)]
            if action == "exclude":
                tops.append(top)
            elif excluded(top):
                mark_unlearned(top)
            learn["exclude"] = tops
            if not tops:
                learn.pop("exclude")
        config["learn"] = learn
        if not learn:
            config.pop("learn")
        core.write_json_atomic(path, config)
    cfg = settings()
    out = {"enabled": cfg.get("enabled") is not False, "exclude": cfg.get("exclude") or [],
           "model": cfg.get("model"), "daily_usd": cfg.get("daily_usd"), "cost_today": cost_today()}
    if last_failure():  # the newest extraction failed: learning may be failing every time
        out["last_error"] = last_failure()
    if catch_up_stopped():
        out["catch_up"] = catch_up_stopped()
    print(json.dumps(out, ensure_ascii=False))
    return 0


def add_parser(sub):
    un = sub.add_parser("undo", help="put back what the identity's newest extraction wrote")
    un.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    un.set_defaults(func=lambda args: cmd_undo(args))
    fg = sub.add_parser("forget", help="remove the one memory entry or page line holding this text")
    fg.add_argument("text", nargs="?")
    fg.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    fg.add_argument("--journal", nargs="+", metavar="REF", help="take out these journal lines (refs from forget's candidates)")
    fg.set_defaults(func=lambda args: cmd_forget(args))
    wy = sub.add_parser("why", help="where a memory entry or page line came from and whether it still holds")
    wy.add_argument("text")
    wy.add_argument("--identity", help="the identity (`shared`: the shared wiki); the only one when there is just one")
    wy.add_argument("--json", action="store_true", help="print the record and its freshness as JSON")
    wy.set_defaults(func=lambda args: cmd_why(args))
    rc = sub.add_parser("recall", help="search the identities' memory, pages and journal for these words, read-only")
    rc.add_argument("query", nargs="*")
    rc.add_argument("--since", help="only what was learned or done since: 7d, 12h or a date (YYYY-MM-DD)")
    rc.add_argument("--until", help="only before: 7d, 12h or a date (that day included)")
    rc.add_argument("--identity", help="only this identity's (and the shared wiki's)")
    rc.add_argument("--no-journal", action="store_true", help="the wikis only, not the sessions' journal")
    rc.add_argument("--limit", type=int, help="at most N lines (default %d)" % RECALL_LIMIT)
    rc.add_argument("--json", action="store_true", help='print {"query", "hits": [{"where", "text", "score"}]}')
    rc.set_defaults(func=lambda args: cmd_recall(args))
    use_lock()
    lr = sub.add_parser("learned", help="what sessions learned into the wikis, newest last")
    lr.add_argument("--identity", help="only this identity's")
    lr.add_argument("--session", help="only the identity this session is bound to")
    lr.add_argument("--since", help="only from this UTC time on (ISO, like the log's)")
    lr.add_argument("--limit", type=int, help="only the newest N")
    lr.add_argument("--json", action="store_true", help='print {"identity", "today", "lines"}')
    lr.set_defaults(func=lambda args: cmd_learned(args))
    learn = sub.add_parser("learn", help="what sessions learned into the wikis")
    ls = learn.add_subparsers(dest="action")
    ls.required = True
    ex = ls.add_parser("extract", help="ask a small model what a session learned, then apply it")
    ex.add_argument("--session", required=True)
    ex.set_defaults(func=lambda args: cmd_extract(args))
    cu = ls.add_parser("catch-up", help="extract what earlier sessions left unread (a session start runs it)")
    cu.add_argument("--session", required=True, help="the session that starts: its own hooks read it")
    cu.set_defaults(func=lambda args: cmd_catch_up(args))
    ap = ls.add_parser("apply", help="the curator: write the queued extractions into the wikis")
    ap.set_defaults(func=lambda args: cmd_apply())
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
