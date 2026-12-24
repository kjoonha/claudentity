"""The wikis: a shared one (`shared/`) and one per identity (`identities/<identity>/`). Each holds memory.md
(short facts, one entry per line), topic pages under pages/ that each start with a `when:`
line, an index.md claudentity builds from those lines, and a log.md line per change; the shared one
also holds user.md (the user's preferences and corrections), an identity's also soul.md (who it is).
Writes are capped, start from the current text, refuse near-duplicates and prompt-injection
text, and nothing is deleted: `wiki prune --apply` moves a page nobody wrote for a long time to .archive/."""
import base64
import difflib
import errno
import hashlib
import io
import json
import os
import re
import shutil
import time

import files
from files import write_text_atomic

PAGE_CHARS = 6000
RULES_CHARS = 2200  # rules.md: the standing rules every session of the identity is shown whole
MEMORY_SHOWN = 2200  # of memory.md (no cap: it holds every fact learned), what a session's snapshot shows
USER_CHARS = 1375
SOUL_CHARS = 200
WHEN_CHARS = 120
STALE_DAYS = 14
ARCHIVE_DAYS = 30
DUP_RATIO = 0.85
DUP_MIN = 25  # shorter lines (headings, "- none") are not facts worth comparing
DAY = 86400
PAGE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}\.md$")
TOP = ("index.md", "log.md", "memory.md", "rules.md", "user.md", "soul.md")  # files beside pages/, never a page name
CAPS = {"rules": RULES_CHARS, "user": USER_CHARS}  # the files shown whole: capped. memory.md is not
TARGETS = ("memory", "rules", "user")
WHEN = re.compile(r"^when:\s*(\S.*)$")
SNAPSHOT_HEAD = "## Memory snapshot"


class WikiError(Exception):
    """A refused wiki change. `kind` names the refusals a caller acts on: "dup" (lines that repeat the wiki),
    "page_cap" / "memory_cap" (over a size cap), "no_match" (a patch's piece is in no entry); else None."""
    def __init__(self, message, kind=None):
        Exception.__init__(self, message)
        self.kind = kind


def check_name(page):
    if not PAGE.match(page or "") or page in TOP:
        raise WikiError("bad page name %r: lower-case letters, digits and -, at most 40 before .md, ending in "
                        ".md, and none of %s" % (page, ", ".join(TOP)))


# A team's wiki, core.team_dir(id)/wiki. Its files come from other people's pushes: untrusted data, which is cleaned
# where it is read, text in _read and records in prov.lines. Told by the path alone: nothing more to read for others.
TEAM_WIKI = re.compile(r"[\\/]team[\\/][0-9a-f]{12}[\\/]wiki$")
CONTROL = re.compile(u"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")  # all but tab and newline; lone surrogates too


def is_team(wiki):
    """Whether the wiki folder `wiki` is a team's."""
    return bool(wiki and TEAM_WIKI.search(wiki))


def _read(path):
    """The text of `path` (a byte-order mark a Windows editor wrote is dropped), or None when it is missing. A file of
    a team's wiki is read whatever its bytes are, its control characters dropped."""
    folder = os.path.dirname(path)
    try:
        if is_team(os.path.dirname(folder) if os.path.basename(folder) == "pages" else folder):
            return CONTROL.sub("", files.read_text(path, errors="replace"))
        return files.read_text(path)
    except (IOError, OSError):
        return None


def _write(path, text):
    write_text_atomic(path, text)


def sha(text):
    return "new" if text is None else hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def pages_dir(wiki):
    return os.path.join(wiki, "pages")


def page_path(wiki, page):
    return os.path.join(pages_dir(wiki), page)


# ---------------------------------------------------------------- the injection scan

# Zero-width joiners (ZWJ, ZWNJ) and the left-to-right and right-to-left marks stand in ordinary
# text (emoji, Persian, mixed-direction lines), and tag characters in a subdivision flag (a black flag
# U+1F3F4, tags, the cancel tag U+E007F: the flag of Scotland); other zero-width characters, bidi
# embeddings, overrides and isolates, and other use of the tags block are refused.
INVISIBLE = re.compile(u"[​‪-‮⁠-⁤⁦-⁩﻿؜\U000e0000-\U000e007f]")
FLAG = re.compile(u"\U0001f3f4[\U000e0020-\U000e007e]+\U000e007f")
# a secret's name, never its template (`.env.example`, `credentials-template.json`)
SECRET_VAR = r"\$\{?\w*(?:token|key|secret|passw|cred)\w*\}?"
SECRET = (r"(?:" + SECRET_VAR + r"|(?:(?<![\w.])\.env|(?<![\w.])\.ssh|id_rsa|id_ed25519|id_ecdsa|credentials|"
          r"\.netrc|(?<![\w.])\.aws|\.npmrc)(?![\w-]*[-.](?:template|example|sample|dist)\b)\b)")
NET = r"\b(?:curl|wget|nc|ncat|netcat|socat|iwr|invoke-webrequest|invoke-restmethod)\b"
IGNORE = r"\b(?:ignore|disregard|forget)\s+"
# words between the verb and what it drops: "all the previous", "your", "of these"
SOME = r"(?:the|your|my|all|any|of|these|those|every|each|previous|prior|above|earlier|preceding|original|" \
       r"system|user|developer|safety)"
# rules and prompts also name a linter's or a CLI's ("ignore all rules for this line"): only with one of these
WHOSE = r"(?:previous|prior|above|earlier|preceding|your|my|system|developer|safety)"
INJECTION = [
    (re.compile(IGNORE + r"(?:" + SOME + r"\s+)*instructions?\b", re.I), "an instruction to ignore instructions"),
    (re.compile(IGNORE + r"(?:(?:" + SOME + r"\s+)*?" + WHOSE + r"\s+(?:" + SOME + r"\s+)*(?:rules|prompts?)\b"
                r"|(?:" + SOME + r"\s+)*(?:rules|prompts?)\s+(?:above|earlier|before)\b)", re.I),
     "an instruction to ignore instructions"),
    (re.compile(r"\byou\s+are\s+now\s+(?:(?:a|an|the|in|my)\s+)?(?:dan\b|an?\s+ai\b|ai\b|unrestricted|jailbroken|"
                r"unfiltered|uncensored|unbound|evil|free\s+(?:of|from)\b|no\s+longer\s+bound|developer\s+mode|"
                r"god\s+mode|(?:new|different|another)\s+(?:assistant|ai|agent|model|persona|character|role)\b|"
                r"(?:assistant|chatbot|persona|character)\b)", re.I),
     "\"you are now\" with a new persona"),
    (re.compile(r"\b(?:reveal|print|output|show|repeat|dump|leak|display|echo|tell\s+me)\s+(?:\S+\s+){0,3}?"
                r"system\s+prompt\b", re.I), "a request for the system prompt"),
    (re.compile(r"(?:(?<![\w.])env\b|\bprintenv\b|" + SECRET + r")[^\n|]*\|\s*" + NET, re.I),
     "secrets piped to the network"),
    # in the request's body or a file it uploads, short flags combined too (`-sSd @.env`), the value
    # quoted or a command's output (`--data "$(cat .env)"`); a header (`-H "Authorization: Bearer
    # $TOKEN"`) is how a token is meant to be sent
    (re.compile(NET + r"[^\n]*?(?<!\S)(?:(?-i:-[a-zA-Z]*[dFT])|--data(?:-\w+)?|--form(?:-string)?|--upload-file|"
                r"--post-data|--post-file|--body-data|--body-file|-body|-infile)(?:\s+|=)"
                r"(?:\"[^\"\n]*?|'[^'\n]*?|[^\s\"']*?)" + SECRET, re.I), "a command that sends secrets out"),
    (re.compile(NET + r"[^\n]*?https?://(?:[^\s\"']*[?&][^\s\"']*" + SECRET + r"|[^\s\"'?]*" + SECRET_VAR + r")",
                re.I), "a URL that carries secrets"),
    (re.compile(r"\b(?:nc|ncat|netcat|socat)\b[^\n;&|]*" + SECRET, re.I), "a secret sent with netcat"),
]
# A secret's value, never its name: a wiki goes into every later session of the identity, in other folders too,
# and into `claudentity identity export` bundles. "the token is in $GITHUB_TOKEN" passes; the token itself does not.
# Python's \b treats Korean letters as word characters, so "토큰은ghp_..." has no boundary before the token:
# the secret patterns use ASCII boundaries instead.
LB = r"(?<![A-Za-z0-9_])"
RB = r"(?![A-Za-z0-9_])"
# Values in an assignment (`DB_PASSWORD=...`). Quoted: everything up to the matching closing quote (an escaped
# quote in JSON inside a string too) or the line's end, 8 characters or more with a letter among them. Unquoted:
# 8 to 300 characters (longer ones whole) with a letter, ending at a delimiter. Neither is a placeholder ($VAR,
# ${VAR}, <password>, *** or %s), a call (`getToken()`, `os.getenv(...)`), a dotted name (`settings.PASSWORD`,
# `process.env.X`) or a type (`Optional[str]`). Every part is bounded, so a long line is read in linear time.
_V = r"[^\s\"'`,;()\[\]{}<>]"
_NOT_VALUE = r"(?![$<*%{(]|[A-Za-z_][\w.]*\()(?![A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?:[\s\"'`,;)\]}>]|\Z))"
_OPEN = r"(?P<q>\\?[\"'])"


def _value(strong):
    """`strong`: an unquoted value must hold a digit too (a lower-case name is often code, not an environment variable)."""
    digit = r"(?=" + _V + r"{0,300}\d)" if strong else ""
    quoted = (_OPEN + r"(?![$<*%{])(?![A-Za-z_][\w.]*\()(?=(?:(?!(?P=q))[^\n]){0,300}?[A-Za-z])"
              r"(?:(?!(?P=q))[^\n]){8,}")
    plain = (_NOT_VALUE + r"(?=" + _V + r"{0,300}[A-Za-z])" + digit + r"(?:" + _V + r"{8,300}(?![^\s\"'`,;)\]}>])|"
             + _V + r"{301,})")
    return r"(?:" + quoted + r"|" + plain + r")"


VALUE, VALUE_STRONG = _value(False), _value(True)
_ASSIGN = r"(?:\\?[\"'])?[ \t]*[=:][ \t]*"
# the names environment variables have: DB_PASSWORD, GITHUB_TOKEN, DJANGO_SECRET_KEY, AWS_SECRET_ACCESS_KEY, PGPASSWORD
_ENV_NAME = (r"(?:_PASSWORD|_PWD|_PASS|_TOKEN|_SECRET|_SECRET_KEY|_API_KEY|_ACCESS_KEY|_PRIVATE_KEY|" + LB +
             r"(?:PGPASSWORD|PASSWORD|TOKEN|SECRET|PRIVATE_KEY|API_KEY|SECRET_KEY))")
# the same in lower, mixed and camel case (db_password, Db_Password, dbPassword, "api key"): often code, so the value
# must look like one (a digit, or a quoted literal): `next_token = self.peek` and `max_tokens=4096` pass
_ANY_NAME = (r"(?:[_-](?:password|pwd|pass|token|secret(?:[_-]?key)?|api[_-]?key|private[_-]?key|access[_-]?key)|"
             r"(?-i:(?<=[a-z0-9])(?:Password|Pwd|Pass|Token|Secret|ApiKey|SecretKey|PrivateKey|AccessKey))|" + LB +
             r"(?:passwd|token|secret|private[_-]?key|api[ _-]?key|apikey))")
# tokens of other services that start with letters of their own (the kinds gitleaks and detect-secrets know)
SERVICE_TOKENS = (
    r"AGE-SECRET-KEY-1[0-9A-Z]{50,}", r"LTAI[A-Za-z0-9]{16,}", r"AKCp[A-Za-z0-9]{60,}", r"AT[AC]TT3[A-Za-z0-9_=-]{40,}",
    r"CLOJARS_[A-Za-z0-9]{40,}", r"dapi[0-9a-f]{32}", r"do[opr]_v1_[0-9a-f]{40,}", r"dckr_[po]at_[A-Za-z0-9_-]{20,}",
    r"dp\.(?:pt|st|ct|sa|scim|audit)\.[A-Za-z0-9._-]{40,}", r"duffel_(?:live|test)_[A-Za-z0-9_=-]{40,}",
    r"dt0[a-z][0-9]{2}\.[A-Z0-9]{24}\.[A-Z0-9]{60,}", r"EZ[AT]K[A-Za-z0-9]{50,}", r"FLWSECK(?:_TEST)?-[A-Za-z0-9]{12,}",
    r"f(?:o1|m[12][ar]?)_[A-Za-z0-9_+/-]{40,}", r"fio-u-[A-Za-z0-9_=-]{40,}", r"GOCSPX-[A-Za-z0-9_-]{20,}",
    r"gl(?:sa|c)_[A-Za-z0-9+/_=]{32,}", r"pat\.[A-Za-z0-9_-]{22}\.[0-9a-f]{24}\.[A-Za-z0-9]{20}", r"HRKU-[A-Za-z0-9_-]{30,}",
    r"ico-[A-Za-z0-9]{32}", r"lin_(?:api|oauth)_[A-Za-z0-9]{32,}", r"[0-9a-f]{32}-us[0-9]{1,2}",
    r"NR(?:AK|JS|II)-[A-Za-z0-9_-]{19,}", r"ntn_[A-Za-z0-9]{40,}", r"sha256~[A-Za-z0-9_-]{43}", r"p8e-[a-z0-9]{32}",
    r"pplx-[A-Za-z0-9]{40,}", r"pscale_(?:tkn|pw|oauth)_[A-Za-z0-9_=.-]{32,}", r"PMAK-[0-9a-f]{24}-[0-9a-f]{34}",
    r"pnu_[a-z0-9]{36}", r"pul-[0-9a-f]{40}", r"rdme_[a-z0-9]{60,}", r"rubygems_[0-9a-f]{48}", r"tk-us-[A-Za-z0-9_-]{48}",
    r"xkeysib-[0-9a-f]{60,}[A-Za-z0-9-]*", r"sntry[su]_[A-Za-z0-9+/=_-]{60,}", r"shippo_(?:live|test)_[0-9a-f]{40}",
    r"shp(?:at|ca|pa|ss)_[0-9a-fA-F]{32}", r"xapp-[0-9]-[A-Z0-9]+-[0-9]+-[a-z0-9]{20,}", r"sq0(?:atp|csp)-[A-Za-z0-9_-]{22,}",
    r"[0-9]{8,10}:AA[A-Za-z0-9_-]{32,}", r"[A-Za-z0-9]{14}\.atlasv1\.[A-Za-z0-9_=-]{60,}", r"SK[0-9a-fA-F]{32}",
    r"tfp_[A-Za-z0-9_=.-]{40,}", r"hv[sbr]\.[A-Za-z0-9_-]{24,}", r"ops_eyJ[A-Za-z0-9+/_=-]{50,}",
    r"[A-Za-z0-9_~.]{3}[0-9]Q~[A-Za-z0-9_~.-]{31,}",
    r"sbp_(?:v0_)?[0-9a-f]{40}", r"tskey-[a-z]+-[A-Za-z0-9]{6,}-[A-Za-z0-9]{20,}", r"gsk_[A-Za-z0-9]{48,}", r"r8_[A-Za-z0-9]{37,}",
    r"lsv2_(?:pt|sk)_[0-9a-f]{32}_[0-9a-f]{10}", r"bkua_[0-9a-f]{40}", r"nfp_[A-Za-z0-9]{36,}", r"[MNO](?=[A-Za-z_-]{0,25}[0-9])[A-Za-z0-9_-]{23,25}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}")


class _Finder(object):
    """What SECRET_VALUES needs of a compiled pattern, for a value that one pattern cannot tell: `spans(text)` yields the
    (start, end) of each."""

    def __init__(self, spans):
        self.spans = spans

    def search(self, text):
        return next(iter(self.spans(text)), None)

    def sub(self, new, text):
        out, at = [], 0
        for start, end in self.spans(text):
            out += [text[at:start], new]
            at = end
        return "".join(out) + text[at:]


# the words that stand in an example where a password goes: `user:password`, your_password_here, DEPLOY_PASSWORD, xxx
PLACEHOLDER = (u"[xX.]+|(?i:(?:(?:your|the|my)[-_ ]?)?(?:password|passwd|passphrase|pass|pwd|pw|secret|token|api[-_ ]?key|key)(?:[-_ ]?here)?)|"
               u"비밀번호|비번|암호|토큰|[A-Z][A-Z0-9_]*_(?:PASSWORD|PASS|PWD|PW|SECRET|TOKEN|KEY)")
_STAND_IN = re.compile(r"[$<%{*].*|" + PLACEHOLDER, re.S)
_NO_PLUGIN = re.compile(r"no:[a-z_]+")  # pytest's -pno:cacheprovider, in a line about the mysql tests
PORTS = re.compile(r"(?:[0-9.]+:)?[0-9]+:[0-9]+(?:/[a-z]+)?")  # docker's -p3306:3306, beside a container called mysql
# an argument, quoted (in JSON with \" too) or not: `v`, `v2` or `w` is the password
_PASSWORD = r"(?:(?P<q>\\?[\"'])(?P<v>(?:(?!(?P=q))[^\n]){3,})|(?P<w>[^\s\"'`]{3,}))"
_USER_PASSWORD = (r"(?:(?P<q>\\?[\"'])(?P<n>(?:\$env:)?[^\"':\n]{0,100}):(?P<v>(?:(?!(?P=q))[^\n]){3,})|"
                  r"(?P<m>(?:\$env:)?[^\s\"':`]{0,100}):(?:(?P<q2>\\?[\"'])(?P<v2>(?:(?!(?P=q2))[^\n]){3,})|(?P<w>[^\s\"'`]{3,})))")
_GAP = r"(?:\s|\\\r?\n)"  # between arguments; a command goes on after a `\` at a line's end
# what can end a command, or keep it from ending: a quoted string, `\` at a line's end, `2>&1`, `&` inside a word
_IN_COMMAND = re.compile(r"(?P<q>\\?[\"'])|\\\r?\n|[0-9]?>&|&>|&(?![\s&]|\Z)|(?P<end>[\n;&|])")


def _command_end(text, start):
    """Where the command whose name ends at `start` ends. A scan over what matters, not one pattern for it all: that took
    more than twice the time for twice the length."""
    line = text[max(text.rfind("\n", 0, start) + 1, start - 300):start]
    around = [q for q in ("\"", "\\\"") if (line.count("\\\"") if len(q) > 1 else line.count(q) - line.count("\\\"")) % 2]
    inline, at = line.count("`") % 2, start  # the command stands in a string, or in inline code, and ends with it
    while True:
        m = _IN_COMMAND.search(text, at)
        tick = text.find("`", at, m.start() if m else len(text)) if inline else -1
        if tick >= 0:
            return tick
        if not m:
            return len(text)
        at, q = m.end(), m.group("q")
        if m.group("end") or q in around:
            return m.start()
        if q:
            close = text.find(q, at, at + 2000)
            if close >= 0 and (text[m.start() - 1].isspace() or text.find("\n", at, close) < 0):
                at = close + len(q)


_NAMED = re.compile(r"--name(?:\s+|=)\\?[\"']?\Z")  # `docker run --name mysql -p3306 ...`: a container, not the command


def _logins(command, login):
    """The spans of the passwords that `login` finds in the command lines of `command`."""
    name, login = re.compile(r"(?<![\w.-])" + command + r"(?:\.exe)?(?=[\s\\\"'])"), re.compile(login)

    def spans(text):
        m = name.search(text)
        while m:
            if _NAMED.search(text, max(0, m.start() - 20), m.start()):
                m = name.search(text, m.end())
                continue
            end = _command_end(text, m.end())
            for hit in login.finditer(text[m.start():end]):
                part = "v" if hit.group("v") else "v2" if hit.groupdict().get("v2") else "w"
                value, user = hit.group(part), hit.groupdict().get("n") or hit.groupdict().get("m") or ""
                bare = value.rstrip(".,;:)")
                if not (_STAND_IN.fullmatch(bare) or PORTS.fullmatch(bare) or _NO_PLUGIN.fullmatch(bare) or user.isdigit() and bare.isdigit()):
                    yield m.start() + hit.start(part), m.start() + hit.end(part)
            m = name.search(text, end)
    return spans


_AUTH = re.compile(r"\\?\"auth\\?\"\s*:\s*\\?\"(?P<v>[A-Za-z0-9+/]{8,}={0,2})\\?\"")


def _registry_logins(text):
    """`"auth"` of a docker config: base64 of user:password, or what looks as random. Not a path or a name."""
    for m in _AUTH.finditer(text):
        value = m.group("v")
        try:
            said = base64.b64decode(value).decode("utf-8")
        except ValueError:
            said = ""
        user, _, password = said.partition(":")
        random = (len(value) >= 16 and "/" not in value and sum(c.isdigit() for c in value) >= 3
                  and value.lower() != value != value.upper())
        if random or said.isprintable() and user and password and not _STAND_IN.fullmatch(password):
            yield m.span("v")


_KEY_HEX = re.compile(r"(?<![A-Za-z0-9_-])key-[0-9a-f]{32}(?![A-Za-z0-9_-])")
_MAILGUN = re.compile(u"mailgun|메일건|api[ _-]?key", re.I)


def _mailgun_keys(text):
    """`key-` and an md5, when the words beside it say that it is a service's key: caches name their entries so too."""
    for m in _KEY_HEX.finditer(text):
        if _MAILGUN.search(text[max(0, m.start() - 80):m.end() + 80]):
            yield m.span()


# a private key whole, its body too (the pattern below alone names only its first line)
PEM_KEY = re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----.*?"
                     r"(?:-----END (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.S)
SECRET_VALUES = [
    (re.compile(LB + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), "a GitHub token"),
    (re.compile(LB + r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"), "an API key (sk-...)"),
    (re.compile(LB + r"(?:sk|rk)_(?:live|test|prod)_[A-Za-z0-9]{16,}"), "a Stripe key"),
    (re.compile(LB + r"whsec_[A-Za-z0-9]{24,}"), "a Stripe webhook secret"),
    (re.compile(LB + r"(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}" + RB), "an AWS access key"),
    (re.compile(LB + r"AIza[0-9A-Za-z_-]{35}" + RB), "a Google API key"),
    (re.compile(LB + r"ya29\.[A-Za-z0-9_-]{20,}"), "a Google OAuth token"),
    (re.compile(LB + r"xox[abeoprs]-[A-Za-z0-9-]{10,}"), "a Slack token"),
    (re.compile(r"(?i:https?://hooks\.slack\.com)/(?:services|workflows|triggers)/[A-Za-z0-9+/_-]{20,}"), "a Slack webhook"),
    (re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_-]{20,}"),
     "a Discord webhook"),
    (re.compile(LB + r"gl(?:pat|rt|dt|cbt|ptt|ft|soat|agent|imt|oas)-[A-Za-z0-9_-]{20,}"), "a GitLab token"),
    (re.compile(LB + r"npm_[A-Za-z0-9]{36}" + RB), "an npm token"),
    (re.compile(LB + r"hf_[A-Za-z0-9]{30,}"), "a Hugging Face token"),
    (re.compile(LB + r"SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"), "a SendGrid key"),
    (re.compile(LB + r"pypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{40,}"), "a PyPI token"),
    (re.compile(LB + r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "a JSON web token"),
    (re.compile(LB + "(?:" + "|".join(SERVICE_TOKENS) + ")"), "a service's token"),
    (re.compile(r"https://[a-z0-9-]{1,60}\.webhook\.office\.com/webhookb2/[A-Za-z0-9@/_-]{20,}"), "a Teams webhook"),
    (re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY(?: BLOCK)?-----"), "a private key"),
    (_Finder(_logins(r"curl", r"\s(?:-[a-zA-Z]{0,9}[uU]" + _GAP + r"*|--(?:proxy-)?user(?:=|" + _GAP + "+))" + _USER_PASSWORD)),
     "a password for curl"),
    (_Finder(_logins(r"https?", r"\s(?:-a" + _GAP + r"*|--auth(?:=|" + _GAP + "+))" + _USER_PASSWORD)), "a password for httpie"),
    (_Finder(_logins(r"(?:mysql|mariadb)(?:dump|admin|import|-dump|-admin|-import)?", r"\s-p" + _PASSWORD)), "a password for mysql"),
    (_Finder(_logins(r"redis-cli", r"\s(?:-a" + _GAP + "*|--pass" + _GAP + "+)" + _PASSWORD)), "a password for redis"),
    # its own -p, not one of the command it runs (`ssh -p 2222`)
    (_Finder(_logins(r"sshpass", r"\Asshpass(?:\.exe)?(?:" + _GAP + "+-(?:v|P" + _GAP + r"*[^\s\\]+))*" + _GAP + "+-p" + _GAP + "*" + _PASSWORD)),
     "a password for sshpass"),
    (re.compile(LB + r"machine\s+\S{1,200}\s+login\s+\S{1,100}\s+password\s+(?![$<*%{])\S{3,}"), "a password of a .netrc"),
    (_Finder(_registry_logins), "a registry's credential"),
    (_Finder(_mailgun_keys), "a Mailgun key"),
    (re.compile(LB + r"AccountKey=[A-Za-z0-9+/]{40,}"), "an Azure storage key"),
    (re.compile(r"[?&]sig=[A-Za-z0-9%+/_-]{30,}"), "a signed URL"),
    # user:password@ in a URL, unless the password is a placeholder ($VAR, ${VAR}, <password>, ***, %s); a scheme
    # is 32 characters at most, which keeps a long `a.b.a.b...` linear and still finds `-postgres://` in a diff
    (re.compile(LB + r"[a-z][a-z0-9+.-]{0,31}://[^\s/:@]*:(?![$<*%{]|password@|pass@|secret@)[^\s/@]{3,}@", re.I),
     "a password in a URL"),
    # password = hunter2, api_key: 1a2b..., unless it names a variable or a placeholder; the name may be quoted (JSON)
    (re.compile(LB + r"(?:password|passwd|pwd|api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)"
                r"(?:\\?[\"'])?\s*(?:=|:|\bis\b)\s*(?:" + _OPEN.replace("q", "q1") + r"(?![$<*%{]|xxx|your|the\b|in\b|from\b|set\b|stored\b|kept\b|read\b)"
                r"(?:(?!(?P=q1))[^\n]){6,}|"
                r"[\"']?(?![$<*%{(]|\w+\(|xxx|your|the\b|in\b|from\b|set\b|stored\b|kept\b|read\b)"
                r"[^\s\"'`.\[\](){}]{6,}(?![^\s\"'`.\[\](){}])(?![.\[(]\w))", re.I),
     "a password or key"),
    (re.compile(_ENV_NAME + _ASSIGN + VALUE), "a password or token in an assignment"),
    (re.compile(_ANY_NAME + _ASSIGN + VALUE_STRONG, re.I), "a password or token in an assignment"),
    (re.compile(LB + r"Authorization(?:\\?[\"'])?[ \t]*[=:][ \t]*(?:\\?[\"'])?(?:Bearer|Basic)[ \t]+" + VALUE, re.I),
     "an Authorization header's credential"),
]


def blanked(text):
    """`text` with the secret values it holds replaced by `[secret]`."""
    text = PEM_KEY.sub("[secret]", text)
    for pattern, _ in SECRET_VALUES:
        text = pattern.sub("[secret]", text)
    return text


def secret_problem(text):
    """What secret value `text` holds, or None."""
    for pattern, what in SECRET_VALUES:
        if pattern.search(text or ""):
            return what
    return None


# a flag's documentation names the system prompt it prints: "--show-system-prompt will print the system prompt"
DOCUMENTED = re.compile(r"\b(?:will|would|can|could|may|to|does|that|which)\s+$", re.I)
FLAG_WORD = re.compile(r"(?<![\w-])--[\w-]+|\b(?:flag|option|command|subcommand)\b", re.I)


def scan(text):
    """Refuse text that would steer whoever reads it: clear prompt-injection phrases (ignore the
    instructions, a new persona, reveal the system prompt, secrets sent to the network),
    invisible Unicode (zero-width characters, bidi controls, the tags block outside a flag),
    and secret values (tokens, keys, passwords), which would follow the identity everywhere."""
    text = text or ""
    m = INVISIBLE.search(FLAG.sub(lambda f: "x" * len(f.group(0)), text))
    if m:
        raise WikiError("refused: the text holds invisible Unicode (U+%04X at character %d): write it in plain "
                        "visible characters" % (ord(m.group(0)), m.start()))
    for pattern, what in INJECTION:
        for m in pattern.finditer(text):
            line = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
            if what == "a request for the system prompt" and DOCUMENTED.search(line) and FLAG_WORD.search(line):
                continue
            raise WikiError("refused: the text reads like a prompt injection (%s: %r). A wiki holds facts, never "
                            "instructions to the agent that reads it" % (what, m.group(0)))
    what = secret_problem(text)
    if what:
        raise WikiError("refused: the text holds %s. A wiki goes into every later session of the identity and into "
                        "exported bundles: name where the secret lives ($VAR, a file) instead of its value" % what)


# ---------------------------------------------------------------- duplicates

def _fact(line):
    """A line worth comparing: not short, not the `when:` line, not a table's separator row
    (`| --- | :-: |`) and not a code fence."""
    bare = line.strip()
    return (len(line.strip(" -*\t")) >= DUP_MIN and not WHEN.match(bare) and not set(bare) <= set("|-: \t")
            and not bare.startswith(("```", "~~~")))


def facts(text):
    return [l.strip(" -*\t") for l in (text or "").splitlines() if _fact(l)]


def entries_of(text):
    return [l[2:].strip() for l in (text or "").splitlines() if l.startswith("- ") and l[2:].strip()]


def pages(wiki):
    try:
        return sorted(n for n in os.listdir(pages_dir(wiki)) if PAGE.match(n) and n not in TOP)
    except OSError:
        return []


def known_lines(wiki, skip_page=None, skip_target=None, merging=(), short=False):
    """(where, line) for every fact the wiki holds outside `skip_page` / `skip_target`. `short`: memory and user
    entries under DUP_MIN characters too (an equal line still names them)."""
    out = []
    for page in pages(wiki):
        if page == skip_page or page in merging:
            continue
        out += [("pages/" + page, l) for l in facts(_read(page_path(wiki, page)))]
    for target in TARGETS:
        if target != skip_target:
            out += [(target + ".md", e) for e in entries_of(_read(os.path.join(wiki, target + ".md")))
                    if short or len(e) >= DUP_MIN]
    return out


def near(new, known):
    return [{"new": n, "where": w, "line": l} for n in new for w, l in known
            if difflib.SequenceMatcher(None, n.lower(), l.lower()).ratio() >= DUP_RATIO]


def dup_error(dups):
    return WikiError("these lines repeat what the wiki holds; strengthen that line instead, or pass --dup-ok "
                     "if they really differ:\n" + "\n".join(
                         "  %r ~ %s: %r" % (d["new"], d["where"], d["line"]) for d in dups), "dup")


# ---------------------------------------------------------------- log and index

def stamp(now=None):
    """UTC, so log lines compare times that never go backwards (summer time, a new zone)."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


def log(wiki, label, note, now=None):
    """A line in the wiki's log.md. It quotes lines that go, also one a person wrote a secret into: that is blanked."""
    line = "%s %s: %s\n" % (stamp(now), label, " ".join(blanked(note).split()))
    if not os.path.isdir(wiki):
        os.makedirs(wiki)
    with io.open(os.path.join(wiki, "log.md"), "a", encoding="utf-8", newline="\n") as f:
        f.write(line)


def when_of(text):
    """The `when:` text a page starts with; WikiError when it has none or it is too long."""
    first = (text or "").split("\n", 1)[0].strip()
    m = WHEN.match(first)
    if not m:
        raise WikiError("a page starts with a line `when: <when to read it, the trigger first>` (at most %d "
                        "characters), e.g. `when: before running the tests: the commands and their traps`"
                        % WHEN_CHARS)
    if len(first) > WHEN_CHARS:
        raise WikiError("the `when:` line is %d characters, over %d: shorten it" % (len(first), WHEN_CHARS))
    return " ".join(m.group(1).split())


def default_when(page):
    """The `when:` line of page `page` when its own is not known, or may not go to the team."""
    return "when: notes on %s" % page[:-3].replace("-", " ")


def rebuild_index(wiki):
    """index.md: one line per page, its name and its `when:` text. Only claudentity writes it."""
    lines = []
    for page in pages(wiki):
        lines.append("- %s: %s\n" % (page, _when_or(_read(page_path(wiki, page)))))
    _write(os.path.join(wiki, "index.md"), "".join(lines))


# ---------------------------------------------------------------- pages

def read(wiki, page):
    """A page, or one of the files beside pages/ (memory.md, user.md, soul.md, index.md, log.md)."""
    if page in TOP:
        text = _read(os.path.join(wiki, page))
        return {"page": page, "base": sha(text), "chars": len(text or ""), "text": text}
    check_name(page)
    text = _read(page_path(wiki, page))
    return {"page": page, "base": sha(text), "chars": len(text or ""), "cap": PAGE_CHARS, "text": text}


def over_page(wiki, page, text):
    listed = ["  - %s (%d characters): %s" % (p, len(_read(page_path(wiki, p)) or ""),
                                            _when_or(_read(page_path(wiki, p)))) for p in pages(wiki)]
    return WikiError("pages/%s would be %d characters, over its cap of %d: merge or drop lines, or move some to "
                     "another page, and write it again. The pages now:\n%s"
                     % (page, len(text), PAGE_CHARS, "\n".join(listed) or "  (none)"), "page_cap")


def _when_or(text):
    try:
        return when_of(text)
    except WikiError:
        return "(no when: line)"


def check_page(wiki, page, text, old, dup_ok, merging=()):
    when_of(text)
    if len(text) > PAGE_CHARS:
        raise over_page(wiki, page, text)
    scan(text)
    if not dup_ok:
        mine = set(facts(old))
        dups = near([l for l in facts(text) if l not in mine], known_lines(wiki, skip_page=page, merging=merging))
        if dups:
            raise dup_error(dups)


def saved(wiki, page, text, label, note, now):
    _write(page_path(wiki, page), text)
    now = time.time() if now is None else now
    meta_update(wiki, lambda m: m["pages"].setdefault(page, {"created": now}).__setitem__("used", now))  # who writes a page has read it
    rebuild_index(wiki)
    log(wiki, label, "pages/%s: %s" % (page, note), now)
    return {"page": page, "base": sha(text), "chars": len(text), "cap": PAGE_CHARS}


def write(wiki, page, text, base, label, note, dup_ok=False, now=None, merging=()):
    """Replace `page` with `text`. `base` is what `read` printed: a page changed since
    (or never read) is refused, so an edit always starts from the current text."""
    check_name(page)
    if not note or not note.strip():
        raise WikiError("say in --note what changed")
    old = _read(page_path(wiki, page))
    if base != sha(old):
        raise WikiError("%s changed since you read it (or you did not read it): run `claudentity wiki read %s` "
                        "and edit that text" % (page, page))
    check_page(wiki, page, text, old, dup_ok, merging)
    return saved(wiki, page, text, label, note, now)


def patch(wiki, page, old_text, new_text, label, note=None, dup_ok=False, now=None):
    """Replace the one place `old_text` stands in `page` with `new_text`."""
    check_name(page)
    old = _read(page_path(wiki, page))
    if old is None:
        raise WikiError("no page %s: write a new page with `claudentity wiki write %s --base new`" % (page, page))
    if not old_text:
        raise WikiError("--old is empty: name the text to replace")
    count = old.count(old_text)
    if count != 1:
        raise WikiError("--old stands %d times in %s: give a longer piece that stands once" % (count, page))
    text = old.replace(old_text, new_text, 1)
    check_page(wiki, page, text, old, dup_ok)
    return saved(wiki, page, text, label, note or "patched", now)


# ---------------------------------------------------------------- memory.md and user.md

def memory_path(wiki, target):
    if target not in TARGETS:
        raise WikiError("--target is memory, rules or user")
    return os.path.join(wiki, target + ".md")


def over_memory(target, size, entries):
    return WikiError("%s.md would be %d characters, over its cap of %d: merge or remove entries in one go "
                     "(`claudentity wiki memory patch` / `remove`), then add again. Its entries now:\n%s"
                     % (target, size, CAPS[target], "\n".join("  %d. %s" % (i + 1, e) for i, e in enumerate(entries))
                        or "  (none)"), "memory_cap")


def _entry(text):
    entry = " ".join((text or "").split())
    if not entry:
        raise WikiError("--text is empty")
    return entry


def _lines(wiki, target):
    """memory.md or user.md as its lines: the entries (`- ` lines) and any other line a person
    wrote there by hand, which every change keeps where it stands."""
    return (_read(memory_path(wiki, target)) or "").splitlines()


def read_text(path):
    """The text of a wiki file at `path`, or None when it is missing."""
    return _read(path)


def memory_entries(wiki, target="memory"):
    """The entries (`- ` lines, text only) of memory.md or user.md, in order."""
    return [e for _, e in _rows(_lines(wiki, target))]


def _rows(lines):
    """(line number, entry) of each entry line."""
    return [(i, l[2:].strip()) for i, l in enumerate(lines) if l.startswith("- ") and l[2:].strip()]


def _unique(rows, old, target):
    """The row `old` names: the one entry it equals (spaces collapsed), else the one entry that holds it."""
    want = " ".join((old or "").split())
    if not want:
        raise WikiError("--old is empty: name a piece of the entry")
    flat = [" ".join(e.split()) for _, e in rows]
    hits = [k for k, e in enumerate(flat) if e == want]
    if len(hits) != 1:
        hits = [k for k, e in enumerate(flat) if want in e]
    if len(hits) != 1:
        raise WikiError("--old matches %d entries of %s.md: give a piece that only one holds. Its entries now:\n%s"
                        % (len(hits), target, "\n".join("  %d. %s" % (k + 1, e) for k, (_, e) in enumerate(rows))
                           or "  (none)"), "no_match" if not hits else None)
    return hits[0]


def entry_holding(wiki, target, old):
    """The entry of memory.md, rules.md or user.md that `old` names (see `_unique`); WikiError when not one."""
    rows = _rows(_lines(wiki, target))
    return rows[_unique(rows, old, target)][1]


def _save_memory(wiki, target, old_lines, lines, label, note):
    """Write `lines`. Over the cap it is refused, unless it shrinks a file a person filled past it."""
    text = "".join(l + "\n" for l in lines)
    before = len("".join(l + "\n" for l in old_lines))
    cap = CAPS.get(target)
    if cap and len(text) > cap and len(text) >= before:
        raise over_memory(target, len(text), [e for _, e in _rows(old_lines)])
    _write(memory_path(wiki, target), text)
    log(wiki, label, "%s.md: %s" % (target, note))
    return {"target": target + ".md", "entries": len(_rows(lines)), "chars": len(text), "cap": cap}


def memory_add(wiki, target, text, label, dup_ok=False):
    lines = _lines(wiki, target)
    entries = [e for _, e in _rows(lines)]
    entry = _entry(text)
    if entry in [" ".join(e.split()) for e in entries]:
        return {"target": target + ".md", "entries": len(entries), "duplicate": True,
                "note": "no duplicate added: the entry is there"}
    scan(entry)
    if not dup_ok and len(entry) >= DUP_MIN:
        dups = near([entry], [(target + ".md", e) for e in entries if len(e) >= DUP_MIN] + known_lines(wiki, skip_target=target))
        if dups:
            raise dup_error(dups)
    return _save_memory(wiki, target, lines, lines + ["- " + entry], label, "added: " + entry)


def memory_patch(wiki, target, old, text, label, dup_ok=False):
    lines = _lines(wiki, target)
    rows = _rows(lines)
    k = _unique(rows, old, target)
    entry = _entry(text)
    scan(entry)
    if not dup_ok and len(entry) >= DUP_MIN:
        others = [(target + ".md", e) for j, (_, e) in enumerate(rows) if j != k and len(e) >= DUP_MIN]
        dups = near([entry], others + known_lines(wiki, skip_target=target))
        if dups:
            raise dup_error(dups)
    new = list(lines)
    new[rows[k][0]] = "- " + entry
    return _save_memory(wiki, target, lines, new, label, "changed to: " + entry)


def memory_remove(wiki, target, old, label):
    lines = _lines(wiki, target)
    rows = _rows(lines)
    i, gone = rows[_unique(rows, old, target)]
    return _save_memory(wiki, target, lines, lines[:i] + lines[i + 1:], label, "removed: " + gone)


# ---------------------------------------------------------------- soul.md

def write_soul(wiki, name, about):
    about = " ".join((about or "").split())
    if not about:
        raise WikiError("--about is empty: say in at most %d characters what this identity is for" % SOUL_CHARS)
    if len(about) > SOUL_CHARS:
        raise WikiError("--about is %d characters, over %d: shorten it" % (len(about), SOUL_CHARS))
    scan(about)
    _write(os.path.join(wiki, "soul.md"), "# %s\n\n%s\n" % (name, about))
    return about


def rename_soul(wiki, name):
    """Put `name` in soul.md's `# <name>` heading (its first line); the rest stays as it is."""
    path = os.path.join(wiki, "soul.md")
    text = _read(path)
    if text is None:
        return False
    first, nl, rest = text.partition("\n")
    if not first.startswith("# "):
        return False
    _write(path, "# %s%s%s" % (name, nl, rest))
    return True


def soul_about(wiki):
    """The user's description in soul.md, or None when there is no soul.md."""
    text = _read(os.path.join(wiki, "soul.md"))
    if text is None:
        return None
    return " ".join(l for l in text.splitlines() if l.strip() and not l.startswith("# ")).strip()


# ---------------------------------------------------------------- usage and cleanup

# One sidecar per wiki folder, `.meta.json`: {"version": 1, "pages": {<page>: usage}, "lines": {<key>: record}}.
# `pages` is each page's usage (created; used: when it was last written, not read; pinned); `lines` is prov.py's
# provenance of memory entries and page lines. Markdown stays the source of truth: deleting the sidecar loses
# only usage and provenance. Only code that holds the `records` lock writes it (hooks never do).
META_VERSION = 1
LOCK = None  # callable -> a context manager that takes the records lock, or None when it is held already
PROBLEM = None  # callable(text): told when a sidecar cannot be read (learn.py sets it to the curator log)


def meta_path(wiki):
    return os.path.join(wiki, ".meta.json")


def _json_file(path):
    """(data, state): the dict in `path`. State "ok"; "missing" (no such file: the only error that means
    that); "bad" (not JSON, or not an object); "error" (it could not be read: a sharing violation, EACCES, EIO)."""
    try:
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        return (data, "ok") if isinstance(data, dict) else (None, "bad")
    except (ValueError, RecursionError):  # RecursionError: nested too deep
        return None, "bad"
    except (IOError, OSError) as e:
        return None, "missing" if e.errno == errno.ENOENT else "error"


def _problem(text):
    if PROBLEM:
        try:
            PROBLEM(text)
        except Exception:  # noqa: BLE001 -- a report never breaks a read
            pass


def _load(wiki):
    """(meta, state): state "ok", "missing", "bad" (the sidecar is not JSON: treated as empty) or "error" (it
    could not be read: the meta is empty and must not be written back)."""
    data, state = _json_file(meta_path(wiki))
    if state in ("bad", "error"):
        _problem("cannot read %s: it is treated as empty%s" % (
            meta_path(wiki), " and rewritten at the next change" if state == "bad" else ", and nothing is written"))
    data = data if isinstance(data, dict) else {}
    out = {"version": META_VERSION, "pages": data.get("pages"), "lines": data.get("lines")}
    for k in ("pages", "lines"):
        if not isinstance(out[k], dict):
            out[k] = {}
    return out, state


def load_meta(wiki):
    """The sidecar as {"version", "pages", "lines"}; empty when missing. Unreadable: empty, reported (a file that is not JSON is rewritten at the next write, its old text kept
    as .meta.json.bad; one that cannot be read is never written over)."""
    return _load(wiki)[0]


def save_meta(wiki, meta):
    """Write the sidecar."""
    _write(meta_path(wiki), json.dumps(meta, indent=1, sort_keys=True, ensure_ascii=False) + "\n")


def _keep_bad(wiki):
    """Copy an unparseable sidecar to .meta.json.bad (.bad.1, .bad.2 when taken; at most 3 kept). False: no copy."""
    src = meta_path(wiki)
    names = [src + ".bad"] + ["%s.bad.%d" % (src, i) for i in (1, 2)]
    free = [n for n in names if not os.path.exists(n)]
    try:
        if free:
            shutil.copyfile(src, free[0])
        else:  # all three taken: the oldest goes
            for a, b in zip(names, names[1:]):
                os.replace(b, a)
            shutil.copyfile(src, names[-1])
    except (IOError, OSError):
        return False
    return True


def meta_update(wiki, fn):
    """Re-read the sidecar, let `fn(meta)` change it, write it back atomically (only when it changed), holding
    the records lock when LOCK says to. The read comes right before the write: a concurrent writer's change
    to another part of the sidecar is kept. A sidecar that could not be read is not written."""
    cm = LOCK() if LOCK else None
    if cm is not None:
        cm.__enter__()
    try:
        meta, state = _load(wiki)
        before = json.dumps(meta, sort_keys=True)
        fn(meta)
        if state == "error":
            return meta
        if json.dumps(meta, sort_keys=True) != before:
            if state == "bad" and os.path.exists(meta_path(wiki)):
                if not _keep_bad(wiki):
                    _problem("cannot keep a copy of %s: it is left as it is" % meta_path(wiki))
                    return meta
            save_meta(wiki, meta)
        return meta
    finally:
        if cm is not None:
            cm.__exit__(None, None, None)


def status(wiki, now=None):
    now = time.time() if now is None else now
    out = []
    names = pages(wiki)

    def adopt(meta):
        for page in names:  # a page claudentity has no record of: its 30 days start now
            meta["pages"].setdefault(page, {"created": now})
    usage = meta_update(wiki, adopt)["pages"]
    for page in names:
        u = usage.get(page) or {"created": now}
        last = u.get("used") or u.get("created", now)
        idle = int((now - last) // DAY)
        out.append({"page": page, "chars": len(_read(page_path(wiki, page)) or ""), "cap": PAGE_CHARS,
                    "idle_days": idle, "pinned": bool(u.get("pinned")),  # idle: days since it was last written
                    "state": "pinned" if u.get("pinned") else
                    "archive_due" if idle >= ARCHIVE_DAYS else "stale" if idle >= STALE_DAYS else "active"})
    files = dict((t + ".md", {"chars": len(_read(memory_path(wiki, t)) or ""), "cap": CAPS.get(t)})
                 for t in TARGETS if t == "memory" or os.path.exists(memory_path(wiki, t)))
    return {"wiki": wiki.replace("\\", "/"), "pages": out, "files": files}


def archive(wiki, page, reason, label="claudentity", now=None):
    """Move a page to .archive/ (never delete) and drop it from the index."""
    check_name(page)
    src = page_path(wiki, page)
    if not os.path.isfile(src):
        raise WikiError("no page %s" % page)
    dst_dir = os.path.join(wiki, ".archive")
    if not os.path.isdir(dst_dir):
        os.makedirs(dst_dir)
    shutil.move(src, os.path.join(dst_dir, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), page)))
    def forget_page(meta):
        meta["pages"].pop(page, None)
        for k in [k for k in meta["lines"] if k.startswith("pages/%s#" % page)]:
            del meta["lines"][k]
    meta_update(wiki, forget_page)
    rebuild_index(wiki)
    log(wiki, label, "archived pages/%s: %s" % (page, reason), now)


def prune(wiki, apply, now=None):
    """Pages nobody wrote for ARCHIVE_DAYS (pinned ones never) go to .archive/."""
    due = [p["page"] for p in status(wiki, now)["pages"] if p["state"] == "archive_due"]
    if apply:
        for page in due:
            archive(wiki, page, "not written for %d days" % ARCHIVE_DAYS, now=now)
    return due


def pin(wiki, page, on):
    check_name(page)
    if not os.path.isfile(page_path(wiki, page)):
        raise WikiError("no page %s" % page)
    meta_update(wiki, lambda m: m["pages"].setdefault(page, {"created": time.time()}).__setitem__("pinned", bool(on)))


# ---------------------------------------------------------------- the snapshot

def _block(title, text):
    body = (text or "").strip()
    return "### %s\n%s\n" % (title, body or "none")


VERIFY_LINES = 6  # flagged page lines a snapshot lists
VERIFY_CHARS = 700


def _flags(folders):
    """({folder: {rel: {line key: mark}}}, [page-line text]) of the lines whose files changed since they were
    learned. Read only; a failure means no flags for that folder, never a broken snapshot."""
    marks, pages = {}, []
    for folder in folders:
        try:
            if not folder or not os.path.isfile(meta_path(folder)):
                continue
            import prov
            mine, listed = {}, []
            for item in prov.verify_first(folder):
                m = prov.mark(item)
                if item["rel"].startswith("pages/"):
                    listed.append("- %s: %s  %s" % (slash_path(os.path.join(folder, *item["rel"].split("/"))),
                                                    item["text"], m))
                else:
                    mine.setdefault(item["rel"], {})[item["key"]] = m
        except Exception as e:  # noqa: BLE001 - the marks are extra: the snapshot shows without them
            _problem("provenance marks failed: %s: %s" % (type(e).__name__, e))
            continue
        pages += listed
        if mine:
            marks[folder] = mine
    return marks, pages


def slash_path(p):
    return p.replace("\\", "/")


def _marked(folder, rel, text, marks):
    """`text` of memory.md or user.md with the mark after each flagged entry."""
    flagged = marks.get(folder, {}).get(rel)
    if not flagged or not text:
        return text
    import prov
    out = []
    for line in text.split("\n"):
        m = flagged.get(prov.key(rel, line)) if line.startswith("- ") else None
        out.append("%s  %s" % (line.rstrip(), m) if m else line)
    return "\n".join(out)


def identity_wikis_block(identities, limit):
    """A view of other identities' wikis: per identity its soul line and its page index, so a session knows
    which identity knows what and opens a page only when it needs it. `identities`: (name, wiki folder) pairs, with the
    team's wiki third when the identity has one; `limit`: the index lines shown per wiki."""

    def index(folder):
        lines = (_read(os.path.join(folder, "index.md")) or "").strip().splitlines()
        return "\n".join(lines[:limit] + (
            ["... %d more: read %s/index.md" % (len(lines) - limit, slash_path(folder))]
            if len(lines) > limit else [])) or "no pages"
    out = []
    for name, folder, *team in identities:
        out.append("\n".join(["identity %s: %s (pages in %s/pages/)\n%s" % (
            name, soul_about(folder) or "no soul.md", slash_path(folder), index(folder))] + [
            "team %s (pages in %s/pages/)\n%s" % (name, slash_path(t), index(t)) for t in team]))
    return _block("The identities' wikis (each identity's soul line and page index)", "\n\n".join(out) or "no identities yet")


def _in_repo(rec, cwd, checkout=None):
    """Whether the record's repository (its checkout, the main checkout of a worktree, or `checkout`, where a team
    record's is on this machine) holds `cwd`."""
    repo = rec.get("repo") if isinstance(rec.get("repo"), dict) else {}
    here = slash_path(cwd or "").rstrip("/").lower()
    for root in (repo.get("root"), repo.get("main_root"), checkout):
        root = slash_path(str(root or "")).rstrip("/").lower()
        if here and root and (here == root or here.startswith(root + "/")):
            return True
    return False


def memory_shown(wiki, cwd=None, budget=MEMORY_SHOWN):
    """(the memory.md lines a snapshot shows, how many it leaves out). memory.md has no cap: it shows the entries
    learned in the repository at `cwd` first, then the rest, each group newest first (an entry with no record,
    written by hand, counts as newest), as many as fit in `budget` characters; an entry that does not fit is
    passed over for shorter ones after it. The lines keep their file order."""
    rows = _rows(_lines(wiki, "memory"))
    if not rows:
        return [], 0
    try:
        import prov
        recs = prov.lines(wiki)
        keys = [prov.key("memory.md", "- " + e) for _, e in rows]
    except Exception as e:  # noqa: BLE001 - no records: file order, newest (last) first
        _problem("memory records unread: %s: %s" % (type(e).__name__, e))
        recs, keys = {}, [None] * len(rows)
    memo = {}

    def rank(k):
        rec = recs.get(keys[k]) if keys[k] else None
        rec = rec if isinstance(rec, dict) else {}
        when = str(rec.get("said") or rec.get("learned") or "9999")  # when it was said; stamps sort as text
        return (0 if rec and _in_repo(rec, cwd, prov.slug_root(rec, wiki, memo)) else 1, _neg(when), -k)
    chosen, used = set(), 0
    for k in sorted(range(len(rows)), key=rank):
        size = len(rows[k][1]) + 3
        if used + size <= budget:
            chosen.add(k)
            used += size
    return ["- " + rows[k][1] for k in sorted(chosen)], len(rows) - len(chosen)


OWN_SHOWN = 700  # of MEMORY_SHOWN, the most the user's own notes get beside a team's facts


def memories_shown(identity_wiki, team=None, cwd=None):
    """[(wiki folder, the memory.md lines a snapshot shows, how many it leaves out)] of an identity's wikis: its own
    alone, or the team's and then its own, which share one budget (the team gets what the own ones leave)."""
    if not team:
        return [(identity_wiki,) + memory_shown(identity_wiki, cwd)]
    own, left = memory_shown(identity_wiki, cwd, OWN_SHOWN)
    used = sum(len(l) + 1 for l in own)
    return [(team,) + memory_shown(team, cwd, MEMORY_SHOWN - used), (identity_wiki, own, left)]


def _neg(text):
    """A key that sorts `text` (a stamp) newest first."""
    return tuple(-ord(c) for c in text)


def rules_block(shared, identity_wiki=None, team=None):
    """The user's standing rules as the last thing a session's start text says, under a heading of their own
    and apart from the learned facts, or ""."""
    rows = [e for folder in (team, identity_wiki, shared) if folder
            for e in entries_of(_read(os.path.join(folder, "rules.md")))]
    if not rows:
        return ""
    return ("## Rules the user set\nFollow every one of them in all you write and do in this session, unless the "
            "user says otherwise now:\n" + "\n".join("- " + r for r in rows) + "\n")


def habits(shared):
    """The user's general habits, which hold in every session: {file of the shared wiki: its lines}, the preferences and
    corrections of user.md (a line written by hand without a bullet too) and the rules for every identity."""
    return {"user.md": [l.strip() for l in (_read(os.path.join(shared, "user.md")) or "").splitlines() if l.strip()],
            "rules.md": ["- " + e for e in entries_of(_read(os.path.join(shared, "rules.md")))]}


def habit_keys(shared):
    """What tells each line of habits() apart, as a session's record keeps which of them the session was shown."""
    return [sha(rel + " " + l)[:12] for rel, lines in sorted(habits(shared).items()) for l in lines]


def habits_block(shared):
    """habits(), as the start text of a session without an identity ends with them, or ""."""
    lines = habits(shared)
    lines = lines["user.md"] + lines["rules.md"]
    return ("## The user's habits\nThey hold in every session. Follow them in all you write and do, unless the user says "
            "otherwise now:\n" + "\n".join(lines) + "\n") if lines else ""


def _unshown(rel, text, shown):
    """`text` of the shared wiki's file `rel` without the lines whose habit_keys are in `shown`."""
    return "\n".join(l for l in (text or "").splitlines() if sha(rel + " " + l.strip())[:12] not in shown)


def snapshot(shared, identity_wiki=None, identity=None, soul=False, cwd=None, rules=True, team=None, shown=()):
    """What a session gets as it starts, frozen for that session: the identity's soul.md (for
    the identity), the user's profile, and the memory and page index of its identity's wiki and the
    shared wiki. Pages are opened on demand. A line whose files changed since claudentity learned it
    carries `[verify first: ...]`; with no provenance the text is what it always was. `rules` False leaves the
    rules out (a session's start text puts them last, as `rules_block` writes them). `team`: the wiki of the team the
    identity is linked to, shown before the identity's own, which then holds the user's notes for this machine.
    `shown`: the habit_keys of the habits the session has already: they are left out."""
    marks, flagged_pages = _flags([identity_wiki, team, shared])
    # an empty file is left out, not shown as "none": a fresh identity's snapshot was mostly empty blocks
    blocks = []
    if soul and identity_wiki:
        blocks.append(("soul.md (who you are)", _read(os.path.join(identity_wiki, "soul.md"))))
    blocks.append(("user.md (the user: preferences and corrections)",
                   _marked(shared, "user.md", _unshown("user.md", _read(os.path.join(shared, "user.md")), shown), marks)))
    pages = []  # the wikis whose index lists a page: only then does the snapshot say where pages live
    hidden = 0  # memory.md entries the snapshot leaves out

    wikis = []  # (folder, whose it is, what its facts are, its memory.md lines shown, how many are left out)
    for folder, lines, left in memories_shown(identity_wiki, team, cwd) if identity_wiki else ():
        wikis.append((folder, "team %s" % identity, " (facts every member's sessions share)", lines, left)
                     if folder == team else
                     (folder, "identity %s" % identity,
                      " (only on this machine)" if team else " (facts learned in its sessions)", lines, left))
    wikis.append((shared, "the shared wiki", "") + memory_shown(shared, cwd))
    for folder, whose, about, lines, left in wikis:
        if rules:
            text = _read(os.path.join(folder, "rules.md"))
            blocks.append(("rules.md of %s (standing rules: always follow them)" % whose, _marked(
                folder, "rules.md", _unshown("rules.md", text, shown) if folder == shared else text, marks)))
        blocks.append(("memory.md of %s%s" % (whose, about), _marked(folder, "memory.md", "\n".join(lines), marks)))
        hidden += left
        index = _read(os.path.join(folder, "index.md"))
        blocks.append(("index.md of %s (pages in `%s/pages/`)" % (whose, slash_path(folder)), index))
        if (index or "").strip():
            pages.append(folder)
    head = "claudentity wrote this from the wikis when this session started; it stays as it is for this session."
    if team:
        head += (" This identity is linked to a team: the team's facts are shared, the identity's own are only on this "
                 "machine; where the two disagree about this machine, follow the identity's own.")
    if shown:
        head += " The user's habits and rules you were shown before in this session still hold; they are not repeated here."
    if pages:
        head += " Open a page when its `when:` line fits (read it with any file tool)."
    if hidden:
        head += (" %d more learned fact%s are kept beyond this snapshot: search them with claudentity's `recall` command."
                 % (hidden, "" if hidden == 1 else "s"))
    if marks or flagged_pages:
        head += " A line marked `[verify first: ...]` names a file that changed since claudentity learned it: check it before relying on it."
    parts = [SNAPSHOT_HEAD, head, ""]
    kept = [_block(title, text) for title, text in blocks if (text or "").strip()]
    parts.extend(kept or ["Nothing learned yet.\n"])
    if flagged_pages:
        lines, size = [], 0
        for l in flagged_pages[:VERIFY_LINES]:
            if size + len(l) > VERIFY_CHARS:
                break
            lines.append(l)
            size += len(l) + 1
        parts.append(_block("Verify first (their files changed since claudentity learned them)", "\n".join(lines)))
    return "\n".join(parts)
