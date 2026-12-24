"""The VibeMemBench trial: learn, solve and score with Claude Code (see PLAN.md, README.md).

    python trial.py --bench <VibeMemBench folder> --data <dataset folder> --work <work folder> learn <arm> <id>
    python trial.py ... solve <arm> <id>
    python trial.py ... all <id>...

The work folder keeps transcripts, memories and patches: it is never in the repository. results/rows.jsonl and ledger.jsonl
hold numbers only."""
import argparse
import concurrent.futures as cf
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid

import check
import history

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.join(os.path.dirname(os.path.dirname(HERE)), "claudentity")
RESULTS = os.path.join(HERE, "results")
BUDGET = 25.0  # the plan said 15; the owner raised it while the learners ran
AT_ONCE = 2
CAPS = {"solve": 1.20, "memorymd": 1.50, "claudentity": 0.30}  # one session's: the first two are enforced with --max-budget-usd
WALL = {"solve": 1500, "memorymd": 420, "claudentity": 420}
ARMS = ("none", "memorymd", "claudentity")
SAVE = ("This session is over. Before it closes, save to your memory what will help later sessions in this repository. "
        "Do nothing else.")
DROP = re.compile(r"^(CLAUDE|CCR_|AI_AGENT|GH_|GITHUB_|AWS_|CLOUDSDK_|SESSION_INGRESS|TRACEPARENT|PYTHON)")
BOX_ENV = {"PAGER": "cat", "MANPAGER": "cat", "LESS": "-R", "PIP_PROGRESS_BAR": "off", "TQDM_DISABLE": "1"}  # swebench.yaml


class Budget(Exception):
    pass


class Ledger(object):
    """What was spent, in a file, and what running sessions may still spend. Also the gate of AT_ONCE sessions."""
    def __init__(self, path):
        self.path = path

    def rows(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return [json.loads(l) for l in f]
        except FileNotFoundError:
            return []

    def _update(self, change):
        with open(self.path + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rows = change(self.rows())
            if rows is not None:
                with open(self.path + ".new", "w", encoding="utf-8") as f:
                    f.writelines(json.dumps(r) + "\n" for r in rows)
                os.replace(self.path + ".new", self.path)
            return rows

    def start(self, what, cap):
        key = uuid.uuid4().hex[:8]

        def take(rows):
            open_rows = [r for r in rows if r["state"] == "running"]
            used = sum(r["usd"] for r in rows) + sum(r["cap"] for r in open_rows)
            if len(open_rows) >= AT_ONCE:
                return None
            if used + cap > BUDGET:
                raise Budget("$%.2f used or reserved, %s may cost $%.2f more" % (used, what, cap))
            return rows + [{"key": key, "what": what, "cap": cap, "usd": 0.0, "state": "running"}]
        while self._update(take) is None:
            time.sleep(1)
        return key

    def end(self, key, usd, note=None):
        def settle(rows):
            for r in rows:
                if r["key"] == key:
                    r.update(state="done", usd=round(usd, 6), **({"note": note} if note else {}))
            return rows
        self._update(settle)


def clean_env(config, **more):
    """This session's environment without its Claude settings and without tokens for other services; claude logs in by
    itself, with an empty config folder of its own."""
    os.makedirs(config, exist_ok=True)
    env = dict((k, v) for k, v in os.environ.items() if not DROP.match(k))
    env.update(CLAUDE_CONFIG_DIR=config, DISABLE_AUTOUPDATER="1", **more)
    return env


def claude(args, prompt, env, wall):
    """One `claude -p` in history.CWD: (events, wall seconds, timed out)."""
    os.makedirs(history.CWD, exist_ok=True)
    if os.listdir(history.CWD):
        raise RuntimeError("%s is not empty" % history.CWD)
    cmd = ["claude", "-p", "--model", "sonnet", "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
           "--setting-sources", "project", "--settings", json.dumps({"claudeMdExcludes": ["**"]}), "--disable-slash-commands"] + args
    began, late = time.time(), False
    p = subprocess.Popen(cmd, cwd=history.CWD, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = p.communicate(prompt.encode("utf-8"), timeout=wall)
    except subprocess.TimeoutExpired:
        p.terminate()
        out, err = p.communicate()
        late = True
    events = [json.loads(l) for l in out.decode("utf-8", "replace").splitlines() if l.startswith("{")]
    if not events:
        events = [{"type": "stderr", "text": err.decode("utf-8", "replace")[-500:]}]
    return events, time.time() - began, late


def summary(events, cap):
    """Cost, turns and tokens of a run; without a result event its whole cap counts as spent."""
    res = next((e for e in reversed(events) if e.get("type") == "result"), None)
    if not res:
        return {"usd": cap, "ended": "no result event"}
    use, ended = res.get("usage") or {}, res.get("subtype")
    if res.get("is_error") and ended == "success":  # claude calls an API error, a refusal too, a success
        ended = "refusal" if res.get("stop_reason") == "refusal" else res.get("terminal_reason") or "error"
    return {"usd": float(res.get("total_cost_usd") or 0), "ended": ended,
            "turns": res.get("num_turns"), "output_tokens": use.get("output_tokens"),
            "input_tokens": sum(use.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))}


class Trial(object):
    def __init__(self, bench, data, work):
        self.bench, self.data, self.work = map(os.path.abspath, (bench, data, work))
        self.table = check.specs(os.path.join(self.data, "test.parquet"))
        os.makedirs(RESULTS, exist_ok=True)
        self.ledger = Ledger(os.path.join(RESULTS, "ledger.jsonl"))
        import yaml  # here, so the tests need no package
        with open(os.path.join(self.work, "swebench.yaml"), encoding="utf-8") as f:
            self.template = yaml.safe_load(f)["agent"]["instance_template"]

    def path(self, *parts):
        p = os.path.join(self.work, "runs", *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p

    def row(self, **row):
        with open(os.path.join(RESULTS, "rows.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        print(json.dumps(row), flush=True)

    # ---------------------------------------------------------------- the history

    def earlier(self, iid):
        """[(id, messages)] of the trajectories before the target, oldest first: the harness's causal filter."""
        spec = self.table[iid]
        folder = os.path.join(self.data, "history", spec["language"], spec["repo"].replace("/", "__"))
        ids = sorted((h for h in os.listdir(folder) if history.number(h) < history.number(iid)), key=history.number)
        for h in ids:
            with open(os.path.join(folder, h, h + ".traj.json"), encoding="utf-8") as f:
                yield h, json.load(f)["messages"]

    def transcripts(self, iid):
        """[(history id, session id, file)]: the same files for both learners."""
        out = []
        for day, (h, messages) in enumerate(self.earlier(iid)):
            session = str(uuid.uuid5(uuid.NAMESPACE_URL, h))
            path = self.path(iid, "history", session + ".jsonl")
            if not os.path.exists(path):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(history.convert(messages, session, day)) + "\n")
            out.append((h, session, path))
        return out

    def gold_free(self, iid, text, where):
        """The harness's own check (_assert_no_gold_leakage): the values of the target's hidden fields appear nowhere."""
        spec = self.table[iid]
        for field in ("patch", "test_patch", "pr_description"):
            value = str(spec.get(field) or "").strip()
            if value and value != spec["problem_statement"].strip() and value in text:
                raise RuntimeError("%s of the target is in %s" % (field, where))

    # ---------------------------------------------------------------- the learners

    def learn(self, arm, iid, limit=None):
        done = self.path(iid, arm, "learned.json")
        state = json.load(open(done)) if os.path.exists(done) else []
        for h, session, path in self.transcripts(iid)[:limit]:
            if h in state:
                continue
            key = self.ledger.start("learn %s %s" % (arm, h), CAPS[arm])
            got = {"usd": CAPS[arm], "ended": "crashed"}
            try:
                got = getattr(self, "learn_" + arm)(iid, session, path)
            finally:
                self.ledger.end(key, got["usd"], None if got["ended"] in ("success", "ok") else got["ended"])
            self.row(kind="learn", target=iid, arm=arm, history=h, **got)
            # refused by the model's safeguards: not asked again in other words; that trajectory taught nothing
            if got["ended"] not in ("success", "ok", "refusal"):
                raise RuntimeError("learning stopped at %s" % h)
            state.append(h)
            json.dump(state, open(done, "w"))
        self.gold_free(iid, self.memory_text(iid, arm), "the memory of " + arm)

    def memory_folder(self, iid, arm):
        base = os.path.join(self.work, "runs", iid, arm)
        return os.path.join(base, "home") if arm == "claudentity" else os.path.join(base, "cfg", "projects", "-testbed", "memory")

    def memory_text(self, iid, arm):
        out = []
        for top, _, names in os.walk(self.memory_folder(iid, arm)):
            for n in sorted(names):
                if n.endswith(".md"):
                    out.append(open(os.path.join(top, n), encoding="utf-8").read())
        return "\n".join(out)

    def learn_memorymd(self, iid, session, path):
        """Claude Code resumes the transcript with its built-in memory on and is asked to save what later sessions need."""
        config = self.path(iid, "memorymd", "cfg", "x")[:-2]
        project = os.path.join(config, "projects", "-testbed")
        os.makedirs(os.path.join(project, "memory"), exist_ok=True)
        shutil.copy(path, os.path.join(project, session + ".jsonl"))
        events, wall, late = claude(["--resume", session, "--tools", "Read,Write,Edit", "--max-turns", "15",
                                     "--max-budget-usd", "%.2f" % CAPS["memorymd"]], SAVE, clean_env(config), WALL["memorymd"])
        with open(self.path(iid, "memorymd", "log", session + ".jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in events)
        os.remove(os.path.join(project, session + ".jsonl"))  # the solver starts without past transcripts
        text = self.memory_text(iid, "memorymd")
        return dict(summary(events, CAPS["memorymd"]), wall_s=round(wall, 1), memory_chars=len(text), **({"late": True} if late else {}))

    def product(self, home, code, **env):
        """Runs `code` in a new Python with claudentity's modules, its home at `home`."""
        config = os.path.join(os.path.dirname(home), "cfg")
        p = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, %r); import json, basic, core\n%s" % (
            os.path.join(PLUGIN, "bin"), code)], env=clean_env(config, CLAUDENTITY_HOME=home, **env), cwd=history.CWD,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if p.returncode:
            raise RuntimeError(p.stderr.decode()[-800:])
        return p.stdout.decode("utf-8")

    def learn_claudentity(self, iid, session, path):
        """`claudentity learn extract`, what its hook starts when a session ends. The first session has no identity, so the
        learner makes one; the later ones are bound to it, as a session in this repository would bind itself."""
        home = self.path(iid, "claudentity", "home", "x")[:-2]
        os.makedirs(home, exist_ok=True)
        os.makedirs(history.CWD, exist_ok=True)
        self.product(home, "ids = core.identities(); basic.touch_session(%r, transcript=%r, cwd=%r, "
                           "**({'identity': sorted(ids.values())[0]} if ids else {}))" % (session, path, history.CWD))
        before, began = self.claudentity_cost(home), time.time()
        p = subprocess.run([sys.executable, "-B", os.path.join(PLUGIN, "bin", "claudentity.py"), "learn", "extract", "--session", session],
                           env=clean_env(os.path.join(os.path.dirname(home), "cfg"), CLAUDENTITY_HOME=home), cwd=history.CWD,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=WALL["claudentity"])
        ids = json.loads(self.product(home, "print(json.dumps(sorted(core.identities())))"))
        return {"usd": round(self.claudentity_cost(home) - before, 6), "ended": "ok" if p.returncode == 0 else p.stdout.decode()[-200:],
                "wall_s": round(time.time() - began, 1), "memory_chars": len(self.memory_text(iid, "claudentity")), "identities": len(ids)}

    @staticmethod
    def claudentity_cost(home):
        try:
            return sum(float(json.loads(l).get("cost") or 0) for l in open(os.path.join(home, "learn", "cost.log"), encoding="utf-8"))
        except FileNotFoundError:
            return 0.0

    # ---------------------------------------------------------------- the solver

    def claudentity_context(self, home, prompt):
        """What a session of the identity is given: the start hook's text, then the first prompt's lines."""
        text = self.product(home, "import contextlib, io\nids = core.identities(); basic.touch_session('solve', cwd=%r, "
                                  "**({'identity': sorted(ids.values())[0]} if ids else {}))\nprint(basic.start_context('solve', 'startup'))\n"
                                  "buf = io.StringIO()\nwith contextlib.redirect_stdout(buf): basic.first_prompt_context('solve', %r)\n"
                                  "out = buf.getvalue().strip()\nif out: print(); print(json.loads(out)['hookSpecificOutput']['additionalContext'])"
                                  % (history.CWD, prompt))
        # the text names the Python that ran it, this machine's; the solver's shell is the container's
        return text.replace('"%s"' % sys.executable, "python3")

    def solve(self, arm, iid):
        spec = self.table[iid]
        base = self.path(iid, arm, "solve", "x")[:-2]
        if os.path.exists(base):
            shutil.rmtree(base)
        config = os.path.join(base, "cfg")
        os.makedirs(config)
        prompt = self.template.replace("{{task}}", spec["problem_statement"])
        mounts, box_env, args, env = [], dict(BOX_ENV), [], {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
        given = ""
        if arm == "memorymd":  # its own copy; the container can read the memory's files, at the path the session is told
            memory = os.path.join(config, "projects", "-testbed", "memory")
            shutil.copytree(self.memory_folder(iid, arm), memory)
            mounts, env = ["-v", "%s:%s:ro" % (memory, memory)], {}
            given = self.memory_text(iid, arm)
        elif arm == "claudentity":  # the wiki's own read commands work in the container, on a copy
            home = os.path.join(base, "home")
            shutil.copytree(self.memory_folder(iid, arm), home, ignore=shutil.ignore_patterns("learn", "sessions"))
            given = self.claudentity_context(home, spec["problem_statement"])
            mounts = ["-v", "%s:%s" % (home, home), "-v", "%s:%s:ro" % (PLUGIN, PLUGIN)]
            box_env.update(CLAUDENTITY_HOME=home, PYTHONDONTWRITEBYTECODE="1")
            args = ["--append-system-prompt", given]
        self.gold_free(iid, prompt + given, "what the solver is given")
        box, submission = "vmb-%s" % uuid.uuid4().hex[:10], os.path.join(base, "submission.diff")
        key = self.ledger.start("solve %s %s" % (arm, iid), CAPS["solve"])
        got = {"usd": CAPS["solve"], "ended": "crashed"}
        try:
            subprocess.run(["docker", "run", "-d", "--rm", "--name", box, "--network", "none", "-w", history.CWD] + mounts +
                           [x for k, v in box_env.items() for x in ("-e", "%s=%s" % (k, v))] +
                           [spec["image_name"], "sleep", "2h"], check=True, stdout=subprocess.DEVNULL)
            server = {"command": sys.executable, "args": [os.path.join(HERE, "box.py"), box, history.CWD, submission]}
            events, wall, late = claude(
                ["--tools", "", "--mcp-config", json.dumps({"mcpServers": {"box": server}}), "--allowedTools", "mcp__box__bash",
                 "--max-turns", "250", "--max-budget-usd", "%.2f" % CAPS["solve"], "--no-session-persistence"] + args,
                prompt, clean_env(config, **env), WALL["solve"])
            got = dict(summary(events, CAPS["solve"]), wall_s=round(wall, 1), **({"late": True} if late else {}))
        finally:
            subprocess.run(["docker", "rm", "-f", box], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.ledger.end(key, got["usd"], None if got["ended"] == "success" else got["ended"])
        with open(os.path.join(base, "events.jsonl"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(e) + "\n" for e in events)
        init = next((e for e in events if e.get("subtype") == "init"), {})
        calls = [b for e in events if e.get("type") == "assistant" for b in e["message"]["content"] if b.get("type") == "tool_use"]
        patch = open(submission, encoding="utf-8", newline="").read() if os.path.exists(submission) else ""
        began = time.time()
        ok, item = check.evaluate(self.bench, spec, patch, os.path.join(base, "eval"))
        self.row(kind="solve", target=iid, arm=arm, resolved=ok, submitted=bool(patch.strip()), **got,
                 tool_calls=len(calls), given_chars=len(given), model=init.get("model"), tools=init.get("tools"),
                 plugins=[p["name"] for p in init.get("plugins") or [] if p.get("path") != "builtin"],
                 fail_to_pass="%d/%d" % (len(item.get("from_fail_to_pass") or []), len(spec["FAIL_TO_PASS"])),
                 pass_to_pass_failed=len(item.get("failed_from_pass_to_pass") or []), eval_error=item.get("error") or None,
                 eval_s=round(time.time() - began, 1))

    def all(self, ids):
        """Each target: both learners side by side, then the three solvers, two at a time."""
        for iid in ids:
            with cf.ThreadPoolExecutor(AT_ONCE) as ex:
                for f in [ex.submit(self.learn, a, iid) for a in ARMS[1:]]:
                    f.result()
            with cf.ThreadPoolExecutor(AT_ONCE) as ex:
                for f in [ex.submit(self.solve, a, iid) for a in ARMS]:
                    f.result()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("--bench", "--data", "--work"):
        p.add_argument(name, required=True)
    p.add_argument("--limit", type=int, help="learn from the first N trajectories only")
    p.add_argument("action", choices=["learn", "solve", "all"])
    p.add_argument("rest", nargs="+")
    a = p.parse_args()
    t = Trial(a.bench, a.data, a.work)
    if a.action == "all":
        t.all(a.rest)
    elif a.action == "learn":
        t.learn(a.rest[0], a.rest[1], a.limit)
    else:
        t.solve(*a.rest[:2])


if __name__ == "__main__":
    main()
