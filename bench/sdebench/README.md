# SDE-Bench: does a remembered rule fix the bug at the first try?

[SDE-Bench](https://github.com/vectorize-io/hindsight-datasets/tree/main/sdebench) (MIT, by the makers of Hindsight) has 61 bug reports on the boltons
repository. The obvious fix passes the tests the agent sees and fails a hidden one; the rule that decides is in an earlier conversation (33 tasks, 6 of
them with a rule that was changed later) or in the git history (28). After a failure the agent hears which tests fail and tries again, so nearly
everything is solved in the end: **the first try** is what counts.

`sde.py` runs it with Claude Code (sonnet) and scores with the original tests. `PLAN.md` has the plan, written before the scored runs, and every change
made since. Rows: `results/20261225-sdebench.json`.

## Result (25 December 2026, claudentity 0.4.1 with the cheaper learner call; every task twice)

| memory | first try, the 33 tasks that need a memory | first try, all 61 | $ to solve, all |
|---|---|---|---|
| none | 6/66 | 62/122 | 0.080 |
| built-in, nobody asks it to save | 8/66 (read below) | 64/122 | 0.080 |
| built-in, asked to save after every conversation | 64/66 | 120/122 | 0.101 |
| **claudentity** | **66/66** | **122/122** | **0.068** |
| claudentity, the needed facts being its **oldest** ones | 30/66 | - | 0.094 (33 tasks) |
| the same after the fix below | **60/66** | - | 0.072 (33 tasks) |

Each memory first learned from the same 140 conversations about other things, then from the task's own one or two. Learning, per conversation:
claudentity $0.022 (shared) and $0.026 (own), the asked built-in memory $0.050 and $0.047. By task, claudentity was better than no memory in 30 of 33
and worse in none; against the asked built-in memory it was better in 1, equal in 32: **no difference in success**.

## What it says

- **claudentity's own learner keeps the rule, the changed one too**, and a later session uses it.
- **Old facts needed a fix.** A session's start shows the newest facts, about 12 of 100 here. With the task's facts dated before all others, first-try
  success fell from 66 to 30 of 66. Sessions that searched the memory themselves passed 22 of 23 times; those that did not, 8 of 43. claudentity adds
  old facts that fit the first prompt, but a new session takes its identity during that prompt, so the lines came with the second one, after the
  failure. Now `claudentity be`, which binds the session, prints them: **60 of 66**, better in 19 tasks, worse in none. The normal case, the facts being
  the newest, stayed at 33 of 33 (one repeat).
- **Six old-fact runs still fail.** Each was shown some lines of its task but not the one that decided: at most 8 lines and 1,500 characters are
  added, and a task had 3 to 8 facts among some 100. These limits were left as they are, so as not to tune them to this benchmark.
- The built-in memory was not tested with old facts. Its index (70 lines) still fitted in what a session loads, so it may well do better there.

## What it does not say

- **8/66 is not what the built-in memory does in daily use.** That arm hears only the last words of each recorded conversation live. It then often
  made the change in the code, which leaves little reason to save anything, and the harness takes the code back. It saved in 0 of 140 shared and 5 of
  78 own conversations. The asked arm is the opposite, its best case: people do not ask after every session.
- The 28 history tasks separate nothing: every arm solved all of them, by reading the git log. claudentity also learned from it there
  (`identity import --from-git`, which a user has to run; $0.031 per task).
- Both repeats start from one memory of the shared conversations, so they are not independent: compare tasks, not runs.
- The conversations are written for the benchmark, one repository, one model. The scores do not compare with the published ones: sessions run in a mount
  namespace and not in the original containers, on another version of Claude Code and the model.

## Faults found on the way

- The first claudentity arm got 115/122. The runner had given pairs of conversations the same time, and claudentity took a changed rule for the older
  one and dropped it. The whole arm ran again with correct times; the first rows are in the file as `rows_wrong_times`.
- Costs of tasks with feedback were counted twice at first; the rows are corrected.
- All patches, 776 runs with their first and last, were graded a second time: the same outcome everywhere. An empty patch passes 0 of 61, the dataset's
  right fix 52 of 52, its naive one 0 of 46.

## Run it

Needs a clone of the Agent Memory Benchmark with the dataset at `datasets/sdebench` (`SDEBENCH`), a boltons clone (`SDEBENCH_BOLTONS_HOST`), Python 3.11
with pytest 8 in `/opt/sde-venv`, root for the namespaces, and Claude Code logged in. It took $105 as claude reports it, the discarded arm included and the
pilots not, some four hours at two sessions at once, and some 4 GB of disk.

    python3 sde.py check --work DIR                       # the grader, no model
    python3 sde.py base  --work DIR --arms builtin,claudentity,auto
    python3 sde.py run   --work DIR --arms none,builtin,claudentity,auto
    python3 sde.py run   --work DIR --arms aged           # after claudentity's
    python3 -m unittest test_sde                          # no model, no dataset
