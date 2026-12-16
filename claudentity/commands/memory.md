---
description: See and control what claudentity remembers - list, search, rules, forget, undo, why, pause, resume, exclude a folder.
disable-model-invocation: true
argument-hint: "[search <words> | rules | pin <rule> | unpin <rule> | forget <text> | undo | why <text> | pause | resume | exclude [folder] | include [folder] | status]"
---

`$CLAUDENTITY` stands for `sh "${CLAUDE_PLUGIN_ROOT}/bin/claudentity"` (it picks python3 or python itself): write it out in each command, never as a variable. The session id is in the SessionStart context ("session id ...", "claudentity session id: ..." or "This session (id ...)"). The identity is the one this session works as; with none, `--identity` is left out (claudentity picks the only identity) unless the user named one.

Do what `$ARGUMENTS` asks, then show the result in a few lines, in the user's language. Change nothing else.

- (nothing): `$CLAUDENTITY learned --session <id> --limit 10` (no id: `$CLAUDENTITY learned --limit 10`) and `$CLAUDENTITY learn status`. Show the newest facts, one per line, then one line: learning on or paused, excluded folders, today's cost, and the newest extraction's failure when `learn status` gives `last_error` (learning may be failing every time: say so plainly). End with one line naming what the user can type: `/claudentity:memory search <words>`, `rules`, `pin <rule>`, `forget <text>`, `undo`, `why <text>`, `pause`, `exclude`.
- `search <words>`: `$CLAUDENTITY recall "<words>"`. Show the lines it found, one per line with where each lives (an identity's memory, a page, or the journal of a past session), best first.
- `rules`: `$CLAUDENTITY rules [--identity <identity>]`. Show the identity's rules (every session of it is shown them whole) and how full rules.md is (`chars` of `cap`). When it is full or nearly, offer to merge or unpin some.
- `pin <rule>`: `$CLAUDENTITY rules add "<rule>" [--identity <identity>]` (a rule for every identity: `--identity shared`). Say it was added; when rules.md is full, say so and show the rules so the user can unpin one.
- `unpin <rule>`: `$CLAUDENTITY rules remove "<piece of the rule>" [--identity <identity>]`. Say which rule was taken out. It is gone, not moved: say `$CLAUDENTITY rules add` puts it back.
- `forget <text>`: `$CLAUDENTITY forget "<text>" [--identity <identity>]`. It removes the line (`removed`), the journal lines tagged with it (`journal_removed`), and keeps it from being learned again. Then read `candidates`: journal lines without a tag that search found for it. Take out every one that states the forgotten fact (in any words) with `$CLAUDENTITY forget --journal <ref> [<ref> ...] [--identity <identity>]`, and leave the others. Tell the user which line was removed and which journal lines went. `undo` right after puts all of it back.
- `undo`: `$CLAUDENTITY undo [--identity <identity>]`. It reverts only the newest learning, once. Say what was put back; when it refuses (the files changed since, or the newest is already undone), say why: it never reaches an older learning.
- `why <text>`: `$CLAUDENTITY why "<text>" [--identity <identity>]`. Say when and from which session the line came, whether the user said it or the session saw it, and whether its files still match.
- `pause` / `resume`: `$CLAUDENTITY learn pause` / `$CLAUDENTITY learn resume`. Paused, claudentity reads no session at all until resumed.
- `exclude [folder]` / `include [folder]`: `$CLAUDENTITY learn exclude "<folder>"` / `$CLAUDENTITY learn exclude "<folder>" --remove`; the folder defaults to the session's working folder. claudentity never reads a session in an excluded folder or below it (a client's repository, say).
- `status`: `$CLAUDENTITY learn status`. When it gives `last_error`, show it: the newest extraction failed, and learning may be failing every time.

Quote the user's text exactly as given in `"..."`; if it holds `"`, `$` or a backtick, ask the user for a shorter piece of the line instead.
