# VibeMemBench trial (2026-12-24, claudentity 0.4.0)

**A feasibility trial: three targets, one run per arm. It says nothing about claudentity, and its scores do not compare with the
paper's.** The plan and the rule that picked the targets were committed first: [PLAN.md](PLAN.md).

It works in a Claude Code cloud container: Hugging Face, Docker and the images, the evaluator, both learners, the solver. The trial
cost $8.50 as claude reports it, probes included.

## What differs from the original

| | original | here |
|---|---|---|
| agent | mini-swe-agent, a model endpoint and an API key | `claude -p` (sonnet 5.6, Claude Code 2.1.358) on its own login |
| tool | one `bash` in the container | the same, as an MCP server (`box.py`); no other tool |
| task prompt, 60 s limit, elided output, `/testbed`, how a patch is submitted | `swebench.yaml` | the same text and rules |
| network in the container | on | off, so the upstream fix cannot be looked up |
| limits | 250 steps, $3 | 250 turns, $1.20 (none came near) |
| memory | the one best item for the issue, put in the prompt (`add`, `search`, top 1) | what each product itself gives a session |
| runs per target | 4 | 1 |
| scoring | `vendor/eval.py` | the same file, unchanged |

mini-swe-agent calls a model API through litellm, so it needs a key. A Claude Code login is for Claude Code; nothing here takes it out.
With a key, a `memory_systems/claudentity.py` adapter could run the original agent.

## How each memory is built

`history.py` turns each earlier trajectory (number below the target's, oldest first) into a Claude Code transcript: the issue as the
user's message, the agent's reasoning and text, its commands with the output it saw, the patch it submitted. The harness's own
instructions are left out: they are no user's words. Both learners get the same files, in the same order, with sonnet. Nobody edits
what they write.

- `memorymd`: Claude Code resumes the transcript with its built-in memory on and is asked to save what later sessions need. (It is asked;
  by itself it saves only when it sees fit.) It sees the commands' output. The solver starts with `MEMORY.md` and can read the files it names.
- `claudentity`: `claudentity learn extract` per transcript, what its hook runs when a session ends. By design it reads a condensed
  transcript, without command output. The first session makes the identity, the later ones are bound to it. The solver gets the start
  text and first-prompt lines through `--append-system-prompt` and can run `recall` in the container. Not tested: choosing the identity.

The past agent was another model (deepseek-v4-flash), and nothing says which of its patches were right. That holds for both learners.

Kept apart: every claude has an empty config folder of its own, no plugin, setting or memory of the calling session, and no file tool on
the machine (the built-in learner has Read, Write and Edit; all 96 of its file calls were in its memory folder). The images hold no
commit after the base. The target's patch, test patch and PR text are checked to appear nowhere in what a solver is given.

## Results

Evaluator check, each target: the reference patch passes; an empty patch fails; a patch that only adds a text file fails too.
(The evaluator refuses an empty patch without running a test, hence the third.)

| target | arm | trajectories | learning $ / s | solving $ / s | turns | resolved |
|---|---|---|---|---|---|---|
| brutils-python-125 | none | | | 0.10 / 25 | 9 | no |
| | memorymd | 10 (1 refused) | 1.09 / 114 | 0.09 / 21 | 7 | no |
| | claudentity | 10 | 0.46 / 61 | 0.10 / 25 | 7 | no |
| nox-267 | none | | | 0.08 / 71 | 8 | yes |
| | memorymd | 7 | 1.79 / 89 | 0.10 / 49 | 8 | yes |
| | claudentity | 7 | 0.41 / 43 | 0.13 / 80 | 12 | yes |
| mkosi-3346 | none | | | 0.19 / 60 | 14 | no |
| | memorymd | 11 | 2.69 / 134 | 0.21 / 77 | 12 | no |
| | claudentity | 11 | 0.80 / 74 | 0.24 / 66 | 12 | no |

Scoring a patch takes about a second. The two failures are the same in every arm and turn on something the issue does not say: the
hidden test wants `01310-200` where all wrote `01.310-200`, and a new setting stored as a `Path` where all stored a string.

Worth knowing before a real run:

- **A safeguard can refuse a transcript.** One of the 28 built-in memory calls was refused (`reasoning_extraction`): a transcript full of written-out
  reasoning. It was not retried or reworded; that trajectory taught that arm nothing. In 3,859 calls, expect many.
- The evaluator wants exactly the expected tests to pass, so a solver that adds a passing test to the same file is scored as failed.
- `results/rows.jsonl` holds every call, `results/ledger.jsonl` the spend.

## Disk

Three images: 2.1 GB to pull, 7.2 GB on disk. All 111: 113 GB to pull (78 GB of distinct layers), so remove each after its target; the
largest is 3.9 GB to pull, by the same ratio about 14 GB on disk. The whole history is 2.3 GB. 30 GB is enough one image at a time.

## What a real run would cost

`estimate.py`, three arms, sonnet. Learning is fitted on the trial's calls against file size (r2 0.94 and 0.84); solving is a mean of only
9 sessions ($0.14). Ranges are 10 to 90 % of random draws. "Shared" learns a repository's history once and copies the memory at each target's cut.

| targets | 1 run: $ | shared | 4 runs: $ | shared | hours, 2 sessions at once (1 / 4 runs) |
|---|---|---|---|---|---|
| 20 random | 270 (183 to 361) | 247 | 293 (209 to 382) | 269 | 2 / 4 |
| 20 with the least history | 28 | 28 | 53 | 53 | 1 / 2 |
| 50 random | 672 (560 to 788) | 540 | 736 (626 to 846) | 604 | 5 / 8 |
| 50 with the least history | 128 | 127 | 190 | 189 | 2 / 5 |
| all 111 | 1,496 | 982 | 1,634 | 1,119 | 10 / 17 |

Learning is nearly all of it, and the built-in memory's is the larger part: for all 111, about $1,156 against claudentity's $295.
Repeats are cheap. The hours leave out usage limits, which would stretch the larger runs over days.

## Run it

    python sizes.py test.parquet files.json sizes.json ; python pick.py sizes.json
    python check.py <VibeMemBench> test.parquet <work> <id>...
    python trial.py --bench <VibeMemBench> --data <dataset> --work <work> all <id>...     # <work> holds mini-swe-agent's swebench.yaml
    python estimate.py sizes.json files.json ; python -m unittest test_vibemem.py

The work folder holds transcripts, memories and patches: never commit it. The ledger in `results/` counts toward the limit in `trial.py`.
