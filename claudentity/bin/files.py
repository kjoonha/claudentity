"""Writing files safely: whole or not at all, and owner-only. Shared by every part of claudentity."""
import io
import os
import time


def replace_file(src, dst):
    for attempt in range(20):
        try:
            os.replace(src, dst)
            return
        except OSError:  # Windows: another process has the file open for a moment
            if attempt == 19:
                raise
            time.sleep(0.05)


def write_text_atomic(path, text, fsync=False, private=False):
    """Write `text` (str, or bytes as they are) to `path` whole or not at all: through a temporary file beside it
    (named with the pid: two processes may write the same file), its folder made when missing. `fsync`: on disk
    before the swap. `private`: owner-only (write_private)."""
    folder = os.path.dirname(path)
    if folder and not os.path.isdir(folder):
        os.makedirs(folder)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600 if private else 0o666)
    if private:
        os.chmod(tmp, 0o600)  # a stale temporary file kept its wider mode
    if isinstance(text, bytes):
        f = io.open(fd, "wb")
    else:
        f = io.open(fd, "w", encoding="utf-8", newline="\n")
    with f:
        f.write(text)
        if fsync:
            f.flush()
            os.fsync(f.fileno())
    replace_file(tmp, path)


def write_private(path, text):
    """Write a file only its owner can read: it may hold the user's env tokens. Whole or not at all, like every
    other write: claude reads these settings as it starts, and must never find one empty.
    Windows ignores the mode; the user's profile folder already guards it there."""
    write_text_atomic(path, text, private=True)


READ_TRIES = 4


def read_text(path):
    """The text of `path`, a byte-order mark a Windows editor wrote dropped. Raises IOError/OSError (and
    ValueError for text that is no UTF-8) when it cannot be read. Every file claudentity shares between processes is
    swapped in whole (replace_file), and on Windows a read while a writer swaps it in fails for a moment: such a
    read is tried again, unless the file is gone."""
    for attempt in range(READ_TRIES):
        try:
            with io.open(path, encoding="utf-8-sig") as f:
                return f.read()
        except (IOError, OSError):
            if attempt == READ_TRIES - 1 or not os.path.exists(path):
                raise
            time.sleep(0.05)
