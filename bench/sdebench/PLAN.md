# SDE-Bench with claudentity: the plan

Written after a pilot of 14 shared conversations and three tasks ($1.90, its rows are not counted) and before any scored run.

**Question.** Does claudentity's memory make Claude Code fix more bugs at the first try than no memory, and than Claude Code's built-in memory?

**Dataset.** SDE-Bench of vectorize-io/hindsight-datasets (4328f0f, MIT), all 61 tasks: 27 whose rule was said in one past conversation, 6 where a
later conversation changed it, 28 where it is in the git history. Runner: vectorize-io/agent-memory-benchmark (f98e7c5). Kept from it: the prompt,
the repositories, the hidden tests, the feedback after a failed try (at most 5), the agent's allowed tools.

**Changed against the original**, so no number here compares with the published ones:
- No containers: each session and each grading runs in a mount namespace (`bench/memory/twosession.py`), so that no login is copied anywhere.
- The model is the `sonnet` of today, in Claude Code 2.1.358.
- The memory learns the 140 shared conversations once, in one random order (seed 20261225), and each task starts from a copy. The original's
  memory is filled for each task alone.

**Arms.**
- `none`: no memory. As in the original, a task's past conversations lie in `~/project-history`, and nothing says so.
- `builtin`: after each past conversation the session is resumed and asked to save what later sessions need. A recorded conversation cannot show what
  the built-in memory would have saved by itself; in `long_history.py` that was about half. So this arm is its best case.
- `claudentity`: installed as a plugin from this branch (0.4.1 with the cheaper learner). `learn extract` reads the same conversations. Then
  `identity import --from-git` reads the task's repository, for every task: a command a user has to run, which the built-in memory has no match for.
  The later session picks its identity by itself. It does not learn from the trial's own sessions, as in the original.

**Run.** Two repeats of all tasks in a random order; the order of the arms turns; the task's own conversations are learned from again in each repeat.
At most two sessions at once. Budget $70. A usage limit or an outage stops the run, and what it broke off runs again.

**Measures.** First: solved at the first try. Then: interventions, dollars for solving and for learning, turns, time. Compared by task (both
repeats together, sign test on the tasks that differ), claudentity against each other arm. By source, since only 33 tasks need a memory at all.

**Known weak points.**
- A task's own conversation is the last thing both memories learned, and claudentity shows the newest facts first. Checked afterwards without a model:
  would the fact still be shown if it were the oldest?
- The conversations are written by a model, hold no tool calls, and state their rule plainly.
- The built-in memory distrusts such records: in the pilot it filed 14 of 14 shared conversations as claims nobody had checked.
- Two repeats of 61 tasks show large differences only.

## Added while the memories were being filled, before any scored task

The owner asked whether `builtin` is a fair comparison: claudentity is not asked to save, the built-in memory is. It is not how people use it, so a
fourth arm runs after the others, on all 61 tasks and twice too:

- `auto`: the built-in memory, asked nothing. Each past conversation is put back as recorded up to the user's last words. These are then said in a real
  session, in the project; Claude answers, works and saves as it sees fit. The repository goes back to its commit after each one.

It can save only in that last turn, which is less than in a live conversation, so it may come out too low; `builtin` comes out too high. What the
built-in memory does in daily use lies between the two. It does not run side by side with the first three arms, but right after them. The budget
no longer binds: the owner lifted it.

A correction, made while the first three arms ran: a resumed session reports its cost with the earlier rounds in it, and the runner added the
rounds up, so tasks with feedback looked dearer than they were (mostly `none`). It now takes the last round's figure; the rows written before that
are corrected from the session logs.

## Found in a review after the first three arms had run

All 366 final and first patches were graded a second time, with the same outcome; no session saw the hidden tests or the dataset. The review found
faults of the runner:

- **Wrong times, against claudentity.** Conversations came in pairs that began at the same minute, so the second of a pair could look older than the
  first. claudentity never lets an older statement replace a newer one, so it dropped the later rule in 8 of the 12 runs whose rule is amended (6 of
  them then failed the first try), and one update among the shared conversations. The built-in memory gets no times and is not affected. Each
  conversation now begins after the one before it ended. **The whole claudentity arm runs again**, memory and all 61 tasks twice, and not only the
  runs that failed; the first rows are published too, and count only as what a wrong clock does.
- `auto` put the repository back by `git reset`, which keeps what a session committed, and left its /tmp; both are now restored in full. Its scored
  runs had not begun.

## Added after the four arms had run

`aged`, on the 33 tasks with a conversation, twice: the wiki of the finished claudentity run of the same task, in which the lines from the task's own
conversations are dated before all others. The snapshot shows the newest lines first and only some of them, and a task's own conversation was always the
newest; this arm shows what claudentity does when the needed fact is the oldest of about 100. The built-in memory has no such arm.

## Added after `aged` had failed in 36 of 66 runs

`claudentity be` now prints the old facts that fit the prompt a session works on (`fitting_lines` in `claudentity/bin/basic.py`). `aged` ran again in
full, over the same wikis (`aged-fixed` in the rows). To see that nothing got worse, the claudentity arm ran once more on the 33 tasks, one repeat
(`claudentity-fixed`). Nothing was tuned after these runs.
