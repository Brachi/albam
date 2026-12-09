"""Compressing a mod's .lfs files in child processes, one file each: the
export of a gun touching 31 of them spent 150 s of its 230 compressing one
after the other (09/12/2026)."""
import os

from albam.engines.cie import chararc
from albam.engines.cie.lfs_decompress import xcompress_compress_re4hd


def _payloads():
    rng = __import__("random").Random(7)
    words = [bytes(rng.randrange(256) for _ in range(rng.randrange(3, 12))) for _ in range(40)]
    return {f"f{i}": b"".join(rng.choice(words) for _ in range(9000 + 3000 * i)) for i in range(3)}


def test_files_compressed_in_child_processes_come_out_as_compressed_here(monkeypatch):
    from albam.engines.cie import lfs_decompress
    payloads = _payloads()
    expected = {k: xcompress_compress_re4hd(v) for k, v in payloads.items()}

    def not_here(*_a, **_k):
        raise AssertionError("compressed in this process, not in a child")
    monkeypatch.setattr(lfs_decompress, "xcompress_compress_re4hd", not_here)
    assert chararc.compress_lfs_files(payloads) == expected


def test_a_single_file_is_compressed_here(monkeypatch):
    import subprocess

    def refuse(*_a, **_k):
        raise AssertionError("no child process for one file")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    payloads = dict(list(_payloads().items())[:1])
    expected = {k: xcompress_compress_re4hd(v) for k, v in payloads.items()}
    assert chararc.compress_lfs_files(payloads) == expected


def test_files_are_stored_when_compression_is_off():
    payloads = _payloads()
    assert chararc.compress_lfs_files(payloads, compress=False) == \
        {k: xcompress_compress_re4hd(v, compress=False) for k, v in payloads.items()}
    assert os.cpu_count()
