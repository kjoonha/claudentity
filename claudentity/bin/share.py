"""What may leave this machine: the check every outgoing text passes (a fact, a page, a rule) before it is shared."""
import getpass
import os
import re
import socket

import wiki

# words that name a secret: a line with one holds back even without a value ("the staging PIN is 4821").
# Korean has no word boundary to keep; English words keep an ASCII one, so "spinning" and "tokenizer" pass.
_KOREAN = u"비밀번호|비번|암호|토큰|인증|계정|로그인"
_ENGLISH = (r"passwords?|passwd|passphrase|pwd|(?-i:PIN)|secrets?|credentials?|tokens?|bearer|webhooks?|"
            r"api[ _-]?keys?|(?:private|shared|access)[ _-]?keys?|basic[ _-]auth|log[ _-]?in")
# a name inside a camelCase name (dbPassword, stripeToken) and `_PASS` (DB_PASS) count too; "bypass" does not
_CAMEL = r"(?-i:(?<=[a-z0-9])(?:Password|Passwd|Pwd|Pass|Token|Secret|Credential|Key)s?(?![a-z]))"
WORDS = re.compile(u"(?:%s)|(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])|%s|(?<=[A-Za-z0-9])[_-]pass(?![A-Za-z0-9])"
                   % (_KOREAN, _ENGLISH, _CAMEL), re.I)

_NOT_WORD = r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])"
PLACES = [
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:(?:\\|/(?!/))"), "a drive path"),
    (re.compile(r"(?:(?<![A-Za-z0-9_.~])|(?<=\s-[A-Za-z]))(?:/mnt/[A-Za-z]|/[A-Za-z])?/(?:home|Users)/[^\s/]"), "a home folder path"),
    (re.compile(r"(?<![\d.])(?:10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d{1,3}\.\d{1,3}(?!\d|\.\d)"),
     "a private IP address"),
    (re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
     "an email address"),
]
NAME_MIN = 3  # a shorter user or computer name would hit ordinary words


# ---------------------------------------------------------------- a login in a command

# A coarse rule, for sharing alone: a command that can carry a login, and anywhere behind it on its line its login option
# with a value. How the value is quoted and what stands between does not matter; when in doubt the line is held, and the
# user can share it. (wiki.SECRET_VALUES has the exact forms, which refuse a note and blank a transcript for everyone.)
_OTHERS = r"sudo|doas|docker|podman|kubectl|git|sort|date|uniq|python3?|psql|go|pip|ps|id|ls|grep"
_FILES = r"mkdir|cp|mv|rm|tar|ssh|scp"
_COMMAND = re.compile(r"curl|sshpass|redis-cli|http|mysql|mariadb|mycli|mongosh", re.I)  # most lines have none: they cost next to nothing
_PARTS = re.compile(  # letters are ASCII ones: a Korean particle may follow a command's name
    r"(?=[a-z-])(?:(?:(?<![A-Za-z0-9_.-])|(?<=\\[nrt]))(?:(?P<curl>curl)|(?P<sshpass>sshpass)|(?P<redis>redis-cli)|(?P<http>https?(?!:))|"
    r"(?P<mysql>(?:mysql|mariadb)(?:[-_]?[a-z]+)?)|(?P<mycli>mycli)|(?P<mongosh>mongosh))(?:\.exe)?(?![A-Za-z0-9_/=@-])(?!\.[A-Za-z0-9_])|"
    r"(?<![A-Za-z0-9_./-])(?:(?P<others>" + _OTHERS + r")|(?P<files>" + _FILES + r"|sftp|rsync))(?=\s)|"
    r"(?<![A-Za-z0-9_-])(?P<option>-)(?=[A-Za-z0-9-]))", re.I)
_OPTION = {  # the letters before the last one take no value: `-sSfu`, but not the `U` of `-XPUT`
    "curl": re.compile(r"-[afgGiIjJkKlLMnNOpqRsSvVZB0-9#]{0,20}[uU]|--(?:proxy-)?user(?![A-Za-z0-9_-])"),
    "http": re.compile(r"-[bhvfjdcSFqI]{0,9}a|--auth(?![A-Za-z0-9_-])"),
    "redis": re.compile(r"-a|--pass(?![A-Za-z0-9_-])"),
    "sshpass": re.compile(r"-[ev]{0,9}p"),
    "mysql": re.compile(r"-(?:(?![eDhPSup])[A-Za-z]){0,20}p(?!\s)|--password=(?!\s)"),  # its value is glued to it
}
_OPTION["mycli"] = _OPTION["mongosh"] = re.compile(r"(?:-p|--password(?![A-Za-z0-9_-]))(?!\s+-)")  # one that stands alone asks for it
_USER = re.compile(r"-u|--user(?![A-Za-z0-9_-])")
_BOTH = ("mycli", "mongosh")  # `-p` with its value behind a space: `mkdir -p` and `docker run -p` behind them are others
_GAP = re.compile(r"(?:[\"'](?=[\s,]),?)?[\s=]*")  # `-u x`, `--user=x`, "-u" "x", ['-u', 'x']
_CLOSES = r"[,;:)\]}]{0,5}(?:\s|\Z)"  # behind a quote: it closes a string that began before the option
_VALUE = re.compile(r"(?:\$?\{\{[^{}\n]{0,300}\}\}|\$\([^()\n]{0,300}\)|\$\{[^{}\n]{0,300}\}|<[^<>\n]{1,100}>|"
                    r"\"(?!" + _CLOSES + r")[^\"\n]{0,300}\"?|'(?!" + _CLOSES + r")[^'\n]{0,300}'?|[^\s\"'`])+")
_VARIABLE = re.compile(r"\$?\{\{[^{}\n]*\}\}|\$\([^()\n]*\)|\$\{[^{}\n]*\}|\$env:\w+|\$[A-Za-z_]\w*|\$[0-9@*#?]|%[A-Za-z_]\w*%|%s|"
                       r"<[^<>\n]+>|\{\w*\}|\*{2,}", re.I)
_EXAMPLE = re.compile(r"\$+|" + wiki.PLACEHOLDER)
_EXAMPLE_USER = re.compile(u"\\$+|user|username|name|사용자", re.I)
_LONGEST = 1000  # characters of a value that are read


def _login(kind, value, other):
    """Whether `value` of `kind`'s login option may be a secret. `other`: another command began in between, whose option of
    the same letter takes something else (`git push -u origin`)."""
    value = _VARIABLE.sub("$", value).replace("\"", "").replace("'", "").rstrip(".,;)]}|&>")
    user, colon, password = value.partition(":")
    if not value or wiki.PORTS.fullmatch(value) or _EXAMPLE.fullmatch(value):
        return False
    if kind in ("curl", "http", "user"):
        if colon:
            return not (_EXAMPLE.fullmatch(password) or not password and _EXAMPLE_USER.fullmatch(user))
        return kind != "user" and not other and not _EXAMPLE_USER.fullmatch(value)  # some services take a token as the user
    return not other


def _has_login(line):
    """Whether the logical line `line` has a command with a login. One pass, whatever its length."""
    line = re.sub(r"(?<!\\)\\+(?=[\"'])", "", line)  # \" in JSON
    seen = {}  # {a command's kind: whether another command began behind it}
    for m in _PARTS.finditer(line):
        kind, at = m.lastgroup, m.start()
        if kind in ("others", "files"):
            apart = line[max(0, at - 10):at].rstrip()[-1:] in tuple(";&|(`")
            for k in seen:
                if k != "sshpass" and (k in _BOTH or (k == "mysql") == (kind == "files")) and (apart or k == "http"):
                    seen[k] = True
            if kind == "files" and m.group().lower() in ("ssh", "scp", "sftp", "rsync"):
                seen.pop("sshpass", None)  # what follows are the options of the command it runs
        elif kind != "option":
            seen[kind] = False
        else:
            for k, other in seen.items():
                for name, pattern in ((k, _OPTION[k]),) + ((("user", _USER),) if k == "mysql" or k in _BOTH else ()):
                    got = pattern.match(line, at)
                    if got:
                        start = got.end() if name == "mysql" else _GAP.match(line, got.end()).end()
                        value = _VALUE.match(line[start:start + _LONGEST])
                        if value and _login(name, value.group(), other):
                            return True
    return False


def _goes_on(row):
    """Whether the command on line `row` goes on in the next one."""
    return row.rstrip().endswith(("\\", "^", " `", "\t`"))


def logins(text):
    """[(first, last)]: the numbers of the lines of `text` that hold a command with a login. A command goes on over a `\\`, a
    PowerShell backtick or a cmd `^` at a line's end, and over the blank lines behind it."""
    if not _COMMAND.search(text or ""):
        return []
    out, parts, first = [], [], 0
    rows = text.split("\n")
    for i, row in enumerate(rows):
        bare = row.rstrip()
        on = i + 1 < len(rows) and (_goes_on(bare) or bool(parts) and not bare)
        parts.append(bare[:-1] if _goes_on(bare) else bare)
        if not on:
            if _has_login(re.sub(r"(?<!\\)\\{2,}n", " ", " ".join(parts))):
                out.append((first, i))
            parts, first = [], i + 1
    return out


def machine():
    """This machine's home folder, user name and computer name: what a fact must not say about it."""
    def get(fn):
        try:
            return fn() or ""
        except Exception:
            return ""
    return {"home": get(lambda: os.path.expanduser("~")), "user": get(getpass.getuser),
            "host": get(socket.gethostname)}


def check(text, env=None):
    """None when `text` may be shared, else (kind, what): "secret" (a secret's form), "word" (a word that
    names a secret, with or without a value) or "env" (this machine: its folders, network, people). `what`
    names the kind, never the value that was found."""
    text = text or ""
    what = wiki.secret_problem(text)
    if what:
        return "secret", what
    if WORDS.search(text):
        return "word", "a word that names a secret"
    if logins(text):
        return "word", "a command with a login"
    env = machine() if env is None else env
    for pattern, what in PLACES:
        if pattern.search(text):
            return "env", what
    home = (env.get("home") or "").replace("\\", "/").rstrip("/")
    if len(home) >= NAME_MIN + 1 and re.search(re.escape(home).replace("/", r"[\\/]"), text, re.I):
        return "env", "this machine's home folder"
    for key, what in (("user", "this machine's user name"), ("host", "this machine's name")):
        name = env.get(key) or ""
        if len(name) >= NAME_MIN and re.search(_NOT_WORD % re.escape(name), text, re.I):
            return "env", what
    return None


def check_after(before, text, env=None):
    """check() of `text` as the end of the command that the page `before` stops in the middle of; None when it does not."""
    rows = (before or "").rstrip().split("\n")
    first = len(rows)
    while first and (_goes_on(rows[first - 1]) or first < len(rows) and not rows[first - 1].strip()):
        first -= 1
    return check("\n".join(rows[first:] + [text]), env) if first < len(rows) else None


KEY_NAME = re.compile(r"key-[0-9a-f]{32}", re.I)


def check_name(text, env=None):
    """check() for a name that stands alone (of a page, a branch, a file): no word beside it can say whether a `key-` with
    32 hexadecimal digits is a service's key or a cache's entry, so it is held back."""
    return check(text, env) or (("word", "what may be a service's key") if KEY_NAME.search(text or "") else None)
