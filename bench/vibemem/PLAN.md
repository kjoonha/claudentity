# VibeMemBench trial: the plan, written before any target ran

A feasibility trial of [VibeMemBench](https://github.com/AlibabaResearch/DAMO-ConvAI/tree/main/VibeMemBench) (arXiv 2609.23570)
with claudentity 0.4.0. It checks that the machinery works and what it costs. Its scores say nothing about claudentity.

## Which targets

`pick.py`: compressed image at most 800 MB and 5 to 12 causally earlier trajectories; the ids that pass (14 of 111), sorted, then
shuffled with `random.Random(20261224)`; the first three run:

1. `brazilian-utils__brutils-python-125`
2. `theacodes__nox-267`
3. `systemd__mkosi-3346`

A target is replaced by the next in that order only if the evaluator check fails on it (the reference patch must pass, an
empty patch must fail). The third runs only if the spend so far leaves room for it whole, all three arms.

## The variant

The benchmark's agent (mini-swe-agent) needs a model endpoint and a key. Here Claude Code (`claude -p`, sonnet) solves; its only
tool is `bash`, run in the target's container with no network. The benchmark's own evaluator scores the patch.
**These scores do not compare with the paper's**: another agent, another model, one run per arm instead of four.

## The three arms

- `none`: no memory. Claude Code's auto memory is off.
- `memorymd`: Claude Code's built-in memory. Each earlier trajectory, oldest first, becomes a Claude Code transcript; sonnet resumes
  it with the built-in memory on and is asked to save what later sessions need. The next session has what it wrote.
- `claudentity`: the same transcript files, oldest first, each read by claudentity's own learner (`claudentity learn extract`). The solver gets
  what the product gives a session: its start text and its first-prompt lines.

Both learners get the same files, in the same order, with the same model, and nobody edits what they write. No learner and no
solver sees the reference patch, the tests, `pr_description` or a trajectory that is not earlier than the target.

## Money

At most $15 as claude reports it, learners included, and at most 2 claude sessions at once. A call starts only when what is
spent plus the caps of what is running plus its own cap stays under that.

Changed while the learners ran: the owner raised the limit from $15 to $25, as a safety limit. The scope is the same.
