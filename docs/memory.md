# claudentity in detail

The [README](../README.md) is the short version. This page is everything claudentity does, its settings and the offline install.

## How it works

Open Claude Code in any folder. There is nothing to run. (`claudentity` below is `sh <plugin folder>/bin/claudentity`, which runs `bin/claudentity.py` with python3 or python; Claude runs it for you, `/claudentity:memory` runs the memory commands and `/claudentity:identity` the identity commands.)

- **A session picks its identity.** At session start the session sees the roster of identities (each name with its soul). It judges from the nature of your request, never from the folder alone, which identity fits, binds itself to it (`claudentity be <identity>`), works with that soul and memory, and tells you in one line which identity it works as. When none fits, it works plainly. Ask it to work as an identity and it binds itself to that one. `claudentity be --none --session <id>` unbinds a session. Binding asks you nothing: claudentity's mod allows `claudentity be` and claudentity's read-only commands (`learned`, `why`, `recall`, `rules` without `add` or `remove`, `learn status`, `identity list`, `wiki read`) without a permission prompt, and only those, with nothing else on the command line.
- **Memory grows by hooks, not by the agent.** The Stop hook (when the transcript has grown by `learn.first_kb` KB for a session's first extraction, then each `learn.every_kb` KB), PreCompact and SessionEnd start an extractor in the background: `claude -p` on `learn.model`, with no tools, reading a condensed transcript. It proposes what the next session of the identity should know: build and test commands, conventions, traps, your corrections, and the steps of a job it will do again. Nothing about a one-off task. It sees the identity's memory and every page of the identity whole (up to 24,000 characters; over that, the 40 page lines that best fit the session), so it can fix a line on a page the session never opened. A session shorter than `learn.min_chars` (an empty or one-line session) asks no model. A curator is the only writer: it refuses duplicates, text over a cap, text that reads like a prompt injection and secret values (tokens, keys, passwords, a password in a URL: a wiki follows the identity into every folder and into exported bundles, so the line must say where the secret lives instead), and it removes an entry the session showed to be wrong (at most 3 per extraction). A hook returns at once and never blocks a turn.
- **Identities are reused.** The first identity is created automatically from the first session that teaches something. After that the curator maps a proposed new identity onto an existing one whose soul is close, and creates one only when none is.
- **What sessions learn elsewhere.** A bound session gets the facts its identity learned in other sessions with your next prompt, for the model only (claudentity's mod adds them; a prompt with nothing new runs no Python).
- **Where to see it.** The line above the prompt (`✦ <identity> · learned N today`, plus what the extractions cost today when that is more than zero; click it to list the last facts, each with a ✕), a row on the status line under your own `statusLine` command (`👤 <identity>  💬 <context used>%  🧠 <rules.md used>%  ✨ <facts learned today>`), and `claudentity learned` (`--identity`, `--session`, `--since`, `--limit`, `--json`). `claudentity identity list` gives each identity's soul, memory size and newest facts.
- **`/claudentity:memory`.** Lists the newest facts and whether learning is on; `/claudentity:memory search <words>`, `rules`, `pin <rule>`, `unpin <rule>`, `forget <text>`, `undo`, `why <text>`, `pause`, `resume`, `exclude [folder]`, `include [folder]` and `status` do what the commands below do.
- **`/claudentity:identity`.** With what an identity is for, in your words: looks for an identity that fits, and asks whether to use it as it is, rename it (and update its soul) or create a new one (`claudentity identity add <name> --about "<soul>"`); then it offers to work as that identity in this session. `/claudentity:identity list`, `rename <old> <new>`, `remove <name>` and `about <name> <soul>` run `claudentity identity list`, `rename`, `remove` and `soul`. An identity is its wiki folder, which holds its id (`.id`, written once); its sessions, learned lines, undo and journal are kept by that id. So a rename only renames the folder, and everything follows: sessions bound to it go on as the new name. A remove moves the folder aside (`<name>.removed-<time>`), never deletes it: a new identity of that name starts empty, and moving the folder back to `<name>` brings the identity back whole, with its learned lines, journal and undo. A folder removed before identity ids gets a new id when moved back, without its old learned lines, journal and undo. A copied identity folder holds the same id: until the copy's `.id` is deleted (it then gets an id of its own), `claudentity identity` stops and names both folders, learning waits in the queue, a session start says so in one line, and everything else leaves both out and goes on with the other identities. A home from before ids moves over on its first command: the folders of the identities `state.json` lists get ids made from their names (so machines sharing the wiki agree), records are rewritten to the ids, and `state.json` becomes `state.json.pre-ids`. Records of a name with no folder (an identity removed or renamed before ids) stay as they are. With no `identities` folder (the wiki is not there) nothing changes, unless no record names an identity `state.json` lists; a step that fails (Windows holds a journal folder open, hooks never wait for it; or a journal is there under both the name and the id) is said, what to do first, and tried again by the next command (by hooks at most once a minute). Undo records that are not JSON are left as they are. Until the move is done claudentity does nothing else: commands refuse with "claudentity is updating its data", hooks add nothing (a session start says so in one line), and queued learning waits.
- **Pause, exclude, cap.** `claudentity learn pause` stops all learning until `claudentity learn resume`. `claudentity learn exclude [<folder>]` (default: the current folder; `--remove` takes it back) means claudentity never reads a session in that folder or below it, say a client's repository. `learn.daily_usd` (default 2.00) stops extraction for the day once that day's extractions cost that much; the line above the prompt says so once. `claudentity learn status` prints all of it and today's cost, and `last_error` when the newest extraction failed (a model claude does not know, a lost login); the line above the prompt of a later session says so once. When claudentity cannot start in a session at all (say `CLAUDENTITY_HOME` is not a usable folder), the session goes on without it and Claude Code shows `claudentity is off in this session: ...` at its start.
- **Undo and forget.** `claudentity undo [--identity <identity>]` puts back what the newest extraction wrote, once (it refuses when the files changed since, and a second `undo` refuses: it never reaches an older learning). `claudentity forget "<text>" [--identity <identity>]` removes the one memory entry or page line holding that text, and every journal line tagged with it (in that identity's journal and in the shared and unbound ones: the extractor ends a journal line with the tags of the facts it rests on, `[f:1a2b3c4d]`, which sessions never see). The fact goes on the identity's forgotten list: the extractor is told never to write it again in any words, and recall leaves out journal lines tagged with it. Journal lines without a tag that search finds for it come back as `candidates` with a ref; `claudentity forget --journal <ref> ...` takes them out (`/claudentity:memory forget` has the session do that). `undo` right after a forget puts the line and the journal lines back and takes the fact off the list. The ✕ next to a fact in the open line does the same as `claudentity forget`, and so does a removal the extractor makes when the user asks it in plain words.
- **Journal and search.** Each extraction also leaves one to three lines of what that part of the session did and left open, in `~/.claudentity/journal/<identity id>/<YYYY-MM>.md` (sessions bound to no identity: `_unbound`). It is not wiki: no session starts with it, and it may hold the task's progress. A month's file goes after `learn.journal_days`; text the curator would refuse (an injection, a secret) is dropped. `claudentity recall <words> [--identity <identity>] [--no-journal] [--limit N] [--json]` searches every identity's memory and page lines, the shared wiki and the journal (BM25, Korean by syllable pairs), best first, read-only; a session is told to use it when its snapshot does not answer, and claudentity's mod lets it run without a prompt.
- **Rules and facts.** An identity's wiki keeps two kinds of line. `rules.md` holds standing rules the user gave ("never push to main"): every session of the identity is shown them whole, so it is capped at 2,200 characters, and when it is full a new rule is kept in `memory.md` and the line above the prompt asks the user to tidy the rules (`claudentity rules [add <text> | remove <piece>] [--identity <identity>]`, `/claudentity:memory rules`, `pin`, `unpin`; `--identity shared` holds rules for every identity). `memory.md` holds the facts claudentity learned and has no cap. A session's snapshot shows the facts learned in its own repository first, then the newest, within 2,200 characters, and says how many more it left out; on the session's first prompt the mod searches the identity's wikis with the prompt and adds the lines that fit and that the snapshot did not show (at most 1,500 characters, once per session). The extractor sees a long `memory.md` in part: the lines the snapshot shows and those that fit the session.
- **Search by time.** `claudentity recall --since 7d` (or `12h`, or a date; `--until` likewise) keeps what was learned or done in that time; with no words it lists the newest. The words are the wiki's own: a session is told to search with the terms the wiki uses (identifiers, commands, English terms when it is written in English), so it translates its question itself.
- **Private text.** Before the learner reads a session, claudentity blanks `<private>...</private>` (an unclosed tag: to the end of the message) and the secret values the curator refuses (tokens, keys, passwords). It also leaves out the tool calls that run claudentity itself (forget, undo, rules, be, ...) and their output, so a fact you had it forget is not read back from that command.
- **Where a fact came from.** Each wiki folder has a `.meta.json` beside its markdown: when each page was last written and whether it is pinned, and for each line the curator wrote, when and from which session, whether you said it or the session saw it, the repo and the files it is about. The markdown stays the source of truth; delete `.meta.json` and only those dates and the provenance go. `claudentity why "<text>" [--identity <identity>] [--json]` prints the record and whether its files still match. At session start a line whose files changed, vanished or lost a symbol since claudentity learned it carries `[verify first: ...]` in the snapshot (page lines in a short `Verify first` block). The check only reads files; lines without a record, and imported ones, are never marked. `claudentity identity export --no-provenance` leaves the records out of a bundle.
- **Another identity, as a subagent.** In a bound session, name another identity in your request and the session runs it as a subagent with the preamble `claudentity be <identity> --subagent` prints (its soul and snapshot). What that subagent learns goes to that identity.
- **Other identities' pages.** A bound session starts with every other identity's soul line and page index. When your request reaches another identity's area, it reads the pages that fit (`claudentity wiki read <page> --wiki <identity>`, read-only) and tells you in one line which identity's page it read.
- **Seed from git.** `claudentity identity import --from-git <repo> [--since "90 days ago"] [--as <name>] [--about "<soul>"] [--dry-run]` reads the repository's commit messages (no diffs, no merges, newest first, 400 at most, default the last 180 days) and keeps the rules, traps and commands they state. A commit message is never the user's word: it makes no `user` fact.
- **AGENTS.md.** `claudentity identity export <identity> --agents-md [-o AGENTS.md]` writes the identity's soul, memory and pages as AGENTS.md-style markdown, for Codex, Cursor and other agents that read it.
- **Share an identity.** `claudentity identity export <identity> [-o FILE]` writes its soul, memory and pages as one JSON bundle. `claudentity identity import <file|-> [--as <name>] [--keep-rules]` makes or extends an identity from a bundle. A bundle may be anyone's, so its rules come in as facts; `--keep-rules` keeps them as rules (your own bundle). `claudentity identity import --from <CLAUDE.md|AGENTS.md|memory folder> [--as <name>] [--about "<soul>"] [--dry-run]` seeds an identity from existing notes: a model keeps the durable facts, and `--dry-run` prints them without writing.
- **The wiki.** `~/.claudentity/wiki` (`wiki_path`). Per identity, in `wiki/identities/<identity>/` (the folder is the identity: its name is the identity's name, and `.id` in it its id; a folder you make there by hand is an identity too): `soul.md` (at most 200 characters), `rules.md` (standing rules, at most 2,200), `memory.md` (short facts, no cap), `pages/<name>.md` (a topic each, at most 6,000, starting with a `when:` line). Shared by all identities, in `wiki/shared/`: `user.md` (your preferences, at most 1,375), and the shared `rules.md` and `memory.md`. One import holds at most 50 pages and 100 entries.
- **Editing a wiki by hand.** The files are plain markdown: edit them in any editor. `claudentity wiki read|write|patch|memory|status|prune|archive|pin ... --wiki <identity|shared>` does the same with the curator's checks (caps, read before write, duplicates, the injection and secret scan, a `log.md` line per change). `claudentity wiki prune --apply` moves the pages nobody wrote for a long time to `.archive/` (pinned pages never); nothing runs it by itself.
- **No permission guards.** claudentity adds none: your own permission mode applies, and claudentity refuses nothing in a session.

## Settings: `~/.claudentity/config.json`

Optional. Only the values you set override the defaults. claudentity keeps its files in `~/.claudentity`; to use another folder, set `CLAUDENTITY_HOME` in the `env` of `~/.claude/settings.json`.

```json
{
  "wiki_path": "~/.claudentity/wiki",
  "statusline": true,
  "icons": "emoji",
  "learn": {"model": "sonnet", "every_kb": 200, "first_kb": 50, "min_chars": 150, "daily_usd": 2.0,
            "enabled": true, "exclude": [], "journal_days": 90}
}
```

- `learn.model`: the model that reads a session and proposes facts (default `sonnet`; `opus`, `sonnet`, `haiku` or a full model id). On the memory bench haiku costs about a sixteenth of sonnet and recalled 9 of 11 facts to sonnet's 10, with the same precision ([bench/memory/RESULTS.md](../bench/memory/RESULTS.md)).
- `learn.every_kb`: the KB a transcript grows by before the Stop hook extracts mid-session (default `200`); `learn.first_kb` the same for a session's first extraction (default `50`, `0`: as `every_kb`). PreCompact and SessionEnd always extract.
- `learn.min_chars`: a condensed session shorter than this asks no model (default `150`).
- `learn.daily_usd`: no extraction once today's extractions cost this much (default `2.0`; `0`: no cap).
- `learn.journal_days`: how long the journal keeps a month's file (default `90`; `0`: no journal).
- `learn.enabled`: `false` pauses learning (`claudentity learn pause`). `learn.exclude`: folders whose sessions claudentity never reads (`claudentity learn exclude`).
- `wiki_path`: where the wikis live.
- `statusline`: `false` leaves claudentity's row off the status line (terminal only). The row sits under your own `statusLine` command's output, or after its last row when the line has no row to spare, and drops its least needed parts first when it is too narrow.
- `icons`: the row's icons: `emoji` (default), `nerd` (a Nerd Font's Font Awesome glyphs) or `plain` (characters any font has).

## Search in your language (optional embeddings)

Without anything more, `claudentity recall` and the first-prompt search match words. `claudentity setup embeddings` adds a small local multilingual model (multilingual-e5-small, about 120 MB) so a question in one language finds a wiki line written in another: a Korean question finds an English line. Search then ranks by both, words and meaning (fused by rank), and a question made only of identifiers (`add_tax`, `SHOP_ENV`) still ranks by words alone. Nothing leaves the machine.

```
claudentity setup embeddings                 # install online: a venv with onnxruntime, tokenizers and numpy, and the model
claudentity setup embeddings --status        # what is installed, and a test encode
claudentity setup embeddings --remove        # delete the venv, the model and the cache
```

The packages go into a venv of their own (`~/.claudentity/venv`, or under `$CLAUDENTITY_EMBED_HOME`), made by the Python that runs claudentity: your system Python is never touched. The vectors are a cache in SQLite (`~/.claudentity/index`, or `$CLAUDENTITY_INDEX_HOME`); the markdown stays the source of truth, and a missing or broken cache only means search by words.

Offline (an air-gapped machine): on a machine with internet, `claudentity setup embeddings --bundle DIR --platform linux --python 3.11` puts the wheels and the model in one folder for that platform and Python version. Carry the folder over (FTP is fine) and run `claudentity setup embeddings --from DIR`.

## Install (offline, e.g. an air-gapped cluster)

On a machine with internet, make one bundle. This folder is the whole install (no packages, no daemon, no database); the optional embeddings bundle separately, above. `core.autocrlf=false` keeps LF line endings even when you build it on Windows.

```
git -c core.autocrlf=false archive --format=tar.gz -o claudentity.tar.gz HEAD .claude-plugin claudentity
```

On the target machine (Linux; tcsh works too):

```
mkdir -p ~/.claude/plugins/marketplaces/claudentity && tar xzf claudentity.tar.gz -C ~/.claude/plugins/marketplaces/claudentity
claude plugin marketplace add ~/.claude/plugins/marketplaces/claudentity
claude plugin install claudentity@claudentity
```

This is the same place a marketplace from GitHub lives. The plugin is read from this folder, so do not delete it (`claude plugin marketplace remove claudentity` removes it with the marketplace). For a new version, unpack it into the same folder again and run `claude plugin marketplace update claudentity`.

## Update

`claude plugin marketplace update claudentity`, then `claude plugin update claudentity@claudentity`.

## Development

```
cd claudentity/bin && python -m unittest discover -p "test_*.py"   # the command line's tests
claude plugin test claudentity                                     # the mod's tests (the learned line, the status line row)
python bench/memory/eval.py outcome --dry-run                      # the memory benches (paid without --dry-run)
```

`claudentity/bin/claudentity.py` is the command line: `core.py` (paths, state, the parser), `basic.py` (binding and the hooks), `identity.py` (identities and the wiki commands), `learn.py` (extraction, the curator, recall), `wiki.py`, `prov.py`, `recall.py`, and the optional `embed.py` and `setup_embed.py`. Python 3.8 or later, standard library only.
