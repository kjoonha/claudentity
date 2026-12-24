"""The targets of the VibeMemBench trial: a fixed rule and a fixed seed over sizes that `sizes.json` holds.

Rule: compressed image at most MAX_IMAGE_MB and MIN_HISTORY..MAX_HISTORY causally earlier trajectories. The ids that pass are
sorted, shuffled with SEED, and taken from the front. One that fails the evaluator check (reference patch passes,
empty patch fails) is replaced by the next in that order; nothing else moves the choice."""
import json
import random
import sys

SEED = 20261224
MAX_IMAGE_MB, MIN_HISTORY, MAX_HISTORY = 800, 5, 12


def order(rows):
    ids = sorted(r["id"] for r in rows if r["img_mb"] and r["img_mb"] <= MAX_IMAGE_MB
                 and MIN_HISTORY <= r["n_hist"] <= MAX_HISTORY)
    random.Random(SEED).shuffle(ids)
    return ids


if __name__ == "__main__":
    got = order(json.load(open(sys.argv[1])))
    print("%d targets pass the rule; order:" % len(got))
    print("\n".join(got))
