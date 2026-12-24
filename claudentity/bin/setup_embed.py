# -*- coding: utf-8 -*-
"""`claudentity setup embeddings`: install, bundle or remove the optional local embeddings (embed.py).

  claudentity setup embeddings                  install online: a venv with onnxruntime, tokenizers and numpy, and
                                                the model from Hugging Face
  claudentity setup embeddings --bundle DIR [--platform linux|windows|mac] [--python 3.11]
                                                on a machine with internet: the wheels and the model in DIR, to
                                                carry by FTP to a machine without it
  claudentity setup embeddings --from DIR       install from such a bundle, offline
  claudentity setup embeddings --status         what is installed, and a test encode
  claudentity setup embeddings --remove         delete the venv, the model and the cache

The packages go into their own venv (<embeddings home>/venv), made by the Python that runs claudentity: the system
Python's site-packages are never touched.
"""
import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import time

import embed

PACKAGES = ["onnxruntime", "tokenizers", "numpy"]
HF = "https://huggingface.co/%s/resolve/main/onnx/%s"
PLATFORMS = {
    "linux": ["manylinux_2_28_x86_64", "manylinux_2_27_x86_64", "manylinux_2_17_x86_64", "manylinux2014_x86_64"],
    "linux-arm": ["manylinux_2_28_aarch64", "manylinux_2_17_aarch64", "manylinux2014_aarch64"],
    "windows": ["win_amd64"],
    "mac": ["macosx_11_0_arm64", "macosx_12_0_arm64", "macosx_13_0_arm64", "macosx_14_0_arm64"],
}
README = u"""claudentity embeddings bundle
=============================

Made by `claudentity setup embeddings --bundle` on {made}, for {platform}, Python {python}.

  wheels/   the Python packages (onnxruntime, tokenizers, numpy and what they need)
  model/    {model} in ONNX (model.onnx, tokenizer.json)

To install on a machine without internet:

1. Copy this whole folder there (FTP in binary mode: model.onnx is about 470 MB).
2. With the Python that runs claudentity there (python3 --version must say {python}):
     claudentity setup embeddings --from <this folder>
   It makes a venv under ~/.claudentity/venv (or $CLAUDENTITY_EMBED_HOME/venv), installs the wheels with
   `pip install --no-index`, and copies the model to ~/.claudentity/models/{name}.
3. Check it: claudentity setup embeddings --status

The search cache goes to ~/.claudentity/index/embed.sqlite. On a cluster whose home is on NFS, GPFS or Lustre,
point it at a local disk if you like (it is rebuilt when missing):
     setenv CLAUDENTITY_INDEX_HOME /tmp/$USER/claudentity-index        (tcsh)
     export CLAUDENTITY_INDEX_HOME=/tmp/$USER/claudentity-index        (sh, bash)
"""


def say(text):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def run(cmd, **kw):
    """`cmd`, whose paths are full ones, in the embeddings' own folder: `python -m` takes modules of the current one first."""
    say("$ " + " ".join(cmd))
    os.makedirs(embed.home(), exist_ok=True)
    p = subprocess.run(cmd, cwd=embed.home(), **kw)
    if p.returncode != 0:
        raise RuntimeError("failed (exit %d): %s" % (p.returncode, " ".join(cmd)))
    return p


def venv_python(venv):
    for rel in (("Scripts", "python.exe"), ("bin", "python3"), ("bin", "python")):
        p = os.path.join(venv, *rel)
        if os.path.isfile(p):
            return p
    return None


def make_venv():
    venv = embed.venv_dir()
    have = embed.venv_version(venv)
    if have and have != tuple(sys.version_info[:2]):
        say("The venv at %s was made by Python %d.%d; this is %d.%d: making it again." % (
            (venv,) + have + tuple(sys.version_info[:2])))
        shutil.rmtree(venv, ignore_errors=True)
    if not venv_python(venv):
        try:
            run([sys.executable, "-m", "venv", venv])
        except RuntimeError:
            raise RuntimeError("could not make a venv with %s. On RHEL, install the python3.11 venv and pip "
                               "packages (python3.11-pip), or ask the admin." % sys.executable)
    py = venv_python(venv)
    if not py:
        raise RuntimeError("the venv at %s has no python" % venv)
    return py


def download(url, path):
    """`url` to `path`, through a .part file, with a progress line now and then."""
    import urllib.request
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = path + ".part"
    say("download %s" % url)
    req = urllib.request.Request(url, headers={"User-Agent": "claudentity-setup"})
    with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got, last = 0, time.time()
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if time.time() - last > 5:
                say("  %d / %d MB" % (got >> 20, total >> 20))
                last = time.time()
    os.replace(part, path)


def fetch_model(folder):
    for name in embed.MODEL_FILES:
        target = os.path.join(folder, name)
        if os.path.isfile(target) and os.path.getsize(target) > 0:
            say("have %s" % target)
            continue
        download(HF % (embed.MODEL_ID, name), target)


def smoke():
    """(ok, text) of a test encode in this process."""
    embed.reset()
    if not embed.available():
        return False, "not available (see `claudentity setup embeddings --status`)"
    t0 = time.time()
    m = embed.model()
    if m is None:
        return False, "the model did not load (see ~/.claudentity/feedback.jsonl)"
    load = time.time() - t0
    t1 = time.time()
    q = m.encode([embed.PREFIX["query"] + u"배포 순서"])
    p = m.encode([embed.PREFIX["passage"] + "deploy order: build, tag, then ship",
                  embed.PREFIX["passage"] + "money is Decimal, rounded half up"])
    took = time.time() - t1
    sims = [sum(a * b for a, b in zip(q[0], v)) for v in p]
    ok = sims[0] > sims[1]
    return ok, "model load %.2fs, 3 encodes %.2fs; '배포 순서' vs deploy %.3f, vs money %.3f: %s" % (
        load, took, sims[0], sims[1], "ok" if ok else "WRONG ORDER")


def install_online():
    py = make_venv()
    run([py, "-m", "pip", "install", "--disable-pip-version-check", "--upgrade"] + PACKAGES)
    fetch_model(embed.model_dir())
    return finish()


def install_from(folder):
    folder = os.path.abspath(folder)
    wheels, model = os.path.join(folder, "wheels"), os.path.join(folder, "model")
    if not os.path.isdir(wheels) or not all(os.path.isfile(os.path.join(model, n)) for n in embed.MODEL_FILES):
        raise RuntimeError("%s is no bundle: it needs wheels/ and model/%s" % (folder, " and model/".join(embed.MODEL_FILES)))
    info = _read_json(os.path.join(folder, "bundle.json"))
    want = info.get("python")
    if want and want != "%d.%d" % sys.version_info[:2]:
        raise RuntimeError("the bundle is for Python %s; this Python is %d.%d. Make a bundle with --python %d.%d"
                           % ((want,) + tuple(sys.version_info[:2]) * 2))
    py = make_venv()
    run([py, "-m", "pip", "install", "--disable-pip-version-check", "--no-index", "--find-links", wheels] + PACKAGES)
    target = embed.model_dir()
    os.makedirs(target, exist_ok=True)
    for n in embed.MODEL_FILES:
        say("copy %s -> %s" % (n, target))
        shutil.copyfile(os.path.join(model, n), os.path.join(target, n))
    return finish()


def finish():
    ok, text = smoke()
    say(text)
    if not ok:
        return 1
    say("Embeddings are on: `claudentity recall` and claudentity's search now match by meaning as well as by words.")
    warm_all()
    return 0


def warm_all():
    """Encode every wiki line once now, so no session's first prompt waits for it."""
    try:
        import core
        import lookup
        start = time.time()
        for identity in sorted(core.identities()) or [None]:
            lookup.warm_vectors(identity)
        say("Encoded the wikis' lines for search in %.0fs." % (time.time() - start))
    except Exception as e:  # noqa: BLE001 - the curator encodes them later anyway
        say("Could not encode the wikis now (%s); claudentity does it after the next sessions." % e)


def bundle(folder, platform, python):
    folder = os.path.abspath(folder)
    plats = PLATFORMS.get(platform)
    if not plats:
        raise RuntimeError("--platform is one of: %s" % ", ".join(sorted(PLATFORMS)))
    wheels = os.path.join(folder, "wheels")
    os.makedirs(wheels, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "download", "--disable-pip-version-check", "--only-binary=:all:",
           "--python-version", python, "--implementation", "cp", "-d", wheels]
    for p in plats:
        cmd += ["--platform", p]
    run(cmd + PACKAGES)
    fetch_model(os.path.join(folder, "model"))
    made = time.strftime("%Y-%m-%d")
    with io.open(os.path.join(folder, "README.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(README.format(made=made, platform=platform, python=python, model=embed.MODEL_ID,
                              name=embed.MODEL_NAME))
    with io.open(os.path.join(folder, "bundle.json"), "w", encoding="utf-8") as f:
        json.dump({"made": made, "platform": platform, "python": python, "model": embed.MODEL_ID,
                   "packages": sorted(os.listdir(wheels))}, f, indent=1)
    size = sum(os.path.getsize(os.path.join(d, n)) for d, _, ns in os.walk(folder) for n in ns)
    say("Bundle in %s (%d MB): copy it to the other machine and run `claudentity setup embeddings --from <folder>`."
        % (folder, size >> 20))
    return 0


def _read_json(path):
    try:
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (IOError, OSError, ValueError):
        return {}


def status():
    venv = embed.venv_dir()
    have = embed.venv_version(venv)
    say("embeddings home: %s" % embed.home())
    say("venv: %s (%s)" % (venv, "Python %d.%d" % have if have else "none"))
    say("this Python: %d.%d (%s)" % (sys.version_info[0], sys.version_info[1], sys.executable))
    folder = embed.model_dir()
    files = ["%s %s" % (n, ("%d MB" % (os.path.getsize(os.path.join(folder, n)) >> 20))
                         if os.path.isfile(os.path.join(folder, n)) else "missing") for n in embed.MODEL_FILES]
    say("model: %s (%s)" % (folder, ", ".join(files)))
    say("enabled: %s" % embed.enabled())
    stats = embed.cache_stats()
    say("cache: %s (%s)" % (embed.cache_path(), "%d vectors, %d KB" % (stats[0], stats[1] >> 10) if stats else "unreadable"))
    if not embed.installed():
        say("not installed: run `claudentity setup embeddings` (online) or `--from <bundle>` (offline)")
        return 1
    ok, text = smoke()
    say(text)
    return 0 if ok else 1


def remove():
    for path in (embed.venv_dir(), os.path.join(embed.home(), "models", embed.MODEL_NAME)):
        if os.path.isdir(path):
            say("delete %s" % path)
            shutil.rmtree(path, ignore_errors=True)
    embed.reset()
    cache = embed.cache_path()
    if os.path.isfile(cache):
        say("delete %s" % cache)
        os.remove(cache)
    say("Embeddings removed: search is by words alone.")
    return 0


def main(argv):
    p = argparse.ArgumentParser(prog="claudentity setup embeddings", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--bundle", metavar="DIR", help="download the wheels and the model into DIR")
    g.add_argument("--from", dest="from_dir", metavar="DIR", help="install from a bundle, offline")
    g.add_argument("--status", action="store_true")
    g.add_argument("--remove", action="store_true")
    p.add_argument("--platform", default="linux", help="with --bundle: %s (default linux)" % ", ".join(sorted(PLATFORMS)))
    p.add_argument("--python", default="%d.%d" % sys.version_info[:2],
                   help="with --bundle: the target Python, e.g. 3.11 (default this one)")
    args = p.parse_args(argv)
    try:
        if args.bundle:
            return bundle(args.bundle, args.platform, args.python)
        if args.from_dir:
            return install_from(args.from_dir)
        if args.status:
            return status()
        if args.remove:
            return remove()
        return install_online()
    except (RuntimeError, IOError, OSError) as e:
        say("claudentity setup embeddings: %s" % e)
        return 1
