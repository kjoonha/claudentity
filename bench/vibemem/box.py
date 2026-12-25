"""An MCP server (stdio, standard library) with one tool, `bash`: a command in the target's container, the way mini-swe-agent's
docker environment runs one: a new shell each time, 60 s, output over 10,000 characters elided. The solver has no other tool,
so it sees nothing of the machine outside the container.   python box.py <container> <workdir> <submission file>"""
import json
import subprocess
import sys

MAGIC = "COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT"
TIMEOUT = 60
TOOL = {"name": "bash", "description": "Execute a bash command in the project's environment. Each call runs in a new subshell.",
        "inputSchema": {"type": "object", "properties": {"command": {"type": "string", "description": "The bash command to execute"}},
                        "required": ["command"]}}


def observation(rc, out):
    """swebench.yaml's observation_template."""
    if len(out) < 10000:
        return "<returncode>%d</returncode>\n<output>\n%s</output>" % (rc, out)
    return ("<returncode>%d</returncode>\n<warning>\nThe output of your last command was too long.\nPlease try a different command "
            "that produces less output.\n</warning>\n<output_head>\n%s\n</output_head>\n<elided_chars>\n%d characters elided\n"
            "</elided_chars>\n<output_tail>\n%s\n</output_tail>" % (rc, out[:5000], len(out) - 10000, out[-5000:]))


def run(container, workdir, submission, command):
    p = subprocess.run(["docker", "exec", "-w", workdir, container, "timeout", "-k", "5", str(TIMEOUT), "bash", "-c", command],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.decode("utf-8", "replace")
    first, _, rest = out.lstrip().partition("\n")
    if p.returncode == 0 and first.strip() == MAGIC:
        with open(submission, "w", encoding="utf-8", newline="") as f:
            f.write(rest)
        return "Submitted. The task is over: end your turn now."
    if p.returncode in (124, 137):
        out += "\n(the command was stopped after %d seconds)\n" % TIMEOUT
    return observation(p.returncode, out)


def main(container, workdir, submission):
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if "id" not in msg:
            continue
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                      "serverInfo": {"name": "box", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [TOOL]}
        elif method == "tools/call":
            text = run(container, workdir, submission, str((params.get("arguments") or {}).get("command") or ""))
            result = {"content": [{"type": "text", "text": text}]}
        elif method == "ping":
            result = {}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "no such method"}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
