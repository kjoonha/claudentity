"""What a session did, read from its transcript: condensed for the extractor, private spans and claudentity's own commands
left out."""
import json
import os
import re

import core
import learnbase

CAP_CHARS = 60000  # of the condensed transcript one extraction reads; the newest part stays
LINE_CHARS = 2000  # of one text of the transcript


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
            line = "tool: %s %s" % (block.get("name", "?"), learnbase.first_line(unshared(args[key])))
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
    return text[:19] + "Z" if learnbase.parse_stamp(text[:19] + "Z") is not None else None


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
    (without_claudentity: a call that only runs it is left out with its error). What the user wrapped
    in <private> is blanked wherever it comes back (the assistant repeating it, a command quoting it), as is every text in `hidden` (the private texts of the transcript's earlier part)."""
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
                out[calls[b["tool_use_id"]]] += " -> error: " + learnbase.first_line(unshared(block_text(b.get("content"))))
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


PROMPT_TAIL = 1 << 20  # bytes at the transcript's end that last_prompt looks through


def last_prompt(path):
    """What the user said last in the transcript at `path`, without its private parts; "" when it is not known."""
    try:
        with open(path or "", "rb") as f:
            f.seek(max(0, os.path.getsize(path) - PROMPT_TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except (IOError, OSError):
        return ""
    return next((l[len("user: "):] for l in reversed(condense(lines)) if l.startswith("user: ")), "")


SAID = re.compile(rb'"type"\s*:\s*"(?:user|assistant)"')


def conversation_size(path, offset):
    """The bytes of the transcript's user and assistant lines after byte `offset`. Claude Code keeps records of its own there too
    (system prompts, requests, lists of skills), more than a short session says: they teach nothing, so they do not count."""
    total = 0
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            for raw in f:
                if not SAID.search(raw):
                    continue
                try:
                    rec = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("type") in ("user", "assistant"):
                    total += len(raw)
    except (IOError, OSError):
        return 0
    return total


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
