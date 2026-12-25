# claudentity reference

<b>English</b> | <a href="reference.ko.md">한국어</a>

Every command, the benchmarks, and how claudentity compares with claude-mem. For the short version, see the [README](../README.md); for how it works and every setting, [memory.md](memory.md).

## Memory that works by itself

There is nothing to run. Work as you always do.

- **It learns by itself.** After a session, one short model call keeps what the next session should know: commands, conventions, traps, your corrections. Most sessions teach nothing, and then nothing is written.
- **Each session picks its identity** from what you ask, and tells you which in one line.
- **Your habits come along.** What you corrected for all your work reaches every session, one without an identity too.
- **Your rules always hold.** Say "never push to main" and it becomes a rule every session of that identity is shown, apart from the facts it learned. Only your own words become rules: a rule the model guessed, or one from someone else's bundle, is kept as a plain fact.
- **Memory without a cap, a start within a budget.** An identity keeps every fact it learns. A session starts with its rules and the facts learned in this repository first, then the newest, and finds the rest by search: its first prompt brings in the lines that fit it, and `/claudentity:memory search` finds the rest, past sessions' journal included.
- **Newer wins, stale is flagged.** Each line records when it was said and which files it is about. A fact said earlier never overwrites one said later, and a line whose file changed since shows `[verify first]` until the session checks it.
- **Search in your language (optional).** A local multilingual embedding model finds an English wiki line from a Korean question; without it, search works by words. One command installs it, offline too.
- **You see what it learned** in the line above the prompt: `✦ backend · learned 3 today`, and in a row on the status line.

## Control it

| You want to | Do this |
|---|---|
| See what claudentity knows | `/claudentity:memory`, or click the line above the prompt |
| Search what it knows, and what past sessions did | `/claudentity:memory search <words>` |
| Give an identity a rule every session follows | `/claudentity:memory pin <rule>` (see them: `/claudentity:memory rules`) |
| Remove a wrong fact | `/claudentity:memory forget <text>`, or the ✕ beside it (for a team fact, it asks first) |
| See where a fact came from | `/claudentity:memory why <text>` |
| Undo the newest learning (once) | `/claudentity:memory undo` |
| Keep a folder private | `/claudentity:memory exclude` |
| Stop learning for a while | `/claudentity:memory pause`, then `resume` |
| Make, list, rename or remove an identity | `/claudentity:identity <what it is for>`, `list`, `rename <old> <new>`, `remove <name>` |
| Search across languages (optional) | `claudentity setup embeddings` ([offline too](memory.md#search-in-your-language-optional-embeddings)) |
| Start an identity from a repository's commit messages | `claudentity identity import --from-git <repo>` |
| Give the identity to Codex, Cursor and other agents | `claudentity identity export <identity> --agents-md -o AGENTS.md` |

## Team identities

An identity linked to a team shares its facts through the project's git repository. How it works, what goes and what stays: [memory.md](memory.md#team-identities). `/claudentity:team` and `/claudentity:memory` run these commands for you and ask before each step that sends, links or leaves.

| You want to | Do this |
|---|---|
| Make a team of an identity | `/claudentity:team create <identity>`: `claudentity team create <identity> --plan` lists what could go and what stays, then `team create <identity> --private` (or `--public`) `--tags <tags> --rules <tags>` shares the chosen lines and proposes the chosen rules, the soul and `.claudentity/team.json` by pull request. `--repo <git URL>` keeps the team in another repository |
| Join the team a project names | `/claudentity:team join`, or "Join" when a session asks: `claudentity team join` (`--as <name>`: another name here; `--into <name>`: an identity you have becomes your own notes of the team, and the team's soul takes the place of its own until you leave) |
| Not be asked again in a project | `claudentity team decline` |
| Leave a team | `claudentity team leave <identity>`; `--keep` first copies the team's facts and rules into your own notes. An identity joined with `--into` gets its own soul back |
| Sync now | `claudentity team sync [<identity>]` (it also runs by itself) |
| See the linked identities, the last sync and the proposals (`team create`'s pull request too) | `claudentity team status` |
| See what stays on this machine, and why | `claudentity team held [<identity>]`, or `/claudentity:memory held`. What `team create` left back is listed by `team create <identity> --plan`, not here: create writes no `held.json` |
| Send a line of your own notes to the team | `/claudentity:memory share <text>`: `claudentity share "<text>"`, or `--tags <tag> ...` |
| Bring back a forgotten fact, the team's or your own | `/claudentity:memory restore <text>`: `claudentity restore "<text or tag>"` |
| Propose a rule to the team, or its removal | `claudentity rules add "<rule>" --team`, `rules remove "<piece>" --team`; `--again` proposes it once more after its pull request was closed |
| Propose a new soul for a team identity | `claudentity identity soul <identity> --about "<soul>"` |
| See proposals that wait for you | `/claudentity:memory review` |

Each team command prints one JSON line; with `"error"` it did not do what was asked.

**Files.** In the identity's folder, `.team` names the team (without it nothing of the identity is shared). In `~/.claudentity/team/`:

- `<identity id>/repo/`: claudentity's own bare git copy of the repository (the branch `claudentity` and the default branch's `.claudentity/`). It is the only place claudentity runs git for a team; your checkout is left alone.
- `<identity id>/wiki/`: the team's facts as of the last sync: `memory.md`, `pages/`, `.meta.json` (records), `forgotten.json`.
- `<identity id>/status.json` (the last sync and its error), `held.json` (lines kept on this machine and why), `approved.json` (the tags of the lines you chose to share: the check lets them pass), `proposals.json` (rule and soul proposals), `creating.json` (a `team create` that did not end), and `base.json`, `level.json`, `default.json`, `both.json` (what the next sync starts from).
- `declined.json`: the teams you declined or left, which are not offered again.

`~/.claudentity/offered.json` lists the teams already offered on this machine.

## Does it help?

**Traps.** Five projects each hide a trap, such as a test that needs an environment variable. We ran 15 sessions with memory and 15 without:

| | Without memory | With memory |
|---|---|---|
| Tasks passed | 11 / 15 | 15 / 15 |
| Fell into the trap | 7 | 0 |
| Average turns | 8.2 | 6.9 |

**Public benchmarks**, run through the memory as it shipped (sonnet):

| Benchmark | What it asks | Result |
|---|---|---|
| [MemoryCode](https://arxiv.org/abs/2502.13791) (ACL 2025), 14 dialogues | Follow a mentor's coding rules, given and updated across sessions | **0.99** of the latest rules kept (no memory: 0.00; the whole history pasted in: 0.99) |
| [Hindsight](https://github.com/vectorize-io/hindsight)'s memory evals | Keep the right facts; a later statement replaces an earlier one | 19 / 22 retained, 5 / 5 updates, 8 / 8 coding sessions |
| LOCOMO, claude-mem's search eval | Find the dialogue turns that answer each of 1,535 questions | recall@10 **0.65** (claude-mem's published 0.56) |

Details: [bench/memory/RESULTS.md](../bench/memory/RESULTS.md).

## claudentity and claude-mem

Both remember across Claude Code sessions. They make different trades:

| | claudentity | [claude-mem](https://github.com/thedotmack/claude-mem) |
|---|---|---|
| What it keeps | Short facts, your rules and step-by-step pages, by identity | An observation of the session's tool activity, and a summary per session, by project |
| How it learns | One model call per session part, after it; most write nothing | An observer agent turns tool activity into observations as you work |
| Where it lives | Plain markdown in `~/.claudentity`: read it, edit it, keep it in git | SQLite and a Chroma vector store in `~/.claude-mem` |
| What runs | Nothing in the background: Claude Code's hooks only | A local worker service (Bun) with a web viewer |
| Needs | Python 3.8+, git | Node.js 20.19+ or 22.12+, Bun, uv |
| A session starts with | The identity's rules, then its facts for this repository and the newest, within a budget | A compact index of past observations; details fetched on demand |
| Rules you set | `rules.md`: shown to every session of the identity | My Rules: it suggests rules from how you work; the ones you approve go to Claude Code |
| Search | `claudentity recall`: words, plus optional local multilingual embeddings | MCP search tools: SQLite FTS5 plus Chroma |
| Other agents | Export an identity as `AGENTS.md` for Codex, Cursor and others | Installs into Codex and many other agents |
| Search benchmark (LOCOMO, claude-mem's eval) | recall@10 0.65 | recall@10 0.56 (published) |

## Privacy and cost

- Everything claudentity keeps is plain markdown in `~/.claudentity`, on your machine. The exception is an identity you linked to a team: what it learns in the team's project goes to the team's repository, with your git name ([what goes, what stays](memory.md#team-identities)).
- Learning uses your own Claude account. It costs about one to seven cents each time it reads a part of a session. Six long working sessions cost $0.20 to $0.90 each, before that became some 40% cheaper ([bench/memory/RESULTS.md](../bench/memory/RESULTS.md)). There is no daily limit unless you set `learn.daily_usd`.
- Passwords, tokens and keys in the forms claudentity knows are not stored, and are blanked before a session reaches the learner. A secret in no known form is not seen. Wrap anything else in `<private>...</private>` and claudentity never reads it, even where the assistant repeats it.

