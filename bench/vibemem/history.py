"""An earlier mini-swe-agent trajectory as a Claude Code transcript (JSONL). Both learners read the same file.

- the first user message: the issue text inside <pr_description>, without the harness's instructions (they are no user's words);
- an assistant message: its reasoning, then its content, as text (the content is empty in most messages, and CONTRACT.md 4.5
  says to read the reasoning), then one Bash call per command;
- a tool message: the output the agent saw (at most 10,000 characters, as the harness cut it). A failed command is an error that
  starts with "Exit code N", as Claude Code writes it;
- the exit message: the patch that agent submitted, as its last text. It is the past agent's own work, not a reference patch;
- the time: made up, a day per trajectory in issue order (the harness's own clock says nothing, CONTRACT.md 3.2)."""
import datetime
import json
import re
import uuid

CWD = "/testbed"
ISSUE = re.compile(r"<pr_description>\s*(?:Consider the following PR description:)?\s*(.*?)\s*</pr_description>", re.S)
OUTPUT = re.compile(r"\A<returncode>.*?</returncode>\s*(?:<output>\n?(.*?)\n?</output>\s*)?\Z", re.S)


def number(instance_id):
    return int(instance_id.rsplit("-", 1)[1])


def seen(message):
    """The output the agent saw, without the harness's wrapper."""
    text = str(message.get("content") or "")
    m = OUTPUT.match(text)
    return (m.group(1) or "") if m else text


def convert(messages, session, day):
    lines, parent = [], None
    clock = datetime.datetime(2026, 12, 1) + datetime.timedelta(days=day)

    def add(kind, content):
        nonlocal parent, clock
        clock += datetime.timedelta(seconds=5)
        uid = str(uuid.uuid5(uuid.NAMESPACE_OID, "%s/%d" % (session, len(lines))))
        msg = {"role": kind, "content": content}
        if kind == "assistant":
            msg.update(id="msg_%s" % uid.replace("-", "")[:24], type="message", model="claude-sonnet", stop_reason=None,
                       stop_sequence=None, usage={"input_tokens": 0, "output_tokens": 0})
        lines.append(json.dumps({"parentUuid": parent, "isSidechain": False, "userType": "external", "cwd": CWD, "sessionId": session,
                                 "version": "2.1.358", "gitBranch": "", "type": kind, "message": msg, "uuid": uid,
                                 "timestamp": clock.strftime("%Y-%m-%dT%H:%M:%S.000Z")}, ensure_ascii=False))
        parent = uid

    ids, results = {}, []

    def flush():
        if results:
            add("user", list(results))
            del results[:]
    for m in messages:
        role = m.get("role")
        if role == "tool":
            extra, call = m.get("extra") or {}, m.get("tool_call_id")
            if call not in ids:
                continue
            rc, out = extra.get("returncode"), seen(m)
            submitted = extra.get("exception_info") == "action was not executed"
            block = {"type": "tool_result", "tool_use_id": ids.pop(call), "content": "(submitted)" if submitted else out or "(no output)"}
            if rc not in (0, None) and not submitted:
                block.update(is_error=True, content="Exit code %s\n%s" % (rc, out))
            results.append(block)
            continue
        flush()
        if role == "user":
            text = str(m.get("content") or "")
            found = ISSUE.search(text)
            add("user", found.group(1) if found else text)
        elif role == "assistant":
            text = "\n\n".join(t.strip() for t in (m.get("reasoning_content"), m.get("content")) if t and t.strip())
            blocks = [{"type": "text", "text": text}] if text else []
            for a in (m.get("extra") or {}).get("actions") or []:
                tid = "toolu_%s_%d" % (uuid.uuid5(uuid.NAMESPACE_OID, session).hex[:12], len(lines) * 100 + len(blocks))
                ids[a.get("tool_call_id")] = tid
                blocks.append({"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": str(a.get("command") or "")}})
            if blocks:
                add("assistant", blocks)
        elif role == "exit":
            for tid in ids.values():
                results.append({"type": "tool_result", "tool_use_id": tid, "content": "(submitted)"})
            ids.clear()
            flush()
            if str(m.get("content") or "").strip():
                add("assistant", [{"type": "text", "text": "I submitted this patch:\n\n%s" % m["content"]}])
    return lines
