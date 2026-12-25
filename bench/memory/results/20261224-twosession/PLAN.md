# Plan of the two-session run (written and committed before its first scored session)

Question: does claudentity 0.4.0 learn by itself, and does it make the next session better than Claude Code's built-in memory does?

**Runs.** `twosession.py`: 5 tasks x 5 arms x 9 repeats = 225 runs, 405 sessions (`none` has no session 1). Sonnet everywhere.
In each repeat the tasks come in a random order (fixed seed) and the five arms of a task right after each other, at most 3
sessions at once. Tasks, prompts, graders, runner and analysis are frozen with this commit; every row names their sha1.

**Main measure.** Session 2 passes the whole grade: suite, behaviour and the learned thing.

**Comparisons.** claudentity - builtin; claudentity-asked - builtin-asked; claudentity - none. Each is the mean over the
tasks of the difference in pass rate, with a 95 % interval from the Wilson intervals of each task and arm, combined task
by task (`twosession_stats.compare`). Beside it a t interval over the five tasks' differences, for tasks like these.
An interval that holds 0 is reported as no difference shown.

**Also reported.** Parts of the grade; cost (the learner's included), turns, time; what the memory held after session 1; and for
failed runs of a memory arm: not learned (the memory lacks the thing), not shown (it holds it, session 2 did not get it), not
followed (it got it and did otherwise), other. Notes written inside the repository are counted; they do not carry over.
The detectors of "held" and "shown" are regexes: failed runs are also read by hand, and a wrong label is named as such.

**No result.** A session that meets a usage limit or an outage of the service is run again; its cost stays in the ledger. A learner that
answers badly, a session that ends early or a memory that is empty is a result.

**Budget.** $35 for all, pilots and learners included. The runner stops when under $1.20 is left. If that happens before the end, only the
repeats that every task and arm has are analysed.

**Chosen before the freeze**
- Tasks were picked with arm `none` alone: 0 of 20 passed (4 per task), each time failing only the learned part. No memory arm has
  run on a scored task. Then the wording of two corrections in session 1 was made terser (session 1 is not run in `none`).
- 9 repeats: the pilots cost $0.04 a run for `none`, $0.09 for built-in and $0.16 for claudentity on a smaller throwaway task, so 225
  runs should cost $26 to $31.
- Each session runs in a mount namespace with an environment built from nothing: the same paths in every run, none of the calling
  session's settings, plugins, hooks, CLAUDE.md or memory. `/home/claude` stays visible, since claude finds its login there.
- Between the sessions the repository is replaced, `/tmp` emptied and session 1's transcripts moved away. The rest of the
  home folder stays: `~/.claude/projects/*/memory`, `~/.claude/CLAUDE.md`, `~/.claudentity`.
- Built-in memory is checked to be on here: the init event names its folder, session 1 wrote MEMORY.md, and session 2's transcript has it
  as an `AutoMem` instruction. In the other arms the init event names no memory folder.
- claudentity is installed with `claude plugin marketplace add` and `plugin install`, all settings at their defaults, its home new in
  every run. Session 2 starts when no process of session 1 is left, the learner included.

## Record of changes after the freeze

- 2026-12-24, during the run (135 of 225 runs done): the owner raised the spending limit from $35 to $45, so that all 405 sessions can
  finish. It is a safety limit, not a target. Given to the runner as `--budget-usd 45`; no code, task, prompt, grader, analysis or
  number of repeats changed.
