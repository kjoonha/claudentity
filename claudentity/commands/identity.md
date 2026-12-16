---
description: Find or make an identity (a name, a soul and a memory of its own), list, rename or remove identities, and offer to work as one in this session.
disable-model-invocation: true
argument-hint: "[<what the identity is for, in the user's words> | list | rename <old> <new> | remove <name> | about <name> <soul>]"
---

`$CLAUDENTITY` stands for `sh "${CLAUDE_PLUGIN_ROOT}/bin/claudentity"` (it picks python3 or python itself): write it out in each command, never as a variable. `$CLAUDENTITY identity list` prints JSON: per identity `name`, `about` (its soul), `memory_lines`, `knows` (it learned something), `learned` (its newest three learned lines).

An identity is a name with its own soul (what it is for) and memory (what it has learned). Several near-duplicate identities scatter that memory: reuse is strongly preferred, and make a new identity only when no existing one fits.

Do what `$ARGUMENTS` asks, in the user's language:

- `list`: run `$CLAUDENTITY identity list` and show each identity in one line: name, soul, memory size, its newest learned line.
- `rename <old> <new>`: `$CLAUDENTITY identity rename <old> <new>`. Only its wiki folder is renamed: its sessions, learned lines, journal and `undo` stay its own. Say what changed.
- `remove <name>`: confirm first in one `AskUserQuestion` (its soul and memory size in the question; "Keep it" first). On yes: `$CLAUDENTITY identity remove <name>`. Its wiki is kept aside, not deleted: say where (`wiki_kept_at`), and that moving that folder back to its name brings the identity back whole, while a new identity of the name starts empty. A folder removed before identity ids (a claudentity from before them) gets a new id when moved back: its old learned lines, journal and `undo` do not come back with it.
- `about <name> <soul>`: `$CLAUDENTITY identity soul <name> --about "<soul>"` (at most 200 characters, the user's words).
- Anything else is what the identity is for (none given: ask in one line):
  1. Run `$CLAUDENTITY identity list`. An identity that looks like it (by name, soul, memory or learned lines): ask in one `AskUserQuestion` popup, with the identity's soul and memory size in the question. Options: "Use <identity> as it is" (recommended), "Rename it to <suggested name> and update its soul", "Create a new identity". Rename: `$CLAUDENTITY identity rename <old> <new>`, then `$CLAUDENTITY identity soul <new> --about "<soul>"`.
  2. None looks like it: create it, no question. `$CLAUDENTITY identity add <name> --about "<soul>"`: name in lowercase letters, digits and `-`, at most 24, starting with a letter (not `shared`); soul at most 200 characters, in the user's words. Tell the user the name and soul in one line.
  3. Offer to work as it in this session. The session id is in the SessionStart context ("claudentity session id: ...", "This session (id ...)" or "(session id <id>, ...)"). If the context says the session already works as an identity X (and X is not the identity chosen), ask "Already working as X; switch to <identity>?" and run `be` only on yes; otherwise ask "Work as <identity> in this session?" (yes first). Both are one `AskUserQuestion`. Yes: `$CLAUDENTITY be <identity> --session <id>`, then work from the snapshot it prints. No id in your context: do not bind, and say the user can start a new session and say they want to work as <identity>.

Quote the user's text exactly as given in `"..."`; if it holds `"`, `$` or a backtick, ask the user for a shorter wording instead.
