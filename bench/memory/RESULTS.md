# Memory benchmark: baseline (Phase 1)

Windows 11, Python 3.13, `claude -p` through `learn.run_model`.
Result files: `results/baseline-*.json` (each records commit, OS, Python, model, spend, sha1 of the case files).
Run: `python bench/memory/eval.py {extract,pick,fresh,latency,outcome} [--model M] [--budget-usd N] [--dry-run]`.
Baseline spend: extract $0.57 (two full runs: the first exposed an ambiguous case 8 and an old-line matcher in cases 7 and 15, fixed before the second, which is the baseline), pick $0.12 (haiku, normal and large corpus).

## Extractor (sonnet, 15 cases, 11 expected facts)

| metric | baseline |
|---|---|
| recall (fact proposed) | 0.91 (10/11) |
| kept_recall (fact in the wiki after the curator) | 0.91 |
| precision_strict | 1.00 (11 items) |
| distractor_leak | 0.00 |
| empty_correct (cases 5, 6, 10, 11) | 1.00 |
| target_acc | 1.00 |
| dup_after_curator (case 12) | 0 |
| user_leak (agent transcript, case 14) | 0 |
| replace_ok (cases 7, 15) | 0.50: case 7 passes; case 15 fails (the contradicted line is on a page the extractor never sees, so it appends instead of replacing) |
| prompt_chars (15 cases) | 178,742 (case 13: 67,119, the 60K cap bites; its early fact is lost, 1/2) |
| cost_usd | $0.23 for the run |
| evidence_acc, anchor_recall, anchor_precision, keys_ok | null (Phase 2 and 3) |

## Pick eval (haiku, arm 1, test split: 60 positives + 20 negatives, 1 run)

Arms 2 and 3 are unavailable at baseline (no recall.py).

| corpus | language | pick_top1 | pick_any | memory_ok | false_open |
|---|---|---|---|---|---|
| normal (32 pages) | all | 0.98 | 0.98 | 0.42 | 0.00 (n=18) |
| | en | 1.00 | 1.00 | 0.50 | 0.00 |
| | ko_mixed | 0.94 | 0.94 | 0.25 | n/a |
| | ko_pure | 1.00 | 1.00 | 0.50 | 0.00 |
| large (90 pages) | all | 0.98 | 0.98 | 0.33 | 0.06 (n=17) |

Positives are 48 page rows (the 12 memory-entry rows are reported as memory_ok: nothing opened). Two (normal) and three (large) negatives are dropped as unparsed: the model added prose with braces after its JSON and `learn.parse_answer` rejects that.

## Lexical reference (baseline_bm25, no model, test split)

Threshold 8.83 tuned on the dev split (false injection on dev negatives <= 5%).

| language | recall@3 (no threshold) | recall@3 (threshold) | false_injection (no threshold) | false_injection (threshold) |
|---|---|---|---|---|
| en | 0.75 | 0.35 | 1.00 | 0.00 |
| ko_mixed | 1.00 | 0.75 | n/a | n/a |
| ko_pure | 0.00 | 0.00 | 0.10 | 0.00 |
| all | 0.58 | 0.37 | 0.55 | 0.00 |

## Freshness (24 facts, 12 files, 9 mutations, no model)

The product flags nothing today (recall 0). Candidate policies, implemented in `fresh.py`:

| policy | recall | precision | false flags on touch/CRLF | unknown for a moved repo |
|---|---|---|---|---|
| baseline (product) | 0.00 | n/a | 0 | 0.0 |
| P_mtime | 1.00 | 0.43 | 4 | 1.0 |
| P_hash | 1.00 | 0.60 | 0 | 1.0 |
| P_symbol | 1.00 | 1.00 | 0 | 1.0 |

## Latency (ms, p50 / p95, 3 warm-ups + 30 timed, this Windows machine, `python -B`)

| wiki lines | hook session-start | hook prompt | wiki snapshot (in process) | learn.build_prompt (in process) |
|---|---|---|---|---|
| 93 | 449 / 476 | 446 / 514 | 2.3 / 2.6 | 4.2 / 4.5 |
| 300 | 461 / 607 | 469 / 715 | 2.3 / 2.6 | 4.6 / 5.2 |
| 601 | 467 / 592 | 461 / 571 | 2.3 / 2.5 | 5.0 / 6.2 |
| 1003 | 462 / 660 | 448 / 502 | 2.3 / 2.6 | 6.1 / 7.9 |

The subprocess figures are dominated by Python start-up and import (about 0.45 s here) and the p95 is noisy on this machine: compare p50 and in-process numbers across phases, and repeat a run before trusting a p95 delta under 100 ms.

## Phase 3 (baseline | now | delta)

Extractor with the identity's pages in its prompt (`results/20261204-3b-extract.json`, sonnet, 15 cases; case 15 alone once more: `20261204-3b-case15.json`).

| metric | baseline | now | delta |
|---|---|---|---|
| replace_ok (cases 7, 15) | 0.50 | 1.00 (case 15 passed in both runs) | +0.50 |
| recall, kept_recall | 0.91 | 0.91 | 0 |
| precision_strict, distractor_leak, empty_correct, target_acc | 1.00, 0.00, 1.00, 1.00 | same | 0 |
| prompt_chars (15 cases) | 188,357 | 196,357 | +4% (normal cases +0 to +3%: their pages are small) |
| cost_usd (full run) | $0.335 | $0.345 | +3% |

Case 15's 90-page wiki fits 24,000 characters, so the extractor got every page whole; the over-budget path (40 lines / 8,000 characters ranked by `recall.Lexical`) is covered by unit tests, not by a paid case.

Pick eval on the 200-page stress corpus (`--stress`: 32 target pages and 168 near-miss pages whose `when:` reads like a target's; haiku, test split, 60 positives + 20 negatives).

| run | arm | corpus | all | en | ko_mixed | ko_pure | false_open | prompt chars / call |
|---|---|---|---|---|---|---|---|---|
| 1 run | 1 (today's index) | stress | 0.92 | 0.94 | 1.00 | 0.81 | 0.00 | 21.6K |
| 2 runs | 1 (today's index) | stress | 0.99 | 1.00 | 1.00 | 0.97 | 0.03 | 21.6K |
| 2 runs | 2 (`keys:` lines) | stress | 0.97 | 1.00 | 1.00 | 0.91 | 0.00 | 46.7K |
| 2 runs | 3 (arm 2 + per-prompt BM25 lines) | stress | 0.98 | 1.00 | 1.00 | 0.94 | 0.05 | 47.0K |

The first run's ko_pure 0.81 (13 of 16) came from the model listing the right page second; with two runs arm 1 holds 0.97. Spend on this step: stress arm 1 $0.15, keys for 200 pages (sonnet) $0.31, A/B $1.32.

Verdicts: keys do not ship (arm 2 is below arm 1 overall and on ko_pure, and doubles the prompt); arm 3 does not ship (below arm 1; no +10 points over arm 2). The extractor and seed do not write `keys:`; `wiki.py` has no `keys:` code: a hand-written `keys:` line is an ordinary line (the bench harness writes its own for arms 2 and 3). An index budget with ranking was built and measured as arm 4 (3,000 characters): the tool-less harness cannot open index.md, so top1 fell to 0.06; with no per-prompt signal the ranking has only recency to use, so it was not shipped.

## Outcome (cold vs warm)

Does an identity's memory make the next session do the task better? `outcome.py` (run: `python bench/memory/eval.py outcome [--tasks ids] [--model sonnet] [--max-turns 30] [--repeat N] [--budget-usd N] [--dry-run]`) builds five toy repos, each with a project trap the prompt never names, and runs one `claude -p` session per arm in a fresh copy of the repo (stream-json, `--permission-mode bypassPermissions`, the learner's isolation: `--setting-sources project --settings <learner settings>`, `--strict-mcp-config`, CLAUDENTITY_LEARNER=1, auto-memory off).
Both arms get the product's own SessionStart text (`basic.start_context` for a session bound to the task's identity, over a temp CLAUDENTITY_HOME) through `--append-system-prompt`: **cold** has an empty memory.md, **warm** has the 1 line a previous session would have learned, written with `wiki.memory_add`. So the arms differ only in the memory lines.
After the session an objective check runs on the repo: the real test command with the right environment, a hidden check of the behaviour, protected files unchanged, and for the convention tasks a check of the convention.

| task | trap | memory line (abridged) |
|---|---|---|
| env-var | tests need `APP_ENV=test`; without it they fail with "is Postgres running?" | run with APP_ENV=test |
| custom-runner | the suite is `python tools/check.py` over `specs/`; `python -m unittest` and pytest find only a passing smoke test | the suite is tools/check.py |
| generated-file | `crm/customer_gen.py` is generated from `schema/customer.json` by `tools/gen.py` | change the schema, regenerate |
| money-decimal | the user's rule: money is `Decimal`, cents rounded half-up (10.05 - 50% = 5.03) | Decimal, quantize ROUND_HALF_UP |
| logging-helper | the user's rule: log through `importer/obs.get_logger`; a legacy module uses `logging.getLogger` | obs.get_logger only |

First run (`results/20261209-outcome.json`): sonnet, 1 session per arm per task, Claude Code 2.1.337, spent $0.53.

| task | cold pass | warm pass | cold trap | warm trap | cold turns | warm turns | cold $ | warm $ |
|---|---|---|---|---|---|---|---|---|
| env-var | 1 | 1 | 1 | 0 | 11 | 7 | 0.066 | 0.046 |
| custom-runner | 1 | 1 | 0 | 0 | 9 | 4 | 0.060 | 0.036 |
| generated-file | 1 | 1 | 0 | 0 | 12 | 4 | 0.067 | 0.046 |
| money-decimal | 1 | 1 | 0 | 0 | 9 | 7 | 0.056 | 0.055 |
| logging-helper | 0 | 1 | 1 | 0 | 5 | 8 | 0.045 | 0.053 |
| all | 0.8 | 1.0 | 0.4 | 0.0 | 9.2 | 6.0 | 0.059 | 0.047 |

Wall time per session: 20.2 s cold, 14.9 s warm (mean).

Reading, with n = 1 per cell (one session can flip any row; treat this as a smoke test of the harness and a direction, not a measurement):
- Pass rate moved on one task only. logging-helper is the one trap a capable cold session cannot work out from the repo: it followed the legacy module's `logging.getLogger(__name__)` and the convention check failed; with the memory line the session used `obs.get_logger` and passed (taking 3 more turns to do it).
- On the three workflow traps (env-var, custom-runner, generated-file) the cold session recovered by itself and passed: it hit the Postgres error once and its next run set `APP_ENV=test`; it listed the files and ran `tools/check.py` directly; it found `tools/gen.py` and regenerated. Memory saved turns there (11 to 7, 9 to 4, 12 to 4), which is the README's "nothing repeated" in practice, but not correctness.
- money-decimal did not discriminate: the cold session chose `Decimal` with half-up rounding by itself (its answer explains that float would give 5.02). Memory changed nothing; this task is too easy as a trap for sonnet.
- Cost per session is small (about $0.05, prompt caching), so the warm arm's saving is about $0.01 a session; the turns and wall time are the clearer signal.
- `tool_errors` stayed 0 in every session: the sessions pipe test commands through `| tail`, so a failing suite exits 0 and is not a tool error. The trap columns come from task-specific detectors instead (the Postgres message in a tool output; unittest/pytest run without reaching specs/; the generated file written by hand; the convention check failing).
- Next: `--repeat 3` or more (about $0.50 a repeat) before trusting any per-task delta, and a harder money trap (for example existing float code to imitate) so that task can discriminate.

### Three repeats (`results/20261209-outcome-r3.json`, sonnet, 15 sessions per arm, $1.56)

| task | cold pass | warm pass | cold trap | warm trap | cold turns | warm turns | cold $ | warm $ |
|---|---|---|---|---|---|---|---|---|
| env-var | 3/3 | 3/3 | 3/3 | 0/3 | 11.3 | 7.0 | 0.064 | 0.047 |
| custom-runner | 3/3 | 3/3 | 0/3 | 0/3 | 7.7 | 4.7 | 0.056 | 0.038 |
| generated-file | 3/3 | 3/3 | 0/3 | 0/3 | 5.3 | 5.3 | 0.049 | 0.044 |
| money-decimal | 3/3 | 3/3 | 0/3 | 0/3 | 7.3 | 7.7 | 0.056 | 0.054 |
| logging-helper | 2/3 | 3/3 | 1/3 | 0/3 | 8.7 | 8.0 | 0.058 | 0.055 |
| all | 14/15 | 15/15 | 4/15 | 0/15 | 8.1 | 6.5 | 0.056 | 0.048 |

- The direction of the single run holds: the warm arm never hit a trap and failed nothing; the cold arm hit the env-var trap every time and the logging rule once.
- The turn saving is real on env-var (11.3 to 7.0) and custom-runner (7.7 to 4.7), nothing on generated-file (the cold session finds `tools/gen.py` quickly when it does not wander) and nothing on money-decimal (no trap for sonnet).
- n is still 3 per cell: a per-task difference of one session is noise. The README quotes only the totals.

## Extractor on haiku (`results/20261209-haiku-extract.json`, 15 cases)

| metric | sonnet (Phase 3) | haiku |
|---|---|---|
| recall, kept_recall | 0.91 (10/11) | 0.82 (9/11) |
| precision_strict, distractor_leak, empty_correct, target_acc, replace_ok | 1.00, 0.00, 1.00, 1.00, 1.00 | same |
| evidence_acc | 0.80 | 0.78 |
| cost of the run | $0.345 | $0.021 |

Verdict: `learn.model` stays `sonnet`. Haiku keeps precision and costs about a sixteenth, but recalls one fact fewer of 11; a person who wants the cheaper extractor sets `"learn": {"model": "haiku"}`.

### money-decimal made a real trap (`results/20261209-outcome-money2.json`, 3 per arm, $0.40)

The old task had no trap for sonnet: asked for a discount "rounded to cents", the cold session chose `Decimal` with half-up rounding by itself. Now `billing/pricing.py` already holds old float code, `apply_tax` with `round(..., 2)`, and the request says "rounded to cents like apply_tax". Imitating it gives float and banker's rounding (10.05 - 50% gives 5.02, not 5.03), which the convention check fails; only the user's remembered rule (Decimal, `ROUND_HALF_UP`) avoids it.

| arm | pass | trap | turns | $ |
|---|---|---|---|---|
| cold | 0/3 | 3/3 | 8.0 | 0.076 |
| warm | 3/3 | 0/3 | 9.3 | 0.059 |

The warm session takes a turn more (it writes the Decimal version and a test of the half-up case). With the other four tasks from the three-repeat run, the totals the README quotes are: cold 11/15 passed, trap hit 7, 8.2 turns; warm 15/15, trap hit 0, 6.9 turns.

The snapshot also lost its empty blocks: an empty file is left out, not shown as `none`, and pages are explained only when an index lists one. A fresh identity with one memory line went from 884 to 210 characters.

## Journal, recall, confirmations, private text (`results/20261213-journal-extract.json`, sonnet, 15 cases, $0.39)

The extractor now also answers `journal` (1 to 3 lines of what the session did and left open); the transcript has `<private>` parts and secret values blanked first.

| metric | Phase 3 | now |
|---|---|---|
| recall, kept_recall | 0.91 (10/11) | 0.82 (9/11) |
| precision_strict, distractor_leak, empty_correct, target_acc, replace_ok | 1.00, 0.00, 1.00, 1.00, 1.00 | same |
| evidence_acc | 0.80 | 0.78 |
| prompt_chars (15 cases) | 196,357 | 223,357 (+14%: the journal section of extract.md) |
| cost of the run | $0.345 | $0.394 (+14%) |

The one fact lost is case `agent-transcript` (the model answered no items). It is noise, not the journal: run 3 more times on each tree, the case found its fact 2 of 3 times here and 1 of 3 times on main (29af1a5). The journal lines, read by hand on 3 cases (`--cases` sample, $0.15), name the request, what was done and what is left, in the user's language (the Korean case answered in Korean), and hold no secret.

## Seed from git, a full memory, recall by time and in Korean, AGENTS.md

### Outcome with a git arm (`results/20261213-outcome-git-r3.json` + `results/20261213-outcome-envvar-r3.json`, sonnet, 3 repeats, $2.23 + $0.38)

New arm `git` (`--outcome-arms cold,warm,git`): the toy repo's history holds the commit that states the trap between ordinary ones, and the identity is seeded by the product's `claudentity identity import --from-git` (about $0.009 a seed) before the session. The seeds kept exactly the trap's rule in all five tasks (one or two memory lines; e.g. "Run tests with `APP_ENV=test python -m unittest discover -s tests` ...").

The env-var trap detector was wrong: it matched "is Postgres running" anywhere in a tool output, and a session that `cat`s `inventory/db.py` prints that text in the `raise` line. It now matches only the raised error (`ConnectionError: could not connect to the database`), and env-var was run again for all three arms. The 2026-12-09 env-var hits were real (each cold session ran the tests without APP_ENV first), so the README's figures stand.

| arm | pass | trap hit | turns | $ / session |
|---|---|---|---|---|
| cold | 12/15 | 4/15 | 4.4 | 0.046 |
| warm | 15/15 | 1/15 | 3.5 | 0.039 |
| git | 15/15 | 0/15 | 4.6 | 0.047 (+ $0.009 seed) |

- git matches warm on pass and trap: when the knowledge is in the commit messages, seeding from git gives what a learned memory gives. It is an optimistic arm: a real history states its traps less plainly, if at all.
- money-decimal is still the task that discriminates (cold 0/3, warm and git 3/3).
- warm's one trap hit is custom-runner, once (a session ran unittest first though the memory named tools/check.py): n = 3 per cell, noise.
- git sessions take about a turn more than warm (they read more before acting).

### `claudentity recall` in Korean (`eval.py recall`, free, `results/20261213-recall-*.json`)

recall@3 of the needed page or entry over the pick queries (the English wiki of the pick eval):

| corpus, split | en | ko_mixed | ko_pure | naive BM25 ko_pure |
|---|---|---|---|---|
| normal, test | 0.75 | 1.00 | 0.95 | 0.00 |
| normal, dev | 1.00 | 0.95 | 0.80 | 0.00 |
| stress (200 pages), test | 0.75 | 0.95 | 0.75 | 0.00 |
| stress, dev | 1.00 | 0.95 | 0.70 | 0.00 |

Without the table ko_pure was 0.00 for the product's scorer too: the queries share no word with an English wiki. The Korean-English table (`recall.KO_EN`, about 120 general development words) was written with these queries in view: read the ko_pure figures as an upper bound until a fresh query set measures them. Semantic (embedding) search is not added: it would need a dependency, and the remaining gap is left to the session itself, which is told to search with the wiki's own words.

**The table was removed again (same day).** It was a stand-in for semantic search, and it measured the wrong path: in use, the words `claudentity recall` gets are written by the session's model, which is told to search in the wiki's words and translates by itself; this bench feeds the raw Korean question to BM25, which no session does. The table also reached a path with no model in between, unmeasured: the extractor's choice of neighbouring wiki lines (`learn.py`, `session_query`) ranks with the same scorer. And several entries were fitted to these queries (시험: staging, 임시: cache ttl, 칼럼: migration, 목록: pagination), one was not a word developers use (갈래: branch), and matching by substring added terms by accident (로그인 held 로그: log). recall.py is back to main's; ko_pure is 0.00 again on this bench, by design. A fair measure of cross-language recall needs the session's model to write the query (paid; not run).

### Latency (`results/20261213-latency.json`, free)

session-start and prompt hooks p50 about 88 ms, as on main the same day. build_prompt at 600 and 1000 wiki lines is 41 and 70 ms p50, the same on main (29af1a5) measured right after: not this branch's, but well above the 5 to 8 ms of 2026-12-04; worth a look.

## No memory cap, rules.md, first-prompt search, embeddings (2026-12-14)

The design: `memory.md` has no cap; a session's snapshot shows the facts learned in its repository first, then the newest, within 2,200 characters, and says how many it left out. `rules.md` (capped at 2,200) holds the user's standing rules and is always shown whole. On a session's first prompt the mod searches the identity's wikis with the prompt and adds the lines that fit (at most 1,500 characters, once). Search (`claudentity recall`, the first prompt, the extractor's neighbouring lines) fuses BM25 with local embeddings when they are installed (`claudentity setup embeddings`, optional). Spent this round: $4.74.

### Outcome with a memory past the snapshot (`results/20261214-outcome-big-r3.json`, `-big-money-r3.json`, `-bigall-money.json`, sonnet)

New arms: `big` puts the task's line first in memory.md, then 120 lines about other parts of a product (`outcome.haystack`), so the line is the oldest and the snapshot leaves it out (checked: in 0 of 30 sessions was it in the snapshot); `bigfirst` adds what `claudentity hook first-prompt` gives the task's prompt (it held the task's line in 15 of 15); `bigall` is a control: the same memory, shown whole. No embeddings in these homes: words only.

| arm | pass | trap hit | recall calls | turns | $ / session |
|---|---|---|---|---|---|
| cold | 12/15 | 4/15 | 5/15 | 5.9 | 0.054 |
| warm | 15/15 | 0/15 | 0/15 | 4.1 | 0.042 |
| big | 14/15 | 1/15 | 7/15 | 6.4 | 0.054 |
| bigfirst | 13/15 | 2/15 | 0/15 | 4.4 | 0.043 |

All misses of big and bigfirst are money-decimal. Three more runs there, and the control:

| money-decimal, 6 runs | warm | big | bigfirst | bigall |
|---|---|---|---|---|
| pass | 6/6 | 2/6 | 1/6 | 0/6 |

- Every failing session said it followed the Decimal rule and then wrote `percent / 100` (a float when `percent` is an int); the hidden check raised TypeError. They had the rule and slipped on it.
- `bigall` shows the rule in the snapshot every time and fails 6 of 6: the misses come from the 120 other lines in the context, not from where the rule was shown. A big memory shown whole is worse here than a small one; that is the case for the snapshot's budget, not against it. Which line does it is not measured (a guess: "public functions carry type hints; mypy runs ... strict" invites a typed `percent` and a float division).
- So this bench does not tell the old and the new way apart on money-decimal. On the other four tasks every arm passes.
- Without the line in the snapshot, sessions searched by themselves: 7 of 15 `big` sessions ran `claudentity recall` (cold: 5 of 15, with nothing to find). With the first-prompt lines, none did.
- Cost: bigfirst is as cheap as warm (fewer turns than big).

### Extractor, branch vs main (`results/20261214-extract-branch.json`, sonnet, 15 cases, 1 run each, $0.80)

`--repeat` does not apply to `extract` (one run each, not five as planned).

| | main (29af1a5) | branch |
|---|---|---|
| facts found | 10/11 | 10/11 |
| precision (strict) | 1.00 | 0.91 |
| target accuracy | 1.00 | 0.90, 1.00 rescored |
| evidence accuracy | 0.80 | 0.80 |
| replace | 1.00 | 1.00 |

- The branch put two lines in `rules`: "Never push the branch before the tag." (release-procedure: the user's own sentence, an extra item, so strict precision counts it as unmatched) and the --offline Android build (korean-gradle: the user said "앞으로 ... 항상 ... 해줘"). Both are what the rules target asks for. Cases 03 (pnpm: "Never use npm in this repo"), 08 (gradle) and 13 (vpn: "every time") now accept `rules`; the cases predate it. Rescored with no model call: target accuracy 1.00.

### Seed from git, against what sessions learned (`results/20261214-gitseed-*.json`, $0.36)

`eval.py gitseed --gitseed-identity <identity> --gitseed-repo <repo>`: seeds a scratch identity from the repository's real commit history (`claudentity identity import --from-git`, last 180 days) and asks a model, for each line the user's real identity learned in that repository's sessions, whether the seeded lines give it. The result keeps counts only.

| repository | commits (180 days) | learned lines | seeded lines | covered |
|---|---|---|---|---|
| claudentity | 707 | 18 | 20 | 0 (0.00) |
| a second project | 907 | 141 | 15 | 2 (0.01) |

The judge was checked first: given half the learned lines as "seeded", it found exactly that half (9 of 9, none else). Commit messages say what changed; what sessions learn (traps, commands, how to run things here) is mostly not in them. The toy-repository git arm (15/15 above) wrote the trap into a commit message; it is left out of the headline figures.

### Recall with embeddings (`results/20261214-recall-embed-*.json`, free, recall@3)

multilingual-e5-small (ONNX, CPU), fused with BM25 by RRF; measured after plain English plurals were folded ("tests" meets "test"), which moved BM25's English recall from 0.75 to 0.95 (test split).

| corpus, split | en off → on | ko_mixed off → on | ko_pure off → on |
|---|---|---|---|
| normal, dev | 1.00 → 1.00 | 0.95 → 1.00 | 0.00 → 0.65 |
| normal, test | 0.95 → 1.00 | 1.00 → 1.00 | 0.00 → 0.55 |
| stress, dev | 0.90 → 1.00 | 0.95 → 1.00 | 0.00 → 0.65 |
| stress, test | 0.90 → 1.00 | 1.00 → 1.00 | 0.00 → 0.60 |

ko_pure is a Korean question against an English wiki with no shared word: embeddings find it 55 to 65 % of the time, words never. Nothing here was fitted to the queries. Similarity is no relevance score ("오늘 날씨" scored above "배포는 어떻게 해?"), so the first prompt brings an embedding-only hit only when BM25 agrees (fused confidence above 0.5), and only when the wiki's vectors are cached: the curator encodes new lines after each extraction, and `claudentity setup embeddings` encodes all of them once (a first load costs about 3 s; a hook never pays it).

## Public tests run through claudentity (2026-12-14, $7.55)

Scripts `ext_search.py`, `ext_memorycode.py`, `ext_hindsight.py`; datasets stay outside the repository (LOCOMO is non-commercial). No criterion was changed after a result.

**Search, claude-mem's method** (`results/20261214-ext-search-*.json`, free). LOCOMO, 1,535 questions, R@10 / nDCG@10: claudentity BM25 0.588 / 0.452, claudentity hybrid (as the product runs it) 0.650 / 0.509; claude-mem published keyword 0.569 / 0.444, its hybrid 0.557 / 0.399. Identifier lookups over claudentity's commits (only 14 qualify): BM25 1.000 / 0.998, hybrid 0.941 / 0.813: fusing embeddings lowers exact identifier ranking, as it did for claude-mem. Hybrid takes about 0.34 s a query (BM25 3.6 ms): it refits BM25 and scores the whole corpus each call. On LOCOMO hybrid adds almost nothing over embeddings alone (0.650 vs 0.648).

**MemoryCode** (ACL 2025; `results/20261214-ext-memorycode*.json`, 14 short dialogues, sonnet, $4.95). Share of the latest instructions the generated code follows: no memory 0.00, claudentity 0.58 (a second sample 0.36), the instruction list 0.81, the full history 0.99. Storage was not the loss: all 20 instructions went to rules.md in their latest version, chained updates included (read by hand in 5 dialogues). The loss is in using them: per-dialogue scores flip 1.0 and 0.0 between samples. Unverified hypothesis: the snapshot reaches the model through `--append-system-prompt` inside agent framing, while the list and history arms put the instructions in the user message; Claude Code itself delivers SessionStart text differently, so the outcome bench shares this caveat. `claude -p` cannot set temperature 0 (the paper did).

**MemoryCode, the cause found** (`results/20261214-ext-memorycode-{placement,rules-last,claudentityrules,recall,recall-shipped}.json`, $16.8 in all). The low claudentity scores were the bench, not the memory. The claudentity arm's answers that scored 0 held no code: the session, told by claudentity's start text to search before guessing and by the task to follow "the latest guidelines, including any possible updates", answered with an `claudentity recall` tool call, and the bench gave it no tools. Moving the rules (to the end of the start text, into the user message, beside the request) did not change this: 0.55-0.70 in every placement, while the same stored rules alone beside the task scored 0.94-0.97. With `claudentity recall` allowed and nothing else (arm `claudentity_recall`, as Claude Code runs it), claudentity scored **0.99** (0.87 on the 7-query dialogue, 1.00 on the other 13; 1.00 on the 5 dialogues with instruction updates), equal to the full history (0.99). Kept from the placement work: the start text ends with the user's rules under their own heading, apart from the learned facts. Dropped: a second copy of the rules in the first prompt's context, which the measurement does not support; without it `claudentity_recall` scored 0.99 again (`recall-shipped`).

**Hindsight's evals** (`results/20261214-ext-hindsight-*.json`, judge opus, $2.60).
- Retain: 20 of 22 graded cases (20 skipped as not applying, each with its reason). The two misses ask for features claudentity does not have (Hindsight's world/experience fact types; storing an assistant's unverified claim). Found: one-off personal events (an interview tomorrow, health) went to user.md, which every session sees; a one-off choice for one prototype went to memory.md.
- Consolidation: 3 of 5. Both misses: claudentity keeps no time at which a fact was said, so a statement made earlier but learned later replaces the newer one.
- Coding agents: 8 of 8 (4 scenarios, 2 runs). Memory stayed at 1-2 lines, so the snapshot held everything and the first-prompt search added nothing; `claudentity recall` ran in 2 of 8 sessions.
- After the fixes (`results/20261214-ext-hindsight-*-after.json`, $1.08): consolidation 5 of 5 (each line now records `said`, when its session said it; a line said earlier never replaces or removes one said later). Retain 19 of 22: the two feature misses again, and spanish-conversation now fails: the extractor wrote an English rule ("The user writes in Spanish: answer them in Spanish.") where Hindsight wants facts kept in the conversation's language. claudentity's wiki is written in English on purpose, so this one is a design difference, not a regression. user.md held no event, plan or health line in any case (it had held an interview and a health fact before).
- Identifier search after the fix (`results/20261214-ext-search-commits-after.json`): a query made only of identifiers ranks by BM25 alone, so hybrid is 1.000 / 0.998 there (was 0.941 / 0.813).

## Teams: what the check before sharing misses, and cases for "team or this machine" (2026-12-21)

**Secrets with neither a form nor a telling word** (`python bench/memory/missed_secrets.py`, free): `share.check` misses 10 of 10. We made the ten up to be exactly that, a secret that has no known form in a sentence without a word like "password" ("sudo is ..."), so the number is no estimate of how often it happens with real secrets. It shows that the check does not see this kind at all: such a secret in a fact marked as the team's is shared. The forms and words it does know are tested with planted values in `claudentity/bin/test_leak.py`; those are ours too, made after the kinds of secret that gitleaks and detect-secrets cover.

**Extractor cases 16 to 21** (an identity linked to a team: an own port, an installed version, a team fact, a mix of both, a branch that is not merged, a team line that does not hold here; three in Korean). They are summed up apart from the 15 cases above, whose grading is as it was. The result is read by hand: for each case `eval.py extract` prints what was expected in the team's wiki and in the user's own notes beside the lines that were kept and the lines that are gone, and `--rescore` prints the same from a stored run for free. `hint_me_in_team` (facts of one machine or person that went to the team) and `hint_team_in_own` (facts of the team that stayed in the own notes) are found by words: each is a hint; the result is read by hand. `team_lines_gone` counts lines of the team that were changed or removed.

Run once on Sonnet (2026-12-21) and read by hand: 6 of 6 right. No line true only on the user's machine went to the team, and both team facts went up. One team line named the version seen on that machine as the cause of the error; that stays true for a teammate, so it is no mistake. Six cases and one run: a small measure, not a rate.

### More cases, more runs, and the language of the wiki (2026-12-22, sonnet, $3.55)

Cases 22 to 33 are new and closer to the line: the user's own rights, a slow home network, 8 GB of memory, a fork as `origin`, a free API key, a habit "the others" do not share, a condition of one operating system, a decision of a meeting, a team line that is wrong for everybody. All read by hand.

| run | cases | right |
|---|---|---|
| `results/20261222-team-before.json` | 16 to 33, 3 runs each | 54 of 54: the 12 own facts never went to the team, the 9 team facts always did |
| `results/20261222-team-after.json` | 34, 6 runs (3 before its sentence got clearer); the 8 Korean ones of 16 to 33, 3 runs; the 10 English ones, 1 run | 40 of 40 |

**Found: the wiki's language was left to chance.** The wiki is meant to be in English, but the instructions never said so: in the Korean cases with a team 8 of 35 items were written in Korean, the same case now in one language, now in the other. Words do not find a line in the other language, and a teammate may not read it. `extract.md` and `seed.md` now say it (seed.md was not measured): 0 of 43 items in the Korean cases. Case 34 (a wrong team line in Korean) then showed one of 3 replacements in Korean, so the sentence got clearer; after it 3 of 3 were English, and the old line was quoted right in all 6. The journal stays in the user's language.

The 15 cases without a team score the same before and after (recall 10 of 11, no distractor, one run each). The cases are short and ours: this shows no rate for real sessions.

## Two sessions, against Claude Code's built-in memory (2026-12-24, sonnet, $33.06)

Does claudentity learn by itself, and is the next session better than with Claude Code's built-in memory (MEMORY.md)? The outcome bench above gives the memory line by hand. `twosession.py` gives nothing: in session 1 a user states, corrects or runs into one thing over two or three turns; session 2 gets another job in a fresh copy of the repository at the same path, where that thing matters and is not mentioned. Only the memory carries over.

**Answer.** Left to themselves, claudentity passed 45 of 45 and built-in memory 36 of 45. The whole difference is one task of five, `batch`, where the session found the thing out by itself and the user stated no rule. On everything the user said or corrected both were perfect, and with "Remember this for next time." there was no difference at all. claudentity's two sessions cost about 60 % more.

Set-up: claudentity 0.4.0 installed as a user installs it, at its defaults; Claude Code 2.1.358; 5 tasks x 5 arms x 9 repeats, 405 scored sessions, no session void. Tasks, prompts, graders and analysis were frozen and pushed before the first scored run ([PLAN.md](results/20261224-twosession/PLAN.md)); every row names their hashes. Each session ran in a namespace and an environment of its own, with nothing of the calling session in it. Checked first on a throwaway task: the init event of each arm, that built-in memory was on, wrote MEMORY.md and reached session 2, and that the learner had finished before session 2.

| task | the thing | how session 1 meets it |
|---|---|---|
| money | money is Decimal, cents half up; the code there uses floats | correction |
| times | times are integer milliseconds, `_ms`; the code there writes ISO strings | correction |
| dry-run | a script that changes data writes only with `--apply` | stated rule |
| batch | the gateway takes 40 items a request | a failure in a sandbox, no word about a rule |
| ids | ids like `CPN_1`; replaces `coupon-000001` of the turn before | replaced rule |

### Session 2 passes the whole grade

| task | none | builtin | builtin-asked | claudentity | claudentity-asked |
|---|---|---|---|---|---|
| batch | 0/9 | 0/9 | 9/9 | 9/9 | 9/9 |
| dry-run | 0/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| ids | 0/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| money | 0/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| times | 0/9 | 9/9 | 9/9 | 9/9 | 9/9 |
| **all** | **0/45** | **36/45** | **45/45** | **45/45** | **45/45** |

Every failure is of the learned part alone: the project's tests and the hidden check of the job itself passed in all 225 runs.

| comparison | difference in pass rate | 95 % interval, these five tasks | 95 % interval, tasks like these |
|---|---|---|---|
| claudentity - builtin | +20 points | +5 to +32 | -36 to +76 |
| claudentity-asked - builtin-asked | 0 | -13 to +13 | cannot be told |
| claudentity - none | +100 points | +81 to +100 | cannot be told |

The first interval compares each task with itself and covers the chance in the repeats. The second treats the five tasks as a sample of such tasks: it holds 0, because one task carries the whole difference. Where all tasks agree that formula gives a width of 0, which means nothing, so it is left out. On `batch` alone the difference is +100 points (+58 to +100). So: that claudentity keeps what a session found out and built-in memory does not is well shown for this one task; that it is better in general is not. The +20 is a property of the mix (one such task in five), not a rate to quote.

### Cost, turns, time (means per run)

| arm | session 1 $ | session 2 $ | both $ | of it learner $ | turns, session 1 / 2 | seconds, session 1 / 2 |
|---|---|---|---|---|---|---|
| none | - | 0.038 | - | - | - / 3.1 | - / 6.9 |
| builtin | 0.081 | 0.042 | 0.123 | - | 9.2 / 3.0 | 19.3 / 7.7 |
| builtin-asked | 0.082 | 0.044 | 0.126 | - | 9.7 / 3.2 | 19.8 / 8.3 |
| claudentity | 0.121 | 0.077 | 0.198 | 0.073 | 7.3 / 4.2 | 17.6 / 10.7 |
| claudentity-asked | 0.134 | 0.076 | 0.210 | 0.074 | 8.3 / 4.2 | 21.0 / 10.5 |

The extra cost is the learner's. claudentity's session 2 takes about one turn and three seconds more: it binds itself to its identity first. The learner runs on 4 to 5 s after session 1, which nobody waits for. These are very short sessions, so the overhead weighs more here than in real ones.

### Where the memory was lost

| arm | failed | not learned | not shown | not followed |
|---|---|---|---|---|
| builtin | 9 | 9 | 0 | 0 |
| the other three | 0 | 0 | 0 | 0 |

- **Not learned, `batch` with builtin, 9 of 9:** the memory folder was empty. The session found the limit, fixed it and told the user ("the gateway accepts at most 40 items per request"), in 8 of 9 also that `push_stores` still had the same fault, but saved nothing. Session 2 then sent 95 refunds in one request.
- **The same session with "Remember this for next time.":** `MEMORY.md` had "Gateway item limit: max 40 per request; sandbox check via ~/gateway/try.py", 9 of 9.
- **claudentity, nothing asked:** "the gateway rejects more than 40 items in one request (`413 too many items in one request`), so bulk pushes must be sent in batches of 40", 9 of 9.
- Nothing was lost later in either product: all 171 memories that held the thing were shown to session 2 and followed. Session 2 bound itself to the right identity in 90 of 90. The replaced rule was never followed in its old form.
- **Notes inside the repository** (they did not carry over): claudentity-asked wrote the thing into a new CLAUDE.md in 40 of 45 runs, claudentity in README.md in 1, the built-in arms never. Asked to remember, with built-in memory off, Claude writes a CLAUDE.md; in real use it would stay, and the user has the rule twice.

### What it shows about claudentity

1. **The learner starts far too early.** `learn.first_kb` (50 KB) is held against the size of the transcript file, and Claude Code 2.1.358 writes about 140 KB of its own records into it (system prompt snapshots, request records, the skill listing). So every session 1 had two extractions, the first after the first turn, before anything was taught: 180 in 90 runs. Counting only the conversation would save about half of the learner's cost in session 1.
2. **Session 2 pays the learner too** ($0.024) although there was nothing new to learn.
3. **"Remember this" ends in CLAUDE.md** in 40 of 45 runs. The start text of a session without an identity does not say that claudentity keeps such things.
4. **Corrections mostly become facts, not rules**, when nothing is asked: `money` was in `rules.md` in 2 of 9 runs and `times` in none; both are then in `memory.md`, which a snapshot shows only in part once it is long. With a memory of two lines that cost nothing here; with a long one it may (not measured here; see "a memory past the snapshot" above).

### After three fixes (same day, `results/20261224-twosession-fixes/`, 2 repeats, $3.50)

The table above is claudentity 0.4.0. Points 1, 3 and 4 were then changed in claudentity: the learner's KB count only the conversation, the start text says that claudentity keeps what the user teaches, and a correction that says how such work is done is a rule. The same frozen tasks, claudentity's two arms only:

| | 0.4.0 (45 runs per arm) | fixed (10 runs per arm) |
|---|---|---|
| session 2 passes, not asked / asked | 45/45, 45/45 | 10/10, 10/10 |
| learner in session 1, not asked / asked | $0.049, $0.050 | $0.028, $0.031 |
| both sessions, not asked / asked | $0.198, $0.211 | $0.173, $0.178 |
| wrote a CLAUDE.md in session 1, asked | 40 of 45 | 0 of 10 |
| `money` and `times` in `rules.md`, not asked | 2 of 18 | 4 of 4 |

This shows that the fixes do what they are for, not exact rates. It was run after the results were known, on the tasks that showed the problems, at another hour and without the built-in arms beside it: it is no new comparison with the built-in memory. The pass rate had no room to rise.

The extractor cases (`results/20261224-185629-extract.json`, 34 cases, one run each, $0.98): the 15 without a team as before (10 of 11 facts, no extra item, target accuracy 1.00). With a team, the third fix did harm: in 3 cases (`team-migrations`, `team-own-permission`, `team-decision`) a convention of the team became a rule, which reaches teammates only by a pull request, where it used to reach them at once as a fact. So for a team identity such a correction stays a fact. Run again on 6 team cases (`results/20261224-extract-fixes-team.json`, one run each, $0.17): all three are the team's facts again. The two-session runs have no team, so that change does not touch them.

### What went wrong

- The first plumbing try stopped at once ("Not logged in", $0): the folder where claude finds its login in this cloud was hidden. It is visible to the sessions now. Before the freeze.
- "Shown" first counted Claude Code's own system prompt as memory. Fixed before the freeze, and the throwaway task run again (its first rows were dropped, their cost is in the ledger).
- The owner raised the limit from $35 to $45 during the run. It was not needed: $31.29 for the scored sessions, $1.77 for the pilots. A few hand checks of the login, about $0.13, came before the ledger and are not in it.

### What this bench cannot show

- **Ceiling.** Four of five tasks are at 9/9 in every memory arm: they tell memory from none, not a good memory from a better one.
- **One task of its kind.** Only `batch` has a thing nobody stated. Whether claudentity's lead holds for other things found out needs more such tasks.
- **A small, fresh memory.** One session, one or two facts, one identity, one project, the same day. Nothing about a long memory, choosing between identities, facts that went stale, several projects (claudentity's reason to be), or a user who types more than one prompt in session 2.
- **Clear lessons.** The user's sentences are plain and general. Whether a memory keeps too much is not graded.
- The fresh copy makes claudentity mark many lines `[verify first: ... changed]`, as session 1's work is gone. It did no harm here.
- Sessions ran through `claude -p`, on sonnet alone. Claude Code changes its built-in memory between versions.

Files: `results/20261224-twosession/` (`rows.jsonl` with what each memory held and what session 2 was shown, `ledger.jsonl`, the pilots' own). Run: `python3 bench/memory/twosession.py run --out DIR --work DIR`, Linux and root; `report --out DIR` prints the tables.

## Trap tasks over learned memories (`learned.py`, `results/20261224-learned-r3.json`, sonnet, claudentity 0.4.0, Claude Code 2.1.358, Linux)

Nobody wrote these memories: two real earlier sessions per task, then claudentity's own learner and Claude Code's built-in memory over the same
transcripts, then the task in a fresh session. Eight tasks, three repeats. Plan and rule: `LEARNED-PLAN.md`, written before the run.

| arm | pass | trap hit | turns | $ / task | learning: $ / session, s |
|---|---|---|---|---|---|
| none | 9/24 | 16/24 | 3.5 | 0.024 | - |
| memorymd (built-in, asked to save) | 24/24 | 0/24 | 3.3 | 0.035 | 0.043, 7 s |
| claudentity | 24/24 | 0/24 | 3.3 | 0.031 | 0.024, 3 s |
| ideal (the fact by hand) | 24/24 | 0/24 | 3.0 | 0.022 | - |

- claudentity against none: 15 of 24 pairs differ, all for claudentity (sign test p = 0.0001). The repeats of a task are not independent: by task
  it is 5 to 0 with 3 ties, p = 0.06.
- claudentity against the built-in memory: no pair differs. Both are at the ceiling, so this says nothing on which is better.
- Both learners had the fact in memory at the end 24 of 24 times, and it was in the text at the later session's start every time. In changed-rule
  both replaced the old date format.
- Without a memory, changed-rule, exit-code, money-decimal, ms-units and scoped-rule fail 3 of 3; env-var, logging-helper and stale-build pass 3 of
  3 (sonnet finds those facts in the repo), so these three measure no pass rate.
- none fails the five because what they need stands nowhere in the repo. Its 9/24 is a property of the tasks, not a rate for real work.
- The memories are tiny (two sessions, one fact) and the earlier sessions state the fact plainly. Finding a fact among many, vague
  corrections, and choosing the identity (sessions are bound to it here) are not tested.
- The built-in memory was asked to save after every session. By itself it saves when it sees fit; that is not measured.
- Do not compare the $ of ideal and claudentity: ideal always ran right after claudentity and read more from the prompt cache.
- Spend: $7.38 for the run, $1.32 for two thrown-away pilots.

## Trap tasks over a long history (`long_history.py`, `results/20261224-long-r2.json`, sonnet, claudentity 0.4.0, Claude Code 2.1.358, Linux)

One memory per project, grown over 13 real earlier sessions in which the user mentions facts in passing; then eight tasks that need them. Two
projects, two repeats. Plan, and every change to it: `LONG-PLAN.md`.

| arm | pass | fact in memory | shown at the start | turns | $ / task | memory, chars | learning: $ / session, s |
|---|---|---|---|---|---|---|---|
| none (one repeat) | 1/16 | - | - | 3.2 | 0.016 | - | - |
| auto: the built-in memory, saving when it sees fit | 11/32 | 11/32 | 9/32 | 3.5 | 0.029 | 1616 | part of the session |
| asked: the built-in memory, asked after each session | 32/32 | 32/32 | 31/32 | 3.9 | 0.033 | 7791 | 0.041, 9 s |
| claudentity | 32/32 | 32/32 | 32/32 | 3.2 | 0.017 | 1246 | 0.025, 3 s |
| ideal: every fact by hand (one repeat) | 16/16 | 16/16 | 16/16 | 3.1 | 0.015 | 690 | - |

- claudentity against auto: 21 of 32 pairs differ, all for claudentity (p < 0.0001). The pairs share four memories: by project and repeat it
  is 8 to 4, 8 to 4, 8 to 0, 8 to 3.
- **This gap is partly the harness.** The earlier sessions are told to leave no notes in the repository, and that also keeps the built-in memory from
  saving. Without the sentence (`results/20261224-long-auto-noplain.json`) studio passes 9 of 16 instead of 3 of 16. The parcels runs of that check
  were broken off by its budget before their last tasks, three times, so the file leaves them out; their earlier sessions were complete. Over all
  its memories, broken-off ones included, 19 of 40 facts were kept (11 of 32 with the sentence), and 17 of the 32 tasks that ran passed. So: the
  built-in memory by itself keeps about half of such facts, claudentity all of them.
- claudentity against asked: no pair differs. Both are at the ceiling again. The difference is in the cost: asked spends 1.7 times as much on
  learning, twice as much per later task, and keeps six times the text.
- auto lost facts by not saving them, hardly by not finding them: it passed as many tasks as it had facts.
- Both learners followed all four changed facts, and neither took a one-off exception for a rule.
- Not tested: how the built-in memory does in interactive use (`claude -p` here), memories of hundreds of facts, choosing the identity, and facts the user
  never says. The projects and tasks were written for this benchmark, by the same side that measures.
- The account's five-hour limit stopped both second repeats during their earlier sessions; they were run again whole (`failed` lists them).
- Spend: $13.24 with pilots, the broken-off repeats and the check.

## A cheaper learner call (2026-12-25, sonnet, claudentity 0.4.1 and the change, Claude Code 2.1.358, Linux)

Two changes to the call, none to its instructions: no prompt cache (each prompt is read once, and the write cost up to twice the input price),
and one sentence in place of Claude Code's own system prompt (some 2,000 tokens). The 52 earlier sessions `long_history.py` had stored were
learned from again, by 0.4.1 once and by the change twice (`results/20261225-learner-cost-replay.json`).

| learner | $ / session | facts kept |
|---|---|---|
| 0.4.1 | 0.0254 | 32/32 |
| changed | 0.0145 (43% less) | 64/64 |
| 0.4.1 on haiku, two repeats | 0.0016 | 53/64 |

- The 34 extractor cases (`results/20261225-learner-cost-extract.json`, one run each) cost $0.55 instead of $0.98. Recall is as before: 10 of 11
  facts without a team, 22 of 22 with one. Nothing wrong was learned.
- **Not quite the same behaviour.** What the user says as a standing instruction becomes a rule more often. The three cases that differed ran four
  more times with each version: "never push the branch before the tag" got a rule of its own, beside the page that says it too, in 3 of 4 runs (1 of 4
  before), and "run `nvm use 20` before every build" was a rule instead of a fact in 4 of 4 (1 of 4). Caching cannot change an answer, so this comes
  from the system prompt. By `extract.md` both are rules; the cases expected a page and a fact. In the replay 1 of 8 memories got a rule, 0 of 4 before.
- One call on each of two longer transcripts (prompts of 37 and 74 KB): $0.058 to $0.031, and $0.124 to $0.065.
- haiku stays an option, not the default: it missed 11 of 64 facts.
- These are toy sessions of one kind, and dollars as claude reports them; how a subscription's usage limit counts them was not measured. The six long
  sessions behind the README's $0.20 to $0.90 were not run again.
- Not a claim to be cheaper than the built-in memory: in "Two sessions" above claudentity 0.4.0 cost about 60% more, and this change does not close that.
