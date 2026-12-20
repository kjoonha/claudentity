#!/usr/bin/env python3
"""claudentity's command line. Python 3.8 or later, standard library only.

`setup embeddings` runs setup_embed.py (the optional local embeddings); every other command (`hook`, `be`,
`identity`, `learn`, `learned`, `forget`, `undo`, `why`, `recall`, `rules`, `wiki`, `team`) runs in core.py.
"""
import io
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:2] == ["setup", "embeddings"]:  # the optional local embeddings (setup_embed.py)
        import setup_embed
        return setup_embed.main(argv[2:])
    import core
    return core.main(argv)


if __name__ == "__main__":
    # Screen text contains characters a legacy locale (cp949, C) cannot encode.
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    sys.exit(code)
