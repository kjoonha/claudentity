# -*- coding: utf-8 -*-
"""Counts which of ten made-up secrets share.check lets through: they have neither a known form nor a word that tells
them, which is what it is known to miss. `python bench/memory/missed_secrets.py` prints kinds and counts, never a value.
The ten are ours, so the count says nothing about how often this happens with real secrets."""
import sys

import common  # noqa: F401  (puts claudentity/bin on the path)
import share

# (kind, a sentence): no finished secret of a real service, put together from pieces all the same
EXAMPLES = [
    ("a password after a command's name", u"sudo는 " + "qwer" + "1234!"),
    ("a user and a password with a slash", "staging: admin / " + "hunter" + "2!"),
    ("what to type at a prompt", u"들어갈 때 " + "shop" + "2026!" + u" 입력하면 된다"),
    ("a door code", "The server room opens with " + "48" + "21#"),
    ("a password after an ssh address", "ssh pi@buildbox, then " + "rasp" + "berry1"),
    ("a password that opens something", "Bold%" + "Fox42 opens the demo shop"),
    ("a password as a script's argument", "./open-shop.sh kim " + "Tiger" + "99"),
    ("random hexadecimal", "The carts are signed with " + "9f8e7d6c5b4a3928" + "1706f5e4d3c2b1a0"),
    ("a user and a password in Korean", u"vpn은 kim, " + "Winter" + "2026"),
    ("a phrase of plain words", "correct horse " + "battery staple unlocks the backup"),
]


def missed():
    """The kinds that share.check lets through, on a machine it knows nothing of."""
    return [kind for kind, text in EXAMPLES if not share.check(text, {"home": "", "user": "", "host": ""})]


def main():
    kinds = missed()
    for kind, _ in EXAMPLES:
        print("%-38s %s" % (kind, "missed" if kind in kinds else "held back"))
    print("missed %d of %d" % (len(kinds), len(EXAMPLES)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
