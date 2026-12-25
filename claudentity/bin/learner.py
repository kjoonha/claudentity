"""The call of the small model through the user's own claude: its settings, what it costs, and what stops it (a usage limit, a
claude that is not there)."""
import datetime
import json
import locale
import os
import re
import subprocess
import time

import core
import files
import learnbase
import learnlog
from learnbase import NL

TIMEOUT = 300  # seconds the model call may take
CLAUDE_WAIT = 60  # seconds an extraction waits for a claude that is not there: Claude Code's update takes it away for some
CLAUDE_POLL = 2  # seconds between two looks for it
# in place of Claude Code's own system prompt, some 2,000 tokens on tools and coding that the learner has no use for.
# No quote and no line break in it: it is an argument, and on Windows it may go through claude.cmd
SYSTEM_PROMPT = "You read what the work of a coding agent left behind and answer with the JSON the instructions ask for, nothing else."
# every prompt is read once: writing it to the prompt cache costs up to twice the input price, and nothing reads it back
NO_CACHE = {"DISABLE_PROMPT_CACHING": "1"}
# the user's settings that log claude in: without them a learner of a user who logs in through a helper or a
# gateway starts logged out and every extraction fails (issue #1)
CREDENTIAL_KEYS = ("apiKeyHelper", "awsAuthRefresh", "awsCredentialExport", "gcpAuthRefresh", "customHeadersHelper",
                   "forceLoginMethod", "forceLoginOrgUUID", "forceLoginGatewayUrl")


def learner_settings():
    """The learner's own settings file: the user's env (a proxy, a key) and how they log in, and no hooks, so no
    hook or plugin runs in it. Returns the path, or None if unwritable."""
    user = core.user_json(os.path.join(core.claude_config_dir(), "settings.json"))
    env = dict(user.get("env") or {}, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDENTITY_LEARNER="1", **NO_CACHE)
    env.pop("CLAUDE_CODE_PLUGIN_DIRS", None)
    lean = dict((k, user[k]) for k in CREDENTIAL_KEYS if k in user)
    lean["env"] = env
    # `--setting-sources project` still reads the CLAUDE.md and rules of every folder above learn/, and the user's home
    # is one of them. "**" and not their names: with only those left out, an AGENTS.md beside them came in
    lean["claudeMdExcludes"] = ["**"]
    path = os.path.join(learnbase.learn_dir(), "learner-settings.json")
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
    return os.path.join(learnbase.learn_dir(), "limit.json")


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
        try:
            argv = core.claude_argv()  # looked up each time: the update may put it elsewhere
            exe = core.shim_exe(argv[0])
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
    cfg = learnbase.settings()
    os.makedirs(learnbase.learn_dir(), exist_ok=True)
    cmd = ["-p", "--model", str(cfg["model"]), "--output-format", "json",
           "--system-prompt", SYSTEM_PROMPT, "--tools", "", "--no-session-persistence", "--disable-slash-commands"]
    lean = learner_settings()
    if lean:  # the user's plugins and hooks stay out; `project` is the empty learn/ folder
        cmd += ["--setting-sources", "project", "--settings", lean]
    # no Claude session variables (the learner is not nested in this session), no plugin dirs
    env = core.child_env()
    env.update(NO_CACHE, CLAUDENTITY_LEARNER="1")
    p = start_claude(cmd, wait, input=prompt.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                     cwd=learnbase.learn_dir(), env=env)
    if core.timed_out(p):
        # an extraction takes seconds (measured: 2 to 6): one that hangs this long waits on something else,
        # so say what it printed before it was stopped (seen live: only "took more than 300 s", no cause)
        said = learnbase.first_line(printed(p.stderr)) or learnbase.first_line(printed(p.stdout))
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
                                                        or learnbase.first_line(printed(p.stderr) or printed(p.stdout))))
    try:
        env_json = json.loads(out)
    except ValueError:
        raise RuntimeError("claude -p printed no JSON: %s" % learnbase.first_line(out))
    if not isinstance(env_json, dict) or env_json.get("is_error"):
        raise failure("claude -p failed: %s" % learnbase.first_line(out))
    return parse_answer(env_json.get("result"))


def bill(out, session):
    """Record what the call that printed `out` cost, and return it: 0 when it names no cost."""
    try:
        cost = max(0.0, float(json.loads(out).get("total_cost_usd") or 0))
    except (TypeError, ValueError, AttributeError):
        return 0
    try:
        learnbase.add_cost(session, cost)
    except (IOError, OSError, core.StateError) as e:  # the answer is kept all the same
        learnbase.note("cost of %s not recorded: %s" % (session, e))
    return cost


def failed_answer(out):
    """What a failed `claude -p --output-format json` says went wrong ("Not logged in · ..."), or ""."""
    try:
        got = json.loads(out)
    except ValueError:
        return ""
    if not isinstance(got, dict):
        return ""
    said = learnbase.first_line(str(got.get("result") or ""))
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
        raise RuntimeError("the model's answer is not the JSON asked for: %s" % learnbase.first_line(text))
    # half of a surrogate pair ("\ud800" is valid JSON) goes into no file, the queue's neither: it becomes "?"
    answer = json.loads(json.dumps(answer, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8"))
    answer.setdefault("items", [])
    journal = answer.get("journal")
    journal = [journal] if isinstance(journal, str) else journal if isinstance(journal, list) else []
    answer["journal"] = [j for j in journal if isinstance(j, str) and j.strip()][:3]
    for item in answer["items"]:
        if isinstance(item, dict) and "unforgets" in item:
            got = learnlog.unforget_tags(item.pop("unforgets"))
            if got:
                item["unforgets"] = got
    return answer
