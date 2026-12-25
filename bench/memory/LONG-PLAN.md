# The long-history trap benchmark: the plan, written before any run

In `learned.py` both memories passed everything, so it cannot tell them apart. `long_history.py` makes remembering harder: one memory per
project over 13 earlier sessions, facts said in passing, four that change later, some that hold for one receiver only, two one-off exceptions.
How it runs: the head of `long_history.py`. The projects: `long_tasks.py`.

- Two projects with eight later tasks each, two repeats, each repeat with its own earlier sessions and learning: 32 pairs per comparison.
- Arms: `auto` (the built-in memory as it is), `asked` (asked to save after each session), `claudentity`; `none` and `ideal` in the first repeat only.
- What counts: the later tasks passed. First claudentity against auto, then claudentity against asked, each with a sign test over the pairs.
  The pairs of one project and repeat share one memory, so they are not independent: p is optimistic, and the count per project and repeat
  is reported next to it.
- Where a fact got lost is reported: in the memory at all, in the text at the session's start, used. A regular expression decides, so it is a
  hint. The pass rate does not depend on it.
- A project-and-repeat that breaks off is left out whole and listed. None is run again for its result.
- Spend: at most $15 as claude reports it, pilots included, two sessions at once, sonnet.
- Pilots may lead to fixes of the harness, and of tasks that `ideal` cannot do or `none` can. No task is changed for what a learned arm did.
  Pilots are thrown away.

## After the pilots, before the run

- Controls on all tasks: ideal 15/16, none 2/16. sms-text: the check wanted ß written out, which the fact did not say; the name has none now.
  clean-phone: the task's own example gave the form away; the service now wants 0049. carrier-csv passes without a memory and stays: it fails if
  the accountant's rule is applied to the carrier.
- A short learning pilot (three sessions, two tasks) ran as meant. "In the memory at all" no longer counts claudentity's log.md, which also
  names removed lines.

## After the first repeat

- The account's five-hour usage limit stopped both second repeats during their earlier sessions, before any later task. They are run again, whole
  and in new folders, with `--only-repeat 1`. The first repeat's results were known by then. The harness now also breaks off when a learner,
  not only a session, hits the limit.
- `auto` saved little. The earlier sessions are told to leave no notes in the repository, which might also keep the built-in memory from saving.
  A check without that sentence (`--no-plain`, arm auto, one repeat) is run apart and reported next to the result, whatever it shows.
- The check without the sentence: its budget broke off parcels, studio passed 5 of 8. One project does not settle it, so parcels is run again whole and
  a second repeat of both is added: the size of the main run's `auto` arm.
