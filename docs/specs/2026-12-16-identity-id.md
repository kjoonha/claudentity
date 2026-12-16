# Identity ids: rename and remove become one folder move

Date: 2026-12-16. Status: proposed.

## Problem

An identity's name is written in 14 places on disk: state.json, the wiki folder, the soul.md heading, the journal
folder, every session record, every learned.log row, every undo record (with absolute paths into the wiki folder),
queue files, lock names and more. `identity rename` on main updates four of them; the journal, undo records and
others keep the old name. Three rounds of fixes on `fix-review-findings` made rename and remove move everything,
with a "moving" state, per-step reruns and a deadline, about 300 more lines, and every review still found new ways
for a half-done move to get stuck or to touch a newer identity of the same name.

The cause is the design: a name that can change is used as the key. Any rename then has to rewrite many files, and
no sequence of file operations is atomic.

## Design

Each identity gets an id that never changes. Everything inside claudentity refers to the id; the name exists in one
place only: the wiki folder's name.

- **Wiki folder stays named by the name**: `<wiki_path>/identities/<name>/`. Users read and edit the wiki and keep
  it in git (README), so the folder keeps its readable name.
- **The id lives in the folder**: a small file `identities/<name>/.id` holding a random id (12 hex characters),
  written once when the identity is made and never rewritten.
- **The list of identities is the folders**: an identity is a folder under `identities/` whose name matches the
  name rule (`^[a-z][a-z0-9-]{0,23}$`). `state.json`'s `identities` map goes away; with it the file goes, since
  it holds nothing else.
- **Everything else is keyed by id**:
  - `journal/<id>/` (the unbound journal stays `journal/_unbound/`)
  - session records: `identity` holds the id
  - learned.log rows: `identity` holds the id (`shared` stays `shared`)
  - undo records: `identity` holds the id; file paths are stored relative to the identity's wiki folder and
    resolved through the id when undoing
  - queue entries of bound sessions and lock names (`learn-identity-<id>`)
- **Showing a name**: commands, the learned line and the mod look the id up in the folders (id → name) when they
  show it. An id no folder has any more is shown as removed.

### What the commands become

| Command | Now | With ids |
|---|---|---|
| `identity rename a b` | move the folder, rewrite state, sessions, learned.log, soul heading; journal and undo left behind | move the folder `a` → `b`. One operation: it happens or it doesn't. Then the soul.md heading is updated; that is cosmetic (nothing reads it) and a failure is only reported. |
| `identity remove a` | move the folder aside, pop state; sessions, journal, learned rows and undo keep the name | move the folder to `a.removed-<stamp>`. One operation. The id's journal, learned rows and undo records stay where they are, unused. |
| `identity add a` after a remove | inherits the old journal, learned lines and undo | new folder, new id: nothing is shared with the removed one |
| put a removed identity back | not supported | move `a.removed-<stamp>` back to `a`: the id is the same, so its journal, learned lines and undo history come back with it |

Deleted from `fix-review-findings` (not carried over): the `moving` state, reruns that finish a cut-short move,
`MOVE_WAIT` and the 75 s deadline, moving journals and setting stale ones aside, rewriting learned.log, undo records
and session records on rename or remove, and pruning undo records of removed identities.

### Edge cases

- **A folder without `.id`** (made by hand, or by an older claudentity): it gets an id the first time it is seen.
- **Two folders with the same id** (the user copied one): the command that finds it stops and names both folders,
  rather than guessing which one is the identity.
- **Records of a removed id**: lists and recall skip ids no folder has; sessions bound to one count as unbound,
  which is what main does today for a removed name.
- **Session start text and subagent preambles** carry the name as text in the transcript. After a rename the next
  session start uses the new name. The subagent preamble also carries the id, so a rename during a session does
  not drop the subagent's learning.

## Migration (once, on the first command after the update)

Under the existing state lock, and safe to run again if it is cut short (each step checks whether it is done):

1. Give every identity folder an `.id`.
2. Move `journal/<name>/` to `journal/<id>/`.
3. Rewrite `identity` from name to id in session records, learned.log rows and undo records; make undo paths
   relative.
4. Delete state.json's `identities` map, then state.json.

Rows naming an identity that has no folder (renamed or removed under main) keep the name; they behave as records of
a removed identity.

## Also in this change: forget

The extractor no longer sees claudentity's own commands: the tool calls that run `claudentity` (forget, undo, rules,
be, …) and their output are dropped from the transcript text it reads. This is a fixed shape, found without reading
meaning. A forget said in plain words ("forget that X") still reaches the extractor; there the extractor prompt's
existing rule (a forgotten line is never written to memory or the journal) does the judging.

## Branch

A new branch from main. From `fix-review-findings` it carries over the fixes that do not concern rename or remove
(test isolation, whole-line forget, unbound undo, forgotten facts leaving the learned lists, vectors outside the
lock, `.seen` at bind, the session record lock, the residue and log-size fixes, the curator's removals and undone
removals in the learned list, and the duplicate after an undo). Then this design, a review, the claudentity e2e, and
a merge to main.

## Tests

- rename then undo, learned, recall and forget all work under the new name
- remove then add of the same name starts empty; putting the removed folder back restores everything
- a rename cut short cannot exist (one move); a folder that cannot be moved leaves everything as it was
- migration from a main-era home, including a cut-short migration run again
- copied folder with a duplicate id is reported
- the extractor input has no claudentity command lines
