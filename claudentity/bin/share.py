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


KEY_NAME = re.compile(r"key-[0-9a-f]{32}", re.I)


def check_name(text, env=None):
    """check() for a name that stands alone (of a page, a branch, a file): no word beside it can say whether a `key-` with
    32 hexadecimal digits is a service's key or a cache's entry, so it is held back."""
    return check(text, env) or (("word", "what may be a service's key") if KEY_NAME.search(text or "") else None)
