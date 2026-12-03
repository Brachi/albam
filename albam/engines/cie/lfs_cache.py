"""Decompressed game .lfs files, kept on disk between exports.

The .lfs decompressor is pure Python: ~20 s for a cutscene or a texture
pack. Exporting Ashley's cutscene model reads 93 of them (27 scenes and
their HD and SD packs), and the Fluffy builder read them all again - over 20
minutes per export, every export. Each file is decompressed once and kept,
zlib-compressed, under its path, size and modification time: Fluffy
installing or removing a mod rewrites the file, which then reads anew.
`warm` decompresses what is missing in parallel child processes.

bpy-free, like chararc: the Fluffy builder runs it without Blender.
"""
import hashlib
import os
import subprocess
import sys
import zlib

MAX_BYTES = 3 * 1024 ** 3      # oldest entries go past this (compressed size on disk)


def cache_dir():
    base = os.environ.get("ALBAM_LFS_CACHE")
    if base:
        return base
    root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(root, "albam", "lfs_cache")


def _entry(path):
    st = os.stat(path)
    key = f"{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{st.st_mtime_ns}"
    return os.path.join(cache_dir(), hashlib.sha1(key.encode("utf-8")).hexdigest() + ".z")


def _decompress(path):
    from .lfs_decompress import xcompress_decompress_re4hd
    from .structs.lfs import Lfs
    with open(path, "rb") as f:
        data = f.read()
    lfs = Lfs.from_bytes(data)
    lfs._read()
    return bytes(xcompress_decompress_re4hd(lfs.chunks))


def _read(entry):
    try:
        with open(entry, "rb") as f:
            data = zlib.decompress(f.read())
    except (OSError, zlib.error):
        return None
    try:
        os.utime(entry)             # recently used: pruned last
    except OSError:
        pass
    return data


def _store(entry, data):
    try:
        os.makedirs(os.path.dirname(entry), exist_ok=True)
        tmp = f"{entry}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(zlib.compress(data, 1))
        os.replace(tmp, entry)
        _prune(keep=entry)
    except OSError:
        pass                        # a cache that cannot be written only costs time


def _prune(keep):
    folder = os.path.dirname(keep)
    entries = []
    for name in os.listdir(folder):
        full = os.path.join(folder, name)
        if name.endswith(".z") and full != keep:
            st = os.stat(full)
            entries.append((st.st_mtime, st.st_size, full))
    total = sum(size for _t, size, _p in entries) + os.path.getsize(keep)
    for _mtime, size, full in sorted(entries):
        if total <= MAX_BYTES:
            break
        try:
            os.remove(full)
            total -= size
        except OSError:
            pass


def payload(path):
    """The decompressed payload of the .lfs at `path`."""
    entry = _entry(path)
    data = _read(entry) if os.path.isfile(entry) else None
    if data is None:
        data = _decompress(path)
        _store(entry, data)
    return data


def cached(path):
    return os.path.isfile(_entry(path))


def warm(paths, workers=None):
    """Decompress the .lfs among `paths` not cached yet, in up to `workers`
    child processes at once (one file each)."""
    missing = []
    for path in dict.fromkeys(paths):
        if path and path.lower().endswith(".lfs") and os.path.isfile(path) and not cached(path):
            missing.append(path)
    if len(missing) < 2:
        for path in missing:
            payload(path)
        return
    workers = max(1, min(workers or (os.cpu_count() or 2) - 1, len(missing)))
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chararc_cli.py")
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p),
               ALBAM_LFS_CACHE=cache_dir())
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    running = []
    queue = list(missing)
    while queue or running:
        while queue and len(running) < workers:
            running.append(subprocess.Popen([sys.executable, script, "lfs-cache", queue.pop(0)],
                                            env=env, creationflags=flags, close_fds=True,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        running[0].wait()
        running = [p for p in running if p.poll() is None]
    for path in missing:            # a child that failed: decompress here, and see why
        if not cached(path):
            payload(path)
