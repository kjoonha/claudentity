# -*- coding: utf-8 -*-
"""Optional local text embeddings: multilingual-e5-small in ONNX, so a Korean question finds an English wiki line.

Nothing here is needed: when the packages or the model are missing (`claudentity setup embeddings` installs them),
`available()` is False and search stays BM25 alone. The packages (onnxruntime, tokenizers, numpy) live in their
own venv under the embeddings home, never in the system Python; this process adds that venv's site-packages to
sys.path only when it was made by the same Python major.minor. Passage vectors are cached in SQLite (journal mode
DELETE, never WAL: a home on NFS, GPFS or Lustre breaks WAL's shared memory). Every failure is logged once and
answered with None: a hook never breaks on it.

Where things are:
- the embeddings home: $CLAUDENTITY_EMBED_HOME, else the claudentity home (~/.claudentity)
- packages: <embeddings home>/venv
- model: config `embeddings.model_dir`, else <embeddings home>/models/multilingual-e5-small (model.onnx, tokenizer.json)
- cache: $CLAUDENTITY_INDEX_HOME/embed.sqlite, else <claudentity home>/index/embed.sqlite
- off: config `embeddings.enabled` false, or $CLAUDENTITY_EMBED=0
"""
import array
import glob
import hashlib
import os
import sqlite3
import sys
import time

MODEL_ID = "intfloat/multilingual-e5-small"
MODEL_NAME = "multilingual-e5-small"
MODEL_FILES = ("model.onnx", "tokenizer.json")
PREFIX = {"query": "query: ", "passage": "passage: "}
MAX_TOKENS = 512
BATCH = 32
PRUNE_DAYS = 90
TOUCH_EVERY = 86400  # a cached vector's last use is written at most once a day
BUSY_MS = 5000

_state = {}  # per process: "available", "model", "logged", "db"


def _core():
    import core
    return core


def _config():
    try:
        cfg = _core().load_config().get("embeddings")
        return cfg if isinstance(cfg, dict) else {}
    except Exception:  # noqa: BLE001 - a broken config never breaks a search
        return {}


def home():
    """The folder holding the embeddings' venv and models."""
    env = os.environ.get("CLAUDENTITY_EMBED_HOME")
    return os.path.abspath(os.path.expanduser(env)) if env else _core().claudentity_home()


def venv_dir():
    return os.path.join(home(), "venv")


def model_dir():
    custom = _config().get("model_dir")
    if isinstance(custom, str) and custom.strip():
        return os.path.abspath(os.path.expanduser(custom.strip()))
    return os.path.join(home(), "models", MODEL_NAME)


def cache_path():
    env = os.environ.get("CLAUDENTITY_INDEX_HOME")
    folder = os.path.abspath(os.path.expanduser(env)) if env else os.path.join(_core().claudentity_home(), "index")
    return os.path.join(folder, "embed.sqlite")


def venv_version(venv=None):
    """(major, minor) of the Python that made the venv, from its pyvenv.cfg, or None."""
    try:
        with open(os.path.join(venv or venv_dir(), "pyvenv.cfg")) as f:
            for line in f:
                key, _, value = line.partition("=")
                if key.strip() in ("version", "version_info"):
                    parts = value.strip().split(".")
                    return int(parts[0]), int(parts[1])
    except (IOError, OSError, ValueError, IndexError):
        pass
    return None


def site_packages(venv=None):
    """The venv's site-packages folder, or None."""
    venv = venv or venv_dir()
    found = glob.glob(os.path.join(venv, "Lib", "site-packages")) + \
        glob.glob(os.path.join(venv, "lib", "python*", "site-packages"))
    return found[0] if found else None


def _log(where, e):
    """One feedback line per process: a missing model is not news on every call."""
    if _state.get("logged"):
        return
    _state["logged"] = True
    try:
        _core().log_crash("embeddings: %s" % where, e)
    except Exception:  # noqa: BLE001
        pass


def enabled():
    if os.environ.get("CLAUDENTITY_EMBED", "").strip() == "0":
        return False
    return _config().get("enabled", True) is not False


def installed():
    """Whether the venv (made by this Python's major.minor) and the model files are there: files only."""
    return (venv_version() == tuple(sys.version_info[:2]) and site_packages() is not None
            and all(os.path.isfile(os.path.join(model_dir(), n)) for n in MODEL_FILES))


def _add_venv():
    sp = site_packages()
    if sp and sp not in sys.path:
        sys.path.insert(0, sp)


def available():
    """Whether embeddings can be used here: on, installed for this Python, and the packages import. Cached per
    process; the model itself loads at the first encode."""
    if "available" in _state:
        return _state["available"]
    ok = False
    if enabled() and installed():
        try:
            _add_venv()
            import numpy  # noqa: F401
            import onnxruntime  # noqa: F401
            import tokenizers  # noqa: F401
            ok = True
        except Exception as e:  # noqa: BLE001
            _log("import", e)
    _state["available"] = ok
    return ok


class Model(object):
    """multilingual-e5-small: tokenizer.json + model.onnx, mean pooling over the attention mask, L2 normalized."""

    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        t0 = time.time()
        self.tok = Tokenizer.from_file(os.path.join(folder, "tokenizer.json"))
        self.tok.enable_truncation(max_length=MAX_TOKENS)
        pad = self.tok.token_to_id("<pad>")
        self.tok.enable_padding(pad_id=1 if pad is None else pad, pad_token="<pad>")
        opts = ort.SessionOptions()
        opts.enable_cpu_mem_arena = False
        opts.intra_op_num_threads = min(4, os.cpu_count() or 1)  # a shared HPC login node: a few cores only
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(os.path.join(folder, "model.onnx"), sess_options=opts,
                                            providers=["CPUExecutionProvider"])
        self.inputs = [i.name for i in self.session.get_inputs()]
        self.load_seconds = time.time() - t0

    def encode(self, texts):
        import numpy as np
        out = []
        for start in range(0, len(texts), BATCH):
            enc = self.tok.encode_batch(texts[start:start + BATCH])
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            hidden = self.session.run(None, dict((k, v) for k, v in feed.items() if k in self.inputs))[0]
            m = mask[..., None].astype(np.float32)
            pooled = (hidden * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
            pooled /= np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
            out.extend(pooled.astype(np.float32).tolist())
        return out


def model():
    """The loaded model, once per process, or None."""
    if "model" not in _state:
        _state["model"] = None
        if available():
            try:
                _state["model"] = Model(model_dir())
            except Exception as e:  # noqa: BLE001
                _log("load", e)
    return _state["model"]


# ---------------------------------------------------------------- the passage cache

def _key(text):
    return hashlib.sha256((MODEL_ID + "\0" + text).encode("utf-8")).hexdigest()


def _db():
    """The cache connection, once per process, or None (then vectors are computed every time)."""
    if "db" in _state:
        return _state["db"]
    db = None
    try:
        path = cache_path()
        if not os.path.isdir(os.path.dirname(path)):
            os.makedirs(os.path.dirname(path))
        db = sqlite3.connect(path, timeout=BUSY_MS / 1000.0)
        db.execute("PRAGMA journal_mode=DELETE")  # never WAL: see the module's docstring
        db.execute("PRAGMA busy_timeout=%d" % BUSY_MS)
        db.execute("CREATE TABLE IF NOT EXISTS vec (key TEXT PRIMARY KEY, dim INTEGER, data BLOB, used INTEGER)")
        db.commit()
    except Exception as e:  # noqa: BLE001
        _log("cache", e)
        db = None
    _state["db"] = db
    return db


def _cached(keys):
    db, found = _db(), {}
    if db is None or not keys:
        return found
    try:
        for start in range(0, len(keys), 500):
            part = keys[start:start + 500]
            rows = db.execute("SELECT key, data, used FROM vec WHERE key IN (%s)" % ",".join("?" * len(part)), part)
            for k, data, used in rows:
                v = array.array("f")
                v.frombytes(data)
                found[k] = (v.tolist(), used or 0)
    except Exception as e:  # noqa: BLE001
        _log("cache read", e)
    return found


def _store(rows, touch):
    db = _db()
    if db is None:
        return
    now = int(time.time())
    try:
        db.executemany("INSERT OR REPLACE INTO vec (key, dim, data, used) VALUES (?, ?, ?, ?)",
                       [(k, len(v), array.array("f", v).tobytes(), now) for k, v in rows])
        if touch:
            db.executemany("UPDATE vec SET used = ? WHERE key = ?", [(now, k) for k in touch])
        if rows and hash(rows[0][0]) % 50 == 0:  # now and then: vectors of lines gone for PRUNE_DAYS
            db.execute("DELETE FROM vec WHERE used < ?", (now - PRUNE_DAYS * 86400,))
        db.commit()
    except Exception as e:  # noqa: BLE001
        _log("cache write", e)


def encode(texts, kind):
    """Vectors (lists of floats) for `texts`, `kind` "query" or "passage", or None when embeddings are not
    available or anything fails. Passages come from the cache when they can."""
    texts = [str(t or "") for t in texts]
    if kind not in PREFIX:
        raise ValueError("kind is query or passage")
    if not texts:
        return []
    if not available():
        return None
    try:
        if kind == "query":
            m = model()
            return m.encode([PREFIX[kind] + t for t in texts]) if m else None
        keys = [_key(t) for t in texts]
        have = _cached(keys)
        missing = [i for i, k in enumerate(keys) if k not in have]
        fresh = {}
        if missing:
            m = model()
            if m is None:
                return None
            vecs = m.encode([PREFIX[kind] + texts[i] for i in missing])
            fresh = dict((keys[i], v) for i, v in zip(missing, vecs))
        now = time.time()
        stale = [k for k, (_, used) in have.items() if now - used > TOUCH_EVERY]
        if fresh or stale:
            _store(list(fresh.items()), stale)
        return [fresh[k] if k in fresh else have[k][0] for k in keys]
    except Exception as e:  # noqa: BLE001
        _log("encode", e)
        return None


def uncached(texts):
    """How many of the passages `texts` have no cached vector (all of them when the cache cannot be read)."""
    texts = [str(t or "") for t in texts]
    try:
        have = _cached([_key(t) for t in texts])
    except Exception as e:  # noqa: BLE001
        _log("uncached", e)
        return len(texts)
    return len([t for t in texts if _key(t) not in have])


def cache_stats():
    """(vectors, bytes) in the cache, or None."""
    try:
        path = cache_path()
        if not os.path.isfile(path):
            return 0, 0
        db = _db()
        n = db.execute("SELECT COUNT(*) FROM vec").fetchone()[0] if db is not None else 0
        return n, os.path.getsize(path)
    except Exception:  # noqa: BLE001
        return None


def reset():
    """Forget this process's state (tests, and after an install)."""
    db = _state.get("db")
    if db is not None:
        try:
            db.close()
        except Exception:  # noqa: BLE001
            pass
    _state.clear()
