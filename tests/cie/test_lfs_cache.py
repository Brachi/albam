"""lfs_cache: each game .lfs is decompressed once, not on every export.

Exporting Ashley's cutscene model read 93 .lfs files (27 scenes and their
HD/SD packs) through the pure-Python decompressor, ~20 s each, and the
Fluffy builder read them all again: over 20 minutes per export.
"""
import os

import pytest

from albam.engines.cie import lfs_cache
from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("ALBAM_LFS_CACHE", str(tmp_path / "cache"))
    return tmp_path / "cache"


@pytest.fixture
def counted(monkeypatch):
    calls = []
    real = lfs_cache._decompress

    def counting(path):
        calls.append(path)
        return real(path)
    monkeypatch.setattr(lfs_cache, "_decompress", counting)
    return calls


def _lfs(path, payload):
    path.write_bytes(xcompress_compress_re4hd(payload, compress=False))
    return str(path)


def test_a_file_is_decompressed_once(cache, counted, tmp_path):
    path = _lfs(tmp_path / "r117s00.evd.lfs", b"scene" * 1000)
    assert lfs_cache.payload(path) == b"scene" * 1000
    assert lfs_cache.payload(path) == b"scene" * 1000
    assert counted == [path]


def test_a_file_replaced_on_disk_is_decompressed_again(cache, counted, tmp_path):
    """Fluffy installing or removing a mod rewrites the game file."""
    path = _lfs(tmp_path / "r117s00.evd.lfs", b"original" * 100)
    lfs_cache.payload(path)
    _lfs(tmp_path / "r117s00.evd.lfs", b"modded!!" * 120)
    assert lfs_cache.payload(path) == b"modded!!" * 120
    assert len(counted) == 2


def test_warming_decompresses_files_in_parallel_processes(cache, counted, tmp_path):
    paths = [_lfs(tmp_path / f"0d1170{i}0.pack.yz2.lfs", bytes([i]) * 5000) for i in range(3)]
    lfs_cache.warm(paths, workers=2)
    assert [lfs_cache.payload(p) for p in paths] == [bytes([i]) * 5000 for i in range(3)]
    assert counted == []            # all read from the cache the children wrote


def test_the_cache_keeps_under_its_size_limit(cache, monkeypatch, tmp_path):
    monkeypatch.setattr(lfs_cache, "MAX_BYTES", 1)
    first = _lfs(tmp_path / "a.evd.lfs", os.urandom(4000))
    second = _lfs(tmp_path / "b.evd.lfs", os.urandom(4000))
    lfs_cache.payload(first)
    lfs_cache.payload(second)
    assert len(os.listdir(cache)) == 1       # the newest stays


def test_game_files_and_the_vfs_read_through_the_cache(cache, counted, tmp_path):
    from albam.engines.cie import chararc
    from albam.engines.cie.archive import _read_payload
    from albam.engines.cie.fs import LfsFS
    (tmp_path / "BIO4" / "Evd").mkdir(parents=True)
    path = _lfs(tmp_path / "BIO4" / "Evd" / "r117s00.evd.lfs", b"\x00" * 64)
    _read_payload(path)
    chararc._DECODED.clear()
    chararc.GameFiles(str(tmp_path / "BIO4")).payload("Evd/r117s00.evd")
    try:
        LfsFS(path).close()
    except Exception:
        pass                        # not a real evd: only the read matters here
    assert counted == [path]


def test_a_cutscene_export_warms_its_scenes_in_one_go(monkeypatch):
    from albam.engines.cie import chararc
    warmed = []
    monkeypatch.setattr(lfs_cache, "warm", lambda paths, workers=None: warmed.append(list(paths)))

    class Game:
        bio4 = "B"

        def locate(self, rel):
            return f"B/{rel}.lfs"
    chararc.warm_files(Game(), ["Evd/r117s00.evd", "Evd/r200s00.evd"])
    assert warmed == [["B/Evd/r117s00.evd.lfs", "B/Evd/r200s00.evd.lfs"]]
