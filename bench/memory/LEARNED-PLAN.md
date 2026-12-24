# The trap benchmark with learned memories: the plan, written before any run

`outcome.py` gives its warm arm a memory line written by hand, so it shows that a good memory helps, not that claudentity learns it. `learned.py`
lets real earlier sessions happen, lets the real learners read them, and then runs the task. How: the head of `learned.py`.

- Eight tasks: three of `outcome.py`'s and five new ones. Two of the old ones (custom-runner, generated-file) are left out: sonnet passes them
  without a memory every time.
- Four arms: `none`, `memorymd` (Claude Code's built-in memory, asked to save), `claudentity`, `ideal` (the fact by hand). Three repeats, each
  with its own earlier sessions and its own learning: 24 comparisons per pair of arms.
- What counts: the share of later tasks that pass, over all tasks. Pairs are compared with a sign test (same task, same repeat). First
  claudentity against none, then claudentity against memorymd. Turns, cost and time are reported, not tested.
- A task-and-repeat that breaks off (an error, the budget) is left out whole, for every arm, and is listed. None is run again for its result.
- What the tasks are: most need something only the user said. `none` is meant to fail those. The pass rates say how well a memory carries
  such facts, not how often real work needs them.
- Spend: at most $15 as claude reports it, two sessions at once, sonnet.
- A pilot of one task may lead to fixes of the harness. It is thrown away.

## After the pilots, before the run

- The first pilot (scoped-rule, stale-build) showed the harness losing the built-in memory's notes: it wrote them to CLAUDE.md in the repo, which
  is reset. The learner is now told where its memory folder is and that repo files are not kept. The earlier sessions are told to leave no notes
  in the repo, because one wrote the rule to `.claude/rules` and the learner then took it as saved. Both changes help that arm, not claudentity.
